from datetime import date, datetime
from threading import Event, current_thread
from time import monotonic

import pandas as pd
import pytest

from fund_compare.adapters.funds import AkshareFundAdapter
from fund_compare.sources import eastmoney_urls


NOW = datetime(2025, 1, 2, 10, 30)


class FakeAkshare:
    def __init__(self, *, bond_error: Exception | None = None):
        self.bond_error = bond_error
        self.symbols: list[str] = []

    def fund_individual_basic_info_xq(self, symbol: str) -> pd.DataFrame:
        self.symbols.append(symbol)
        return pd.DataFrame(
            {
                "item": ["基金简称", "基金类型", "成立时间", "资产规模", "规模日期"],
                "value": [
                    "示例成长混合C",
                    "混合型-偏股",
                    "2020-03-04",
                    "12.50亿元",
                    "2024-09-30",
                ],
            }
        )

    def fund_fee_em(self, symbol: str, indicator: str) -> pd.DataFrame:
        self.symbols.append(symbol)
        if indicator == "运作费用":
            return pd.DataFrame(
                {
                    "费用类型": ["管理费率", "托管费率", "销售服务费率"],
                    "年费率": ["1.20%", "0.20%", "0.40%"],
                }
            )
        if indicator == "申购费率":
            return pd.DataFrame(
                {
                    "申购金额": ["小于100万元", "100万元及以上"],
                    "标准费率": ["1.50%", "每笔1000元"],
                }
            )
        if indicator == "赎回费率":
            return pd.DataFrame(
                {
                    "持有期限": ["少于7日", "7日及以上"],
                    "标准费率": ["1.50%", "0.00%"],
                }
            )
        raise AssertionError(f"unexpected fee indicator: {indicator}")

    def fund_open_fund_info_em(
        self, symbol: str, indicator: str
    ) -> pd.DataFrame:
        self.symbols.append(symbol)
        assert indicator == "单位净值走势"
        return pd.DataFrame(
            {
                "净值日期": ["2025-01-01", "bad-date", "2024-12-31"],
                "单位净值": ["1.23", "9.99", "1.20"],
                "日增长率": ["2.50%", "1.00%", "-0.50%"],
            }
        )

    def fund_portfolio_hold_em(self, symbol: str, date: str) -> pd.DataFrame:
        self.symbols.append(symbol)
        assert date in {"2025", "2024"}
        if date == "2024":
            return pd.DataFrame()
        return pd.DataFrame(
            {
                "股票代码": ["600519"],
                "股票名称": ["贵州茅台"],
                "占净值比例": ["8.25%"],
                "季度": ["2024年4季度股票投资明细"],
            }
        )

    def fund_portfolio_bond_hold_em(
        self, symbol: str, date: str
    ) -> pd.DataFrame:
        self.symbols.append(symbol)
        assert date in {"2025", "2024"}
        if date == "2024":
            return pd.DataFrame()
        if self.bond_error is not None:
            raise self.bond_error
        return pd.DataFrame(
            {
                "债券代码": ["019547"],
                "债券名称": ["16国债19"],
                "占净值比例": [3.5],
                "季度": ["2024年4季度债券投资明细"],
            }
        )


def test_eastmoney_urls_are_human_facing_and_preserve_share_code():
    assert eastmoney_urls("012345") == {
        "overview": "https://fundf10.eastmoney.com/jbgk_012345.html",
        "fees": "https://fundf10.eastmoney.com/jjfl_012345.html",
        "nav": "https://fundf10.eastmoney.com/jjjz_012345.html",
        "holdings": "https://fundf10.eastmoney.com/ccmx_012345.html",
        "akshare_docs": "https://akshare.akfamily.xyz/data/fund/fund_public.html",
    }


