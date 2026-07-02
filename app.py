from __future__ import annotations

import copy
import threading
import uuid
from dataclasses import replace
from datetime import date, datetime
from typing import Iterable

import pandas as pd
import streamlit as st

from fund_compare.adapters.funds import AkshareFundAdapter
from fund_compare.adapters.rates import ChinaBondRateAdapter
from fund_compare.exporter import build_workbook
from fund_compare.models import ComparisonResult, FundSnapshot, Holding, SourceRecord
from fund_compare.parsing import parse_fund_codes
from fund_compare.service import ComparisonService


PERIODS = (1, 3, 5)
NO_DATA = "暂无数据"
INSUFFICIENT = "数据不足"
RISK_WARNINGS = (
    "历史业绩不代表未来表现。",
    "持仓来自基金定期报告，存在披露时滞。",
    "不同来源的数据更新时间可能不同。",
    "本工具仅作数据整理和风险信息展示，不构成投资建议。",
)
AKSHARE_DOCS_URL = "https://akshare.akfamily.xyz/data/fund/fund_public.html"
_CACHE_TOKEN_LOCK = threading.Lock()
_SEEN_CACHE_TOKENS: set[str] = set()


def create_fund_adapter():
    """Create the live fund adapter; kept separate so UI tests can inject a fake."""
    import akshare

    return AkshareFundAdapter(client=akshare, clock=datetime.now)


def create_rate_adapter():
    """Create the live ChinaBond adapter; kept separate for deterministic tests."""
    return ChinaBondRateAdapter()


@st.cache_data(ttl=3600, show_spinner=False)
def _load_comparison_data_cached(
    codes: tuple[str, ...],
    trading_days: int,
    refresh_nonce: int,
) -> tuple[str, ComparisonResult]:
    """Load one serializable comparison result keyed by inputs and refresh nonce."""
    del refresh_nonce
    service = ComparisonService(create_fund_adapter(), create_rate_adapter())
    return uuid.uuid4().hex, service.compare(list(codes), trading_days=trading_days)


def _with_cache_provenance(
    result: ComparisonResult, *, cached: bool
) -> ComparisonResult:
    result = copy.deepcopy(result)
    replacements: dict[SourceRecord, SourceRecord] = {}

    def source_with_status(source: SourceRecord) -> SourceRecord:
        if source not in replacements:
            replacements[source] = replace(source, cached=cached)
        return replacements[source]

    for fund in result.funds:
        fund.sources = [source_with_status(source) for source in fund.sources]
        fund.field_sources = {
            field: source_with_status(source)
            for field, source in fund.field_sources.items()
        }
        fund.stock_holdings = [
            replace(holding, source=source_with_status(holding.source))
            for holding in fund.stock_holdings
        ]
        fund.bond_holdings = [
            replace(holding, source=source_with_status(holding.source))
            for holding in fund.bond_holdings
        ]
    if result.risk_free_rate is not None:
        result.risk_free_rate = replace(
            result.risk_free_rate,
            source=source_with_status(result.risk_free_rate.source),
        )
    return result


def load_comparison_data(
    codes: tuple[str, ...],
    trading_days: int,
    refresh_nonce: int,
) -> ComparisonResult:
    token, result = _load_comparison_data_cached(
        codes, trading_days, refresh_nonce
    )
    with _CACHE_TOKEN_LOCK:
        cached = token in _SEEN_CACHE_TOKENS
        _SEEN_CACHE_TOKENS.add(token)
    return _with_cache_provenance(result, cached=cached)


def _clear_comparison_cache() -> None:
    _load_comparison_data_cached.clear()
    with _CACHE_TOKEN_LOCK:
        _SEEN_CACHE_TOKENS.clear()


load_comparison_data.clear = _clear_comparison_cache


def _value(value: object | None) -> object:
    return NO_DATA if value is None else value


def _percentage(value: float | None) -> str:
    return INSUFFICIENT if value is None else f"{value:.2%}"


def _comparison_frame(result: ComparisonResult) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for fund in result.funds:
        row: dict[str, object] = {
            "基金代码": fund.code,
            "基金名称": _value(fund.name),
            "类型": _value(fund.fund_type),
            "成立日期": _value(fund.inception_date),
            "基金规模（亿元）": _value(fund.scale),
            "规模日期": _value(fund.scale_date),
            "管理费": _value(fund.management_fee),
            "托管费": _value(fund.custody_fee),
            "销售服务费": _value(fund.sales_service_fee),
            "申购费": _value(fund.subscription_fee),
            "赎回费": _value(fund.redemption_fee),
        }
        for years in PERIODS:
            metrics = fund.metrics.get(years)
            row[f"近{years}年累计收益"] = _percentage(
                None if metrics is None else metrics.cumulative_return
            )
            row[f"近{years}年最大回撤"] = _percentage(
                None if metrics is None else metrics.max_drawdown
            )
            row[f"近{years}年年化波动率"] = _percentage(
                None if metrics is None else metrics.annual_volatility
            )
            sharpe = None if metrics is None else metrics.sharpe_ratio
            row[f"近{years}年夏普比率"] = (
                INSUFFICIENT if sharpe is None else f"{sharpe:.3f}"
            )
        rows.append(row)
    return pd.DataFrame(rows)


