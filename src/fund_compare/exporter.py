from __future__ import annotations

from collections.abc import Iterable
from io import BytesIO

import pandas as pd
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from fund_compare.models import (
    ComparisonResult,
    FundSnapshot,
    Holding,
    SourceRecord,
)


SHEET_NAMES = ("基金对比", "股票持仓", "债券持仓", "数据来源与口径")
PERIODS = (1, 3, 5)
PERCENT_FORMAT = "0.00%"
DATE_FORMAT = "yyyy-mm-dd"
DATETIME_FORMAT = "yyyy-mm-dd hh:mm:ss"
NO_DATA = "暂无数据"
AKSHARE_DOCS_URL = "https://akshare.akfamily.xyz/data/fund/fund_public.html"

COMPARISON_BASE_COLUMNS = (
    "基金代码",
    "基金名称",
    "基金类型",
    "成立日期",
    "基金规模（亿元）",
    "规模日期",
    "管理费",
    "托管费",
    "销售服务费",
    "申购费",
    "赎回费",
    "数据异常",
)
METRIC_LABELS = (
    ("累计收益", "cumulative_return"),
    ("最大回撤", "max_drawdown"),
    ("年化波动率", "annual_volatility"),
    ("夏普比率", "sharpe_ratio"),
)
HOLDING_COLUMNS = (
    "资产类型",
    "基金代码",
    "证券代码",
    "证券名称",
    "占基金净值比例",
    "报告期",
    "数据来源",
)
PROVENANCE_COLUMNS = (
    "基金代码",
    "来源名称",
    "来源链接",
    "数据日期",
    "抓取时间",
    "缓存状态",
)

RISK_WARNINGS = (
    "历史业绩不代表未来表现。",
    "持仓来自基金定期报告，存在披露时滞。",
    "不同来源的数据更新时间可能不同。",
    "本工具仅作数据整理和风险信息展示，不构成投资建议。",
)


def _metric_columns() -> list[str]:
    return [
        f"近{years}年{label}"
        for years in PERIODS
        for label, _attribute in METRIC_LABELS
    ]


def _fund_row(fund: FundSnapshot) -> dict[str, object]:
    row: dict[str, object] = {
        "基金代码": fund.code,
        "基金名称": _or_no_data(fund.name),
        "基金类型": _or_no_data(fund.fund_type),
        "成立日期": _or_no_data(fund.inception_date),
        "基金规模（亿元）": _or_no_data(fund.scale),
        "规模日期": _or_no_data(fund.scale_date),
        "管理费": _or_no_data(fund.management_fee),
        "托管费": _or_no_data(fund.custody_fee),
        "销售服务费": _or_no_data(fund.sales_service_fee),
        "申购费": _or_no_data(fund.subscription_fee),
        "赎回费": _or_no_data(fund.redemption_fee),
        "数据异常": "；".join(fund.errors) if fund.errors else NO_DATA,
    }
    for years in PERIODS:
        metrics = fund.metrics.get(years)
        for label, attribute in METRIC_LABELS:
            value = None if metrics is None else getattr(metrics, attribute)
            row[f"近{years}年{label}"] = "数据不足" if value is None else value
    return row


def _or_no_data(value: object | None) -> object:
    return NO_DATA if value is None else value