def test_fetch_normalizes_all_successful_fund_categories_with_provenance():
    client = FakeAkshare()

    result = AkshareFundAdapter(client, clock=lambda: NOW).fetch("012345")

    assert result.code == "012345"
    assert result.name == "示例成长混合C"
    assert result.fund_type == "混合型-偏股"
    assert result.inception_date == date(2020, 3, 4)
    assert result.scale == pytest.approx(12.5)
    assert result.scale_date == date(2024, 9, 30)
    assert result.management_fee == "1.20%"
    assert result.custody_fee == "0.20%"
    assert result.sales_service_fee == "0.40%"
    assert result.subscription_fee == "小于100万元：1.50%；100万元及以上：每笔1000元"
    assert result.redemption_fee == "少于7日：1.50%；7日及以上：0.00%"
    assert result.nav["date"].tolist() == [
        pd.Timestamp("2024-12-31"),
        pd.Timestamp("2025-01-01"),
    ]
    assert result.nav["nav"].tolist() == pytest.approx([1.2, 1.23])
    assert result.nav["daily_return"].tolist() == pytest.approx([-0.005, 0.025])
    assert [(item.asset_type, item.code, item.name) for item in result.stock_holdings] == [
        ("stock", "600519", "贵州茅台")
    ]
    assert result.stock_holdings[0].weight == pytest.approx(0.0825)
    assert result.stock_holdings[0].report_period == date(2024, 12, 31)
    assert [(item.asset_type, item.code, item.name) for item in result.bond_holdings] == [
        ("bond", "019547", "16国债19")
    ]
    assert result.bond_holdings[0].weight == pytest.approx(0.035)
    assert result.bond_holdings[0].report_period == date(2024, 12, 31)
    assert result.errors == []
    assert set(result.field_sources) == {
        "name",
        "fund_type",
        "inception_date",
        "scale",
        "scale_date",
        "management_fee",
        "custody_fee",
        "sales_service_fee",
        "subscription_fee",
        "redemption_fee",
        "nav",
        "stock_holdings",
        "bond_holdings",
    }
    assert all(source.fetched_at == NOW for source in result.sources)
    assert result.field_sources["name"].url.endswith("jbgk_012345.html")
    assert result.field_sources["management_fee"].url.endswith("jjfl_012345.html")
    assert result.field_sources["nav"].data_date == date(2025, 1, 1)
    assert result.field_sources["stock_holdings"] is result.stock_holdings[0].source
    assert client.symbols and set(client.symbols) == {"012345"}


def test_bond_endpoint_failure_keeps_other_fetched_categories():
    client = FakeAkshare(bond_error=TimeoutError("接口超时"))

    result = AkshareFundAdapter(client, clock=lambda: NOW).fetch("012345")

    assert result.name == "示例成长混合C"
    assert result.stock_holdings
    assert result.bond_holdings == []
    assert "bond_holdings" not in result.field_sources
    assert result.errors == ["债券持仓：接口超时"]


class MultiPeriodAkshare(FakeAkshare):
    def fund_portfolio_hold_em(self, symbol: str, date: str) -> pd.DataFrame:
        if date == "2024":
            return pd.DataFrame()
        latest = pd.DataFrame(
            {
                "股票代码": [f"S{number:02d}" for number in range(1, 13)],
                "股票名称": [f"股票{number}" for number in range(1, 13)],
                "占净值比例": [f"{number}%" for number in range(1, 13)],
                "季度": ["2024年4季度股票投资明细"] * 12,
            }
        )
        older = pd.DataFrame(
            {
                "股票代码": ["OLD-S"],
                "股票名称": ["旧股票"],
                "占净值比例": ["99%"],
                "季度": ["2024年3季度股票投资明细"],
            }
        )
        return pd.concat([older, latest], ignore_index=True)

    def fund_portfolio_bond_hold_em(
        self, symbol: str, date: str
    ) -> pd.DataFrame:
        if date == "2024":
            return pd.DataFrame()
        latest = pd.DataFrame(
            {
                "债券代码": [f"B{number:02d}" for number in range(1, 12)],
                "债券名称": [f"债券{number}" for number in range(1, 12)],
                "占净值比例": [number for number in range(1, 12)],
                "季度": ["2024年3季度债券投资明细"] * 11,
            }
        )
        newer_stock_period_only = pd.DataFrame(
            {
                "债券代码": ["OLD-B"],
                "债券名称": ["旧债券"],
                "占净值比例": [99],
                "季度": ["2024年2季度债券投资明细"],
            }
        )
        return pd.concat([newer_stock_period_only, latest], ignore_index=True)


