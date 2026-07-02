from datetime import date, datetime
from io import BytesIO

from openpyxl import load_workbook

from fund_compare.analytics import PeriodMetrics
from fund_compare.exporter import build_workbook
from fund_compare.models import (
    ComparisonResult,
    FundSnapshot,
    Holding,
    RiskFreeRate,
    SourceRecord,
)


def _source(label: str, url: str, *, cached: bool = False) -> SourceRecord:
    return SourceRecord(
        label=label,
        url=url,
        data_date=date(2026, 6, 30),
        fetched_at=datetime(2026, 7, 1, 9, 30),
        cached=cached,
    )


def _result() -> ComparisonResult:
    overview = _source("基金概况", "https://example.com/overview", cached=True)
    holdings = _source("定期报告持仓", "https://example.com/holdings")
    nav = _source("历史净值", "https://example.com/nav")
    rate_source = _source("中债国债收益率曲线", "https://example.com/rate")
    metrics = PeriodMetrics(
        years=1,
        start_date=date(2025, 6, 30),
        end_date=date(2026, 6, 30),
        cumulative_return=0.123456789,
        max_drawdown=-0.087654321,
        annual_volatility=0.156789012,
        sharpe_ratio=0.7654321,
    )
    first = FundSnapshot(
        code="000001",
        name="示例成长",
        fund_type="混合型",
        inception_date=date(2020, 1, 2),
        scale=12.3456789,
        scale_date=date(2026, 3, 31),
        management_fee="1.20%",
        custody_fee="0.20%",
        sales_service_fee="0.00%",
        subscription_fee="最高 1.50%",
        redemption_fee="按持有期分档",
        stock_holdings=[
            Holding(
                asset_type="stock",
                code="600000",
                name="浦发银行",
                weight=0.06789123,
                report_period=date(2026, 3, 31),
                source=holdings,
            )
        ],
        bond_holdings=[
            Holding(
                asset_type="bond",
                code="019740",
                name="24国债09",
                weight=0.04567891,
                report_period=date(2026, 3, 31),
                source=holdings,
            )
        ],
        sources=[overview, nav, holdings],
        field_sources={"name": overview},
        errors=["销售服务费采用基金档案披露值"],
        metrics={1: metrics, 3: None},
    )
    second = FundSnapshot(code="000002", metrics={})
    return ComparisonResult(
        funds=[first, second],
        risk_free_rate=RiskFreeRate(
            annual_rate=0.012345,
            data_date=date(2026, 6, 30),
            source=rate_source,
        ),
        errors=["一只基金的部分字段获取失败"],
    )


def _headers(sheet) -> dict[str, int]:
    return {cell.value: cell.column for cell in sheet[1]}


def test_build_workbook_has_exact_sheets_and_long_form_rows():
    workbook = load_workbook(BytesIO(build_workbook(_result(), trading_days=252)))

    assert workbook.sheetnames == ["基金对比", "股票持仓", "债券持仓", "数据来源与口径"]
    assert workbook["基金对比"].max_row == 3
    assert workbook["股票持仓"].max_row == 2
    assert workbook["债券持仓"].max_row == 2
    assert workbook["股票持仓"]["B2"].value == "000001"
    assert workbook["债券持仓"]["D2"].value == "24国债09"