def _holdings_frame(holdings: Iterable[Holding]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "证券代码": holding.code,
                "证券名称": holding.name,
                "占基金净值比例": f"{holding.weight:.2%}",
                "报告期": holding.report_period.isoformat(),
                "数据来源": holding.source.label,
            }
            for holding in holdings
        ],
        columns=("证券代码", "证券名称", "占基金净值比例", "报告期", "数据来源"),
    )


def _fund_sources(fund: FundSnapshot) -> list[SourceRecord]:
    candidates = [
        *fund.sources,
        *fund.field_sources.values(),
        *(holding.source for holding in fund.stock_holdings),
        *(holding.source for holding in fund.bond_holdings),
    ]
    return list(dict.fromkeys(candidates))


def _all_sources(result: ComparisonResult) -> list[tuple[str, SourceRecord]]:
    sources: list[tuple[str, SourceRecord]] = []
    seen: set[tuple[str, SourceRecord]] = set()
    for fund in result.funds:
        for source in _fund_sources(fund):
            item = (fund.code, source)
            if item not in seen:
                seen.add(item)
                sources.append(item)
    if result.risk_free_rate is not None:
        sources.append(("无风险利率", result.risk_free_rate.source))
    return sources


def _render_header() -> None:
    st.markdown('<p class="eyebrow">PERSONAL FUND RESEARCH LEDGER</p>', unsafe_allow_html=True)
    st.title("基金数据对比")
    st.markdown(
        "把基金资料、区间指标、披露持仓与原始出处放在同一张研究底稿中。",
        help="页面只整理公开数据与计算结果，不生成排序或操作意见。",
    )
    st.markdown(f"[AKShare 公募基金接口文档]({AKSHARE_DOCS_URL})")


def _render_rate(result: ComparisonResult, trading_days: int) -> None:
    rate = result.risk_free_rate
    if rate is None:
        st.markdown(
            f"**计算基准**　年化交易日 `{trading_days}`　·　"
            "中国债券信息网 1 年期国债收益率：暂无数据"
        )
        return
    st.markdown(
        f"**计算基准**　年化交易日 `{trading_days}`　·　"
        f"中债 1 年期国债收益率 `{rate.annual_rate:.3%}`　·　"
        f"数据日期：{rate.data_date.isoformat()}"
    )


def _render_errors(result: ComparisonResult) -> None:
    errors = list(result.errors)
    for fund in result.funds:
        errors.extend(f"{fund.code}：{error}" for error in fund.errors)
    if not errors:
        return
    st.subheader("数据异常")
    for error in errors:
        st.warning(error)


def _render_holdings(result: ComparisonResult) -> None:
    st.subheader("最新披露持仓")
    for fund in result.funds:
        label = f"{fund.code} · {fund.name or NO_DATA}"
        with st.expander(label):
            st.markdown("#### 股票持仓")
            stock_frame = _holdings_frame(fund.stock_holdings)
            if stock_frame.empty:
                st.caption("该基金暂无股票持仓披露。")
            else:
                st.dataframe(stock_frame, width="stretch", hide_index=True)

            st.markdown("#### 债券持仓")
            bond_frame = _holdings_frame(fund.bond_holdings)
            if bond_frame.empty:
                st.caption("该基金暂无债券持仓披露。")
            else:
                st.dataframe(bond_frame, width="stretch", hide_index=True)


def _render_provenance(result: ComparisonResult) -> None:
    st.subheader("数据凭证")
    st.caption("每条凭证记录公开原始页面、数据日期、抓取时间与缓存状态。")
    for code, source in _all_sources(result):
        cache_label = "缓存" if source.cached else "实时请求"
        st.markdown(
            f"`{code}`　[{source.label}]({source.url})　"
            f"数据 {source.data_date.isoformat()}　·　"
            f"抓取 {source.fetched_at:%Y-%m-%d %H:%M}　·　{cache_label}"
        )


def _render_methodology(trading_days: int) -> None:
    st.subheader("计算口径")
    st.markdown(
        "\n".join(
            (
                "- **累计收益** = 期末净值 ÷ 期初净值 − 1；不进行区间外推。",
                "- **最大回撤** = 区间净值相对此前峰值的最大跌幅。",
                f"- **年化波动率** = 日收益率样本标准差 × √{trading_days}。",
                "- **夏普比率** =（日收益率均值 − 日无风险利率）÷ "
                f"日收益率标准差 × √{trading_days}；"
                "日无风险利率 = (1 + 年化无风险利率) "
                f"** (1 / {trading_days}) − 1。",
            )
        )
    )

    st.subheader("风险提示")
    st.markdown("\n".join(f"- {warning}" for warning in RISK_WARNINGS))