def test_holdings_select_latest_period_per_asset_then_sort_and_cap_at_ten():
    result = AkshareFundAdapter(
        MultiPeriodAkshare(), clock=lambda: NOW
    ).fetch("012345")

    assert [item.code for item in result.stock_holdings] == [
        "S12",
        "S11",
        "S10",
        "S09",
        "S08",
        "S07",
        "S06",
        "S05",
        "S04",
        "S03",
    ]
    assert {item.report_period for item in result.stock_holdings} == {
        date(2024, 12, 31)
    }
    assert result.field_sources["stock_holdings"].data_date == date(2024, 12, 31)
    assert [item.code for item in result.bond_holdings] == [
        "B11",
        "B10",
        "B09",
        "B08",
        "B07",
        "B06",
        "B05",
        "B04",
        "B03",
        "B02",
    ]
    assert {item.report_period for item in result.bond_holdings} == {
        date(2024, 9, 30)
    }
    assert result.field_sources["bond_holdings"].data_date == date(2024, 9, 30)


class MalformedPercentageAkshare(FakeAkshare):
    def fund_open_fund_info_em(
        self, symbol: str, indicator: str
    ) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "净值日期": ["2025-01-01", "2025-01-02", "2025-01-03"],
                "单位净值": ["1.20", "1.21", "1.22"],
                "日增长率": ["1.00%", "--", "-0.50%"],
            }
        )

    def fund_portfolio_hold_em(self, symbol: str, date: str) -> pd.DataFrame:
        if date == "2024":
            return pd.DataFrame()
        return pd.DataFrame(
            {
                "股票代码": ["VALID-1", "INVALID", "VALID-2"],
                "股票名称": ["有效一", "无效", "有效二"],
                "占净值比例": ["8.25%", "--", 3.5],
                "季度": ["2024年4季度股票投资明细"] * 3,
            }
        )


def test_malformed_daily_return_is_nan_without_discarding_nav_siblings():
    result = AkshareFundAdapter(
        MalformedPercentageAkshare(), clock=lambda: NOW
    ).fetch("012345")

    assert result.nav["nav"].tolist() == pytest.approx([1.2, 1.21, 1.22])
    assert result.nav["daily_return"].iloc[0] == pytest.approx(0.01)
    assert pd.isna(result.nav["daily_return"].iloc[1])
    assert result.nav["daily_return"].iloc[2] == pytest.approx(-0.005)
    assert "nav" in result.field_sources
    assert not any(error.startswith("净值走势：") for error in result.errors)


def test_malformed_holding_weight_skips_only_that_row():
    result = AkshareFundAdapter(
        MalformedPercentageAkshare(), clock=lambda: NOW
    ).fetch("012345")

    assert [item.code for item in result.stock_holdings] == [
        "VALID-1",
        "VALID-2",
    ]
    assert [item.weight for item in result.stock_holdings] == pytest.approx(
        [0.0825, 0.035]
    )
    assert "stock_holdings" in result.field_sources
    assert not any(error.startswith("股票持仓：") for error in result.errors)


class InvalidLatestHoldingsAkshare(FakeAkshare):
    def fund_portfolio_hold_em(self, symbol: str, date: str) -> pd.DataFrame:
        if date == "2024":
            return pd.DataFrame()
        return pd.DataFrame(
            {
                "股票代码": ["OLDER", "LATEST-1", "LATEST-2"],
                "股票名称": ["旧报告期", "最新一", "最新二"],
                "占净值比例": ["9.00%", "--", "--"],
                "季度": [
                    "2024年3季度股票投资明细",
                    "2024年4季度股票投资明细",
                    "2024年4季度股票投资明细",
                ],
            }
        )


def test_invalid_latest_holding_weights_do_not_fall_back_to_older_period():
    result = AkshareFundAdapter(
        InvalidLatestHoldingsAkshare(), clock=lambda: NOW
    ).fetch("012345")

    assert result.stock_holdings == []
    assert "stock_holdings" not in result.field_sources
    assert "股票持仓：最新报告期无有效权重" in result.errors