def test_build_workbook_preserves_numbers_and_applies_display_formats():
    workbook = load_workbook(BytesIO(build_workbook(_result(), trading_days=252)))
    comparison = workbook["基金对比"]
    comparison_headers = _headers(comparison)

    return_cell = comparison.cell(2, comparison_headers["近1年累计收益"])
    assert return_cell.value == 0.123456789
    assert return_cell.number_format == "0.00%"
    assert comparison.cell(2, comparison_headers["近3年累计收益"]).value == "数据不足"
    assert comparison.cell(2, comparison_headers["近5年夏普比率"]).value == "数据不足"
    assert comparison.cell(2, comparison_headers["基金规模（亿元）"]).value == 12.3456789
    assert comparison.cell(2, comparison_headers["成立日期"]).number_format == "yyyy-mm-dd"
    assert comparison.cell(2, comparison_headers["规模日期"]).number_format == "yyyy-mm-dd"
    assert comparison.freeze_panes == "A2"
    assert comparison.auto_filter.ref == comparison.dimensions

    sparse_base_columns = [
        header for header in comparison_headers if header not in {"基金代码"}
        and not header.startswith("近")
    ]
    for header in sparse_base_columns:
        assert comparison.cell(3, comparison_headers[header]).value == "暂无数据"
    for header in _headers(comparison):
        if header.startswith("近"):
            assert comparison.cell(3, comparison_headers[header]).value == "数据不足"

    stock = workbook["股票持仓"]
    weight_cell = stock.cell(2, _headers(stock)["占基金净值比例"])
    assert weight_cell.value == 0.06789123
    assert weight_cell.number_format == "0.00%"
    assert stock.cell(2, _headers(stock)["报告期"]).number_format == "yyyy-mm-dd"
    source_cell = stock.cell(2, _headers(stock)["数据来源"])
    assert source_cell.hyperlink.target == "https://example.com/holdings"
    assert stock.freeze_panes == "A2"


def test_build_workbook_has_clickable_provenance_and_complete_methodology():
    workbook = load_workbook(BytesIO(build_workbook(_result(), trading_days=252)))
    source_sheet = workbook["数据来源与口径"]
    values = [
        str(cell.value)
        for row in source_sheet.iter_rows()
        for cell in row
        if cell.value is not None
    ]

    link_cells = [
        cell
        for row in source_sheet.iter_rows()
        for cell in row
        if cell.hyperlink is not None
    ]
    urls = {cell.hyperlink.target for cell in link_cells}
    assert "https://example.com/overview" in urls
    assert "https://example.com/rate" in urls
    assert "https://akshare.akfamily.xyz/data/fund/fund_public.html" in urls
    assert any("AKShare" in value and "接口文档" in value for value in values)
    assert any("2026-06-30" in value for value in values)
    assert any("2026-07-01 09:30:00" in value for value in values)
    assert "缓存" in values
    source_headers = _headers(source_sheet)
    assert source_sheet.cell(2, source_headers["数据日期"]).number_format == "yyyy-mm-dd"
    assert (
        source_sheet.cell(2, source_headers["抓取时间"]).number_format
        == "yyyy-mm-dd hh:mm:ss"
    )
    assert source_sheet.cell(2, source_headers["缓存状态"]).value == "缓存"
    assert any(
        "000001" in value and "近1年" in value and "2025-06-30" in value
        and "2026-06-30" in value
        for value in values
    )
    assert any("累计收益" in value and "期末净值" in value for value in values)
    assert any("最大回撤" in value and "峰值" in value for value in values)
    assert any("年化波动率" in value and "252" in value for value in values)
    assert any("夏普比率" in value and "中债" in value for value in values)
    assert any(
        "(1 + 年化无风险利率) ** (1 / 年化交易日数) - 1" in value
        for value in values
    )

    warnings = [
        "历史业绩不代表未来表现。",
        "持仓来自基金定期报告，存在披露时滞。",
        "不同来源的数据更新时间可能不同。",
        "本工具仅作数据整理和风险信息展示，不构成投资建议。",
    ]
    for warning in warnings:
        assert warning in values

    assert source_sheet.freeze_panes == "A2"


def test_build_workbook_explicitly_states_missing_risk_free_rate():
    result = _result()
    result.risk_free_rate = None
    workbook = load_workbook(BytesIO(build_workbook(result, trading_days=250)))
    source_sheet = workbook["数据来源与口径"]
    values = [
        str(cell.value)
        for row in source_sheet.iter_rows()
        for cell in row
        if cell.value is not None
    ]

    assert any("无风险利率：暂无数据" in value for value in values)
    assert any("不以零利率替代" in value for value in values)
    assert any(
        "(1 + 年化无风险利率) ** (1 / 年化交易日数) - 1" in value
        for value in values
    )