def _holding_rows(
    funds: Iterable[FundSnapshot], attribute: str, asset_label: str
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for fund in funds:
        for holding in getattr(fund, attribute):
            rows.append(_holding_row(fund, holding, asset_label))
    return rows


def _holding_row(
    fund: FundSnapshot, holding: Holding, asset_label: str
) -> dict[str, object]:
    return {
        "资产类型": asset_label,
        "基金代码": fund.code,
        "证券代码": holding.code,
        "证券名称": holding.name,
        "占基金净值比例": holding.weight,
        "报告期": holding.report_period,
        "数据来源": holding.source.url,
    }


def _fund_sources(fund: FundSnapshot) -> list[SourceRecord]:
    candidates = [
        *fund.sources,
        *fund.field_sources.values(),
        *(holding.source for holding in fund.stock_holdings),
        *(holding.source for holding in fund.bond_holdings),
    ]
    return list(dict.fromkeys(candidates))


def _provenance_rows(result: ComparisonResult) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    seen: set[tuple[str, SourceRecord]] = set()
    for fund in result.funds:
        for source in _fund_sources(fund):
            key = (fund.code, source)
            if key not in seen:
                rows.append(_provenance_row(fund.code, source))
                seen.add(key)
    if result.risk_free_rate is not None:
        source = result.risk_free_rate.source
        rows.append(_provenance_row("无风险利率", source))
    return rows


def _provenance_row(code: str, source: SourceRecord) -> dict[str, object]:
    return {
        "基金代码": code,
        "来源名称": source.label,
        "来源链接": source.url,
        "数据日期": source.data_date,
        "抓取时间": source.fetched_at,
        "缓存状态": "缓存" if source.cached else "实时请求",
    }


def _write_dataframes(writer: pd.ExcelWriter, result: ComparisonResult) -> None:
    comparison_columns = [*COMPARISON_BASE_COLUMNS, *_metric_columns()]
    pd.DataFrame(
        [_fund_row(fund) for fund in result.funds],
        columns=comparison_columns,
    ).to_excel(writer, sheet_name=SHEET_NAMES[0], index=False)
    pd.DataFrame(
        _holding_rows(result.funds, "stock_holdings", "股票"),
        columns=HOLDING_COLUMNS,
    ).to_excel(writer, sheet_name=SHEET_NAMES[1], index=False)
    pd.DataFrame(
        _holding_rows(result.funds, "bond_holdings", "债券"),
        columns=HOLDING_COLUMNS,
    ).to_excel(writer, sheet_name=SHEET_NAMES[2], index=False)
    pd.DataFrame(
        _provenance_rows(result),
        columns=PROVENANCE_COLUMNS,
    ).to_excel(writer, sheet_name=SHEET_NAMES[3], index=False)


def _append_methodology(sheet, result: ComparisonResult, trading_days: int) -> None:
    row = sheet.max_row + 2
    sheet.cell(row, 1, "AKShare 公募基金接口文档").font = Font(bold=True)
    docs_cell = sheet.cell(row, 2, AKSHARE_DOCS_URL)
    docs_cell.hyperlink = AKSHARE_DOCS_URL
    docs_cell.style = "Hyperlink"
    row += 2
    sheet.cell(row, 1, "计算口径与假设").font = Font(bold=True)
    methodology = [
        "累计收益 = 期末净值 / 期初净值 - 1；不进行区间外推。",
        "最大回撤 = 区间净值相对此前峰值的最大跌幅。",
        f"年化波动率 = 日收益率样本标准差 × √{trading_days}；年化交易日数为 {trading_days}。",
        _sharpe_methodology(result, trading_days),
        *_period_date_methodology(result),
    ]
    for text in methodology:
        row += 1
        sheet.cell(row, 1, text)

    if result.errors:
        row += 2
        sheet.cell(row, 1, "查询异常").font = Font(bold=True)
        for error in result.errors:
            row += 1
            sheet.cell(row, 1, error)

    row += 2
    sheet.cell(row, 1, "风险提示").font = Font(bold=True)
    for warning in RISK_WARNINGS:
        row += 1
        sheet.cell(row, 1, warning)


def _period_date_methodology(result: ComparisonResult) -> list[str]:
    return [
        (
            f"基金 {fund.code} 近{years}年实际计算区间："
            f"{metrics.start_date.isoformat()} 至 {metrics.end_date.isoformat()}。"
        )
        for fund in result.funds
        for years, metrics in fund.metrics.items()
        if metrics is not None
    ]


def _sharpe_methodology(result: ComparisonResult, trading_days: int) -> str:
    rate = result.risk_free_rate
    if rate is None:
        rate_text = "无风险利率：暂无数据；夏普比率显示“数据不足”，不以零利率替代"
    else:
        rate_text = (
            f"无风险利率采用中债1年期国债收益率 {rate.annual_rate:.6%}"
            f"（数据日期 {rate.data_date.isoformat()}，来源：{rate.source.label}）"
        )
    return (
        "夏普比率 =（日收益率均值 - 日无风险利率）/ 日收益率标准差 "
        f"× √{trading_days}；日无风险利率 = "
        "(1 + 年化无风险利率) ** (1 / 年化交易日数) - 1；"
        f"{rate_text}。"
    )


def _style_table(sheet) -> None:
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for cell in sheet[1]:
        cell.font = Font(bold=True)


def _set_formats(workbook) -> None:
    comparison = workbook[SHEET_NAMES[0]]
    comparison_headers = {cell.value: cell.column for cell in comparison[1]}
    for header in ("成立日期", "规模日期"):
        _format_column(comparison, comparison_headers[header], DATE_FORMAT)
    for header in _metric_columns():
        if header.endswith(("累计收益", "最大回撤", "年化波动率")):
            _format_column(comparison, comparison_headers[header], PERCENT_FORMAT)

    for name in SHEET_NAMES[1:3]:
        sheet = workbook[name]
        headers = {cell.value: cell.column for cell in sheet[1]}
        _format_column(sheet, headers["占基金净值比例"], PERCENT_FORMAT)
        _format_column(sheet, headers["报告期"], DATE_FORMAT)
        _style_hyperlinks(sheet, headers["数据来源"])

    source_sheet = workbook[SHEET_NAMES[3]]
    source_headers = {cell.value: cell.column for cell in source_sheet[1]}
    _format_column(source_sheet, source_headers["数据日期"], DATE_FORMAT)
    _format_column(source_sheet, source_headers["抓取时间"], DATETIME_FORMAT)
    _style_hyperlinks(source_sheet, source_headers["来源链接"])


def _format_column(sheet, column: int, number_format: str) -> None:
    for row in range(2, sheet.max_row + 1):
        sheet.cell(row, column).number_format = number_format


def _style_hyperlinks(sheet, column: int) -> None:
    for row in range(2, sheet.max_row + 1):
        cell = sheet.cell(row, column)
        if isinstance(cell.value, str) and cell.value.startswith(("http://", "https://")):
            cell.hyperlink = cell.value
            cell.style = "Hyperlink"


def _size_columns(sheet) -> None:
    for column_cells in sheet.columns:
        width = max(
            (
                len(str(cell.value))
                for cell in column_cells
                if cell.value is not None
            ),
            default=8,
        )
        letter = get_column_letter(column_cells[0].column)
        sheet.column_dimensions[letter].width = min(max(width + 2, 10), 60)


def build_workbook(result: ComparisonResult, trading_days: int) -> bytes:
    """Build a four-sheet Excel workbook without rounding stored numeric values."""
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        _write_dataframes(writer, result)
        workbook = writer.book
        for sheet_name in SHEET_NAMES:
            _style_table(workbook[sheet_name])
        _append_methodology(workbook[SHEET_NAMES[3]], result, trading_days)
        _set_formats(workbook)
        for sheet_name in SHEET_NAMES:
            _size_columns(workbook[sheet_name])
    return output.getvalue()