class YearBoundaryHoldingsAkshare(FakeAkshare):
    def fund_portfolio_hold_em(self, symbol: str, date: str) -> pd.DataFrame:
        if date == "2025":
            return pd.DataFrame()
        assert date == "2024"
        return pd.DataFrame(
            {
                "股票代码": ["YEAR-END-STOCK"],
                "股票名称": ["跨年股票"],
                "占净值比例": ["7.25%"],
                "季度": ["2024年4季度股票投资明细"],
            }
        )

    def fund_portfolio_bond_hold_em(
        self, symbol: str, date: str
    ) -> pd.DataFrame:
        if date == "2025":
            return pd.DataFrame()
        assert date == "2024"
        return pd.DataFrame(
            {
                "债券代码": ["YEAR-END-BOND"],
                "债券名称": ["跨年债券"],
                "占净值比例": ["4.50%"],
                "季度": ["2024年4季度债券投资明细"],
            }
        )


def test_january_holdings_fall_back_to_latest_disclosure_from_prior_query_year():
    result = AkshareFundAdapter(
        YearBoundaryHoldingsAkshare(), clock=lambda: NOW
    ).fetch("012345")

    assert [holding.code for holding in result.stock_holdings] == [
        "YEAR-END-STOCK"
    ]
    assert [holding.code for holding in result.bond_holdings] == [
        "YEAR-END-BOND"
    ]
    assert result.stock_holdings[0].report_period == date(2024, 12, 31)
    assert result.bond_holdings[0].report_period == date(2024, 12, 31)


class CurrentHoldingsWithFailingPriorYear(FakeAkshare):
    def __init__(self):
        super().__init__()
        self.stock_years: list[str] = []
        self.bond_years: list[str] = []

    def fund_portfolio_hold_em(self, symbol: str, date: str) -> pd.DataFrame:
        self.stock_years.append(date)
        if date == "2024":
            raise AssertionError("prior stock year must not be called")
        return super().fund_portfolio_hold_em(symbol, date)

    def fund_portfolio_bond_hold_em(
        self, symbol: str, date: str
    ) -> pd.DataFrame:
        self.bond_years.append(date)
        if date == "2024":
            raise AssertionError("prior bond year must not be called")
        return super().fund_portfolio_bond_hold_em(symbol, date)


def test_nonempty_current_holdings_skip_failing_prior_year_for_both_assets():
    client = CurrentHoldingsWithFailingPriorYear()

    result = AkshareFundAdapter(client, clock=lambda: NOW).fetch("012345")

    assert result.stock_holdings
    assert result.bond_holdings
    assert client.stock_years == ["2025"]
    assert client.bond_years == ["2025"]
    assert not any(
        error.startswith(("股票持仓：", "债券持仓："))
        for error in result.errors
    )


class MalformedCurrentWithFailingPriorYear(InvalidLatestHoldingsAkshare):
    def __init__(self):
        super().__init__()
        self.stock_years: list[str] = []

    def fund_portfolio_hold_em(self, symbol: str, date: str) -> pd.DataFrame:
        self.stock_years.append(date)
        if date == "2024":
            raise AssertionError("prior stock year must not be called")
        return super().fund_portfolio_hold_em(symbol, date)


def test_nonempty_malformed_current_holdings_do_not_query_or_fall_back_to_prior():
    client = MalformedCurrentWithFailingPriorYear()

    result = AkshareFundAdapter(client, clock=lambda: NOW).fetch("012345")

    assert result.stock_holdings == []
    assert client.stock_years == ["2025"]
    assert "股票持仓：最新报告期无有效权重" in result.errors


def test_akshare_call_retries_transient_failure_then_succeeds():
    attempts = 0

    def flaky() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ConnectionError("temporary")
        return "ok"

    adapter = AkshareFundAdapter(
        object(),
        clock=lambda: NOW,
        call_timeout=0.1,
        retry_backoff=(0, 0),
    )

    assert adapter._call_akshare(flaky) == "ok"
    assert attempts == 3