def _render_result(result: ComparisonResult, trading_days: int) -> None:
    _render_rate(result, trading_days)
    st.subheader("基金对比")
    st.dataframe(
        _comparison_frame(result),
        width="stretch",
        hide_index=True,
        height=360,
    )
    _render_errors(result)
    _render_holdings(result)
    _render_provenance(result)
    _render_methodology(trading_days)

    workbook = build_workbook(result, trading_days)
    st.download_button(
        "下载 Excel",
        data=workbook,
        file_name=f"基金对比_{date.today():%Y%m%d}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )


def _apply_style() -> None:
    st.markdown(
        """
        <style>
        :root {
            --ink: #17212B;
            --paper: #F7F9FB;
            --blue: #1F6FEB;
            --cyan: #0B6674;
            --amber: #B7791F;
            --rule: #D8E0E8;
        }
        .stApp { background: var(--paper); color: var(--ink); }
        html, body, [class*="css"] {
            font-family: system-ui, "PingFang SC", "Microsoft YaHei", sans-serif;
        }
        [data-testid="stAppViewContainer"] .main .block-container {
            max-width: 1440px; padding-top: 3.25rem; padding-bottom: 5rem;
        }
        h1 { color: var(--ink); letter-spacing: -0.035em; font-weight: 680; }
        h2, h3, h4 { color: var(--ink); }
        h2 { border-top: 1px solid var(--rule); padding-top: 1.4rem; }
        .eyebrow {
            color: var(--cyan); font-size: .72rem; font-weight: 750;
            letter-spacing: .15em; margin: 0 0 .25rem;
        }
        code, [data-testid="stDataFrame"] {
            font-family: "SFMono-Regular", Consolas, "Liberation Mono", monospace;
            font-variant-numeric: tabular-nums;
        }
        [data-testid="stSidebar"] { border-right: 1px solid var(--rule); }
        [data-testid="stExpander"] {
            border: 1px solid var(--rule); border-radius: 2px;
            background: rgba(255,255,255,.55);
        }
        a { color: var(--blue); text-underline-offset: 2px; }
        :is(button, a, input, textarea):focus-visible {
            outline: 3px solid #0B6674 !important;
            outline-offset: 2px;
        }
        [data-testid="stAlert"] { border-radius: 2px; }
        @media (max-width: 700px) {
            [data-testid="stAppViewContainer"] .main .block-container {
                padding-top: 1.5rem;
            }
            h1 { font-size: 2rem; }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def main() -> None:
    st.set_page_config(
        page_title="基金数据对比",
        page_icon="📒",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    _apply_style()
    _render_header()

    if "refresh_nonce" not in st.session_state:
        st.session_state.refresh_nonce = 0
    if "active_codes" not in st.session_state:
        st.session_state.active_codes = ()
    if "active_trading_days" not in st.session_state:
        st.session_state.active_trading_days = 252

    with st.sidebar:
        st.markdown("### 查询底稿")
        raw_codes = st.text_area(
            "基金代码",
            placeholder="例如：000001, 110022\n支持逗号、空格或换行",
            height=120,
        )
        trading_days = int(
            st.number_input(
                "年化交易日",
                min_value=1,
                max_value=366,
                value=252,
                step=1,
            )
        )
        query = st.button("查询", key="query", type="primary", width="stretch")
        refresh = st.button("强制刷新", key="refresh", width="stretch")
        st.caption("查询结果缓存 1 小时；强制刷新只更新本次查询键。")

    valid_codes, invalid_codes = parse_fund_codes(raw_codes)
    if query:
        if invalid_codes:
            st.error(f"基金代码必须为六位数字：{', '.join(invalid_codes)}")
            st.session_state.active_codes = ()
        elif not valid_codes:
            st.error("请输入至少一个六位基金代码。")
            st.session_state.active_codes = ()
        else:
            st.session_state.active_codes = tuple(valid_codes)
            st.session_state.active_trading_days = trading_days

    if refresh:
        st.session_state.refresh_nonce += 1
        if valid_codes and not invalid_codes:
            st.session_state.active_codes = tuple(valid_codes)
            st.session_state.active_trading_days = trading_days

    codes = tuple(st.session_state.active_codes)
    if not codes:
        st.info("输入基金代码后开始查询。结果将保留原始出处与数据时间。")
        return

    active_trading_days = int(st.session_state.active_trading_days)
    with st.spinner("正在整理公开数据…"):
        result = load_comparison_data(
            codes,
            active_trading_days,
            st.session_state.refresh_nonce,
        )
    _render_result(result, active_trading_days)


if __name__ == "__main__":
    main()
