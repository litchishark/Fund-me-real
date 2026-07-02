from datetime import date, datetime

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import app
from fund_compare.models import FundSnapshot, Holding, RiskFreeRate, SourceRecord


@pytest.fixture(autouse=True)
def clear_app_cache():
    app.load_comparison_data.clear()
    yield
    app.load_comparison_data.clear()


def _source(label: str, url: str, *, cached: bool = False) -> SourceRecord:
    return SourceRecord(
        label=label,
        url=url,
        data_date=date(2026, 6, 30),
        fetched_at=datetime(2026, 7, 1, 9, 30),
        cached=cached,
    )


class FakeFundAdapter:
    def fetch(self, code: str) -> FundSnapshot:
        overview = _source("基金概况", "https://example.com/overview", cached=True)
        holdings = _source("定期报告持仓", "https://example.com/holdings")
        dates = pd.date_range("2020-06-30", "2026-06-30", freq="D")
        nav = pd.DataFrame(
            {
                "date": dates,
                "nav": [1 + index / 10_000 for index in range(len(dates))],
            }
        )
        return FundSnapshot(
            code=code,
            name="示例成长",
            fund_type="混合型",
            inception_date=date(2020, 1, 2),
            scale=12.34,
            scale_date=date(2026, 3, 31),
            management_fee="1.20%",
            custody_fee="0.20%",
            sales_service_fee="0.00%",
            subscription_fee="最高 1.50%",
            redemption_fee="按持有期分档",
            nav=nav,
            stock_holdings=[
                Holding(
                    asset_type="stock",
                    code="600000",
                    name="浦发银行",
                    weight=0.0678,
                    report_period=date(2026, 3, 31),
                    source=holdings,
                )
            ],
            bond_holdings=[
                Holding(
                    asset_type="bond",
                    code="019740",
                    name="24国债09",
                    weight=0.0456,
                    report_period=date(2026, 3, 31),
                    source=holdings,
                )
            ],
            sources=[overview, holdings],
            field_sources={
                "name": overview,
                "stock_holdings": holdings,
                "bond_holdings": holdings,
            },
            errors=["销售服务费采用基金档案披露值"],
        )


class FakeRateAdapter:
    def fetch(self) -> RiskFreeRate:
        source = _source(
            "中国债券信息网中债国债收益率曲线",
            "https://example.com/rate",
        )
        return RiskFreeRate(
            annual_rate=0.0123,
            data_date=date(2026, 6, 30),
            source=source,
        )


def _run_test_app():
    from unittest.mock import patch

    import app
    from test_app_smoke import FakeFundAdapter, FakeRateAdapter

    with (
        patch.object(app, "create_fund_adapter", FakeFundAdapter),
        patch.object(app, "create_rate_adapter", FakeRateAdapter),
    ):
        app.main()


def _app(monkeypatch) -> AppTest:
    del monkeypatch
    return AppTest.from_function(_run_test_app, default_timeout=10).run()


def test_initial_page_has_research_controls(monkeypatch):
    at = _app(monkeypatch)

    assert not at.exception
    assert at.title[0].value == "基金数据对比"
    assert at.text_area[0].label == "基金代码"
    assert at.number_input[0].value == 252
    assert {button.label for button in at.button} >= {"查询", "强制刷新"}


def test_invalid_code_feedback_is_specific(monkeypatch):
    at = _app(monkeypatch)

    at.text_area[0].input("000001, BAD").run()
    at.button(key="query").click().run()

    assert not at.exception
    assert any("BAD" in error.value for error in at.error)
    assert not at.dataframe


def test_query_renders_comparison_holdings_sources_warnings_and_export(monkeypatch):
    at = _app(monkeypatch)

    at.text_area[0].input("000001").run()
    at.button(key="query").click().run()

    assert not at.exception
    assert len(at.dataframe) == 3
    assert at.dataframe[0].value.iloc[0]["基金代码"] == "000001"
    assert any("000001" in expander.label for expander in at.expander)
    assert at.dataframe[1].value.iloc[0]["证券名称"] == "浦发银行"
    assert at.dataframe[2].value.iloc[0]["证券名称"] == "24国债09"

    markdown = "\n".join(element.value for element in at.markdown)
    assert "https://example.com/overview" in markdown
    assert "https://example.com/rate" in markdown
    assert "数据日期：2026-06-30" in markdown
    assert "累计收益" in markdown and "夏普比率" in markdown
    assert "历史业绩不代表未来表现" in markdown
    assert "不构成投资建议" in markdown
    assert "https://akshare.akfamily.xyz/data/fund/fund_public.html" in markdown

    downloads = at.get("download_button")
    assert len(downloads) == 1
    assert downloads[0].label == "下载 Excel"
    assert downloads[0].url.endswith(".xlsx")


def test_force_refresh_increments_only_the_nonce(monkeypatch):
    at = _app(monkeypatch)
    assert at.session_state["refresh_nonce"] == 0

    at.button(key="refresh").click().run()

    assert not at.exception
    assert at.session_state["refresh_nonce"] == 1


def test_cache_provenance_is_live_on_first_load_and_cached_on_second(monkeypatch):
    monkeypatch.setattr(app, "create_fund_adapter", FakeFundAdapter)
    monkeypatch.setattr(app, "create_rate_adapter", FakeRateAdapter)

    first = app.load_comparison_data(("000001",), 252, 0)
    second = app.load_comparison_data(("000001",), 252, 0)

    def cached_flags(result):
        fund = result.funds[0]
        return [
            *(source.cached for source in fund.sources),
            *(source.cached for source in fund.field_sources.values()),
            *(holding.source.cached for holding in fund.stock_holdings),
            *(holding.source.cached for holding in fund.bond_holdings),
            result.risk_free_rate.source.cached,
        ]

    assert cached_flags(first) and not any(cached_flags(first))
    assert all(cached_flags(second))


def test_accessible_accent_and_focus_colors_are_opaque():
    source = open(app.__file__, encoding="utf-8").read()

    assert "--cyan: #0B6674;" in source
    assert "outline: 3px solid #0B6674" in source
    assert "rgba(42,166,184,.42)" not in source