def test_akshare_call_preserves_error_after_three_transient_failures():
    attempts = 0

    def unavailable() -> None:
        nonlocal attempts
        attempts += 1
        raise ConnectionError("still unavailable")

    adapter = AkshareFundAdapter(
        object(),
        clock=lambda: NOW,
        call_timeout=0.1,
        retry_backoff=(0, 0),
    )

    with pytest.raises(ConnectionError, match="still unavailable"):
        adapter._call_akshare(unavailable)
    assert attempts == 3


def test_akshare_call_timeout_is_bounded_and_blocked_worker_is_daemon():
    release = Event()
    worker_daemon: list[bool] = []

    def blocked() -> None:
        worker_daemon.append(current_thread().daemon)
        release.wait(5)

    adapter = AkshareFundAdapter(
        object(),
        clock=lambda: NOW,
        call_timeout=0.01,
        retry_backoff=(0, 0),
    )
    started = monotonic()
    try:
        with pytest.raises(TimeoutError, match="AKShare"):
            adapter._call_akshare(blocked)
    finally:
        release.set()

    assert monotonic() - started < 0.2
    assert worker_daemon == [True, True, True]


def test_akshare_call_passes_timeout_when_endpoint_declares_it():
    received: list[float] = []

    def timeout_aware(*, timeout: float) -> str:
        received.append(timeout)
        return "ok"

    adapter = AkshareFundAdapter(
        object(),
        clock=lambda: NOW,
        call_timeout=1.25,
        retry_backoff=(0, 0),
    )

    assert adapter._call_akshare(timeout_aware) == "ok"
    assert received == [1.25]


class CurrentAkshareContract(FakeAkshare):
    def fund_individual_basic_info_xq(self, symbol: str) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "item": ["基金名称", "基金类型", "成立时间", "最新规模"],
                "value": [
                    "示例当前契约基金",
                    "混合型",
                    "2024-06-25",
                    "12.50亿元（2026-03-31）",
                ],
            }
        )

    def fund_fee_em(self, symbol: str, indicator: str) -> pd.DataFrame:
        if indicator == "运作费用":
            return pd.DataFrame(
                [
                    [
                        "管理费率",
                        "1.20%",
                        "托管费率",
                        "0.20%",
                        "销售服务费率",
                        "0.40%",
                    ]
                ]
            )
        if indicator == "申购费率（前端）":
            return pd.DataFrame(
                {
                    "适用金额": ["小于100万元"],
                    "原费率|天天基金优惠费率": ["1.50%|0.15%"],
                }
            )
        if indicator == "赎回费率":
            return pd.DataFrame(
                {
                    "适用期限": ["少于7日"],
                    "赎回费率": ["1.50%"],
                }
            )
        raise AssertionError(f"unexpected fee indicator: {indicator}")


def test_current_akshare_overview_and_fee_contract_is_normalized():
    result = AkshareFundAdapter(
        CurrentAkshareContract(), clock=lambda: NOW
    ).fetch("012345")

    assert result.name == "示例当前契约基金"
    assert result.scale == pytest.approx(12.5)
    assert result.scale_date == date(2026, 3, 31)
    assert result.management_fee == "1.20%"
    assert result.custody_fee == "0.20%"
    assert result.sales_service_fee == "0.40%"
    assert result.subscription_fee == "小于100万元：1.50%"
    assert result.redemption_fee == "少于7日：1.50%"
    assert not any(
        error.startswith(("基本信息：", "运作费用：", "申购费率：", "赎回费率："))
        for error in result.errors
    )


class CurrentNoSubscriptionFeeAkshare(CurrentAkshareContract):
    def fund_fee_em(self, symbol: str, indicator: str) -> pd.DataFrame:
        if indicator == "申购费率（前端）":
            return pd.DataFrame()
        return super().fund_fee_em(symbol, indicator)


def test_empty_current_subscription_table_means_fee_is_unavailable():
    result = AkshareFundAdapter(
        CurrentNoSubscriptionFeeAkshare(), clock=lambda: NOW
    ).fetch("012345")

    assert result.subscription_fee is None
    assert not any(error.startswith("申购费率：") for error in result.errors)
