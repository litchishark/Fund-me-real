from __future__ import annotations

from datetime import date, datetime
from threading import Barrier, Lock

import pandas as pd
import pytest

from fund_compare.analytics import calculate_period_metrics
from fund_compare.models import FundSnapshot, RiskFreeRate, SourceRecord
from fund_compare.service import ComparisonService


def _five_year_nav() -> pd.DataFrame:
    dates = pd.date_range("2019-01-01", "2024-01-01", freq="D")
    returns = [0.001 if index % 3 else -0.0005 for index in range(len(dates) - 1)]
    values = [100.0]
    for daily_return in returns:
        values.append(values[-1] * (1.0 + daily_return))
    return pd.DataFrame({"date": dates, "nav": values})


class StaticRateAdapter:
    def __init__(
        self,
        result: RiskFreeRate | None = None,
        error: Exception | None = None,
    ):
        self.result = result
        self.error = error
        self.calls = 0

    def fetch(self) -> RiskFreeRate:
        self.calls += 1
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result


class ConcurrentFundAdapter:
    def __init__(self):
        self.barrier = Barrier(2, timeout=2)
        self._lock = Lock()
        self.calls: list[str] = []

    def fetch(self, code: str) -> FundSnapshot:
        with self._lock:
            self.calls.append(code)
        self.barrier.wait()
        return FundSnapshot(code=code, name=f"Fund {code}", nav=_five_year_nav())


def test_compare_deduplicates_codes_preserves_order_and_fetches_concurrently(rate):
    fund_adapter = ConcurrentFundAdapter()
    rate_adapter = StaticRateAdapter(result=rate)

    result = ComparisonService(fund_adapter, rate_adapter).compare(
        ["110022", "000001", "110022"]
    )

    assert [fund.code for fund in result.funds] == ["110022", "000001"]
    assert sorted(fund_adapter.calls) == ["000001", "110022"]
    assert [fund.name for fund in result.funds] == [
        "Fund 110022",
        "Fund 000001",
    ]
    assert all(not fund.errors for fund in result.funds)
    assert all(
        all(fund.metrics[years] is not None for years in (1, 3, 5))
        for fund in result.funds
    )
    assert rate_adapter.calls == 1


def test_compare_isolates_a_failed_fund_and_calculates_all_periods(rate):
    class PartiallyFailingAdapter:
        def fetch(self, code: str) -> FundSnapshot:
            if code == "999999":
                raise RuntimeError("fund endpoint unavailable")
            return FundSnapshot(code=code, name="Usable", nav=_five_year_nav())

    result = ComparisonService(
        PartiallyFailingAdapter(), StaticRateAdapter(result=rate)
    ).compare(["999999", "000001"], trading_days=250)

    failed, usable = result.funds
    assert failed.code == "999999"
    assert failed.name is None
    assert failed.nav.empty
    assert failed.errors == ["fund endpoint unavailable"]
    assert failed.metrics == {1: None, 3: None, 5: None}
    assert list(usable.metrics) == [1, 3, 5]
    assert all(usable.metrics[years] is not None for years in (1, 3, 5))
    assert all(
        usable.metrics[years].sharpe_ratio is not None for years in (1, 3, 5)
    )
    expected = calculate_period_metrics(
        usable.nav,
        years=1,
        annual_risk_free_rate=rate.annual_rate,
        trading_days=250,
    )
    default_days = calculate_period_metrics(
        usable.nav,
        years=1,
        annual_risk_free_rate=rate.annual_rate,
        trading_days=252,
    )
    assert expected is not None
    assert default_days is not None
    assert usable.metrics[1].annual_volatility == pytest.approx(
        expected.annual_volatility
    )
    assert usable.metrics[1].annual_volatility != pytest.approx(
        default_days.annual_volatility
    )


def test_unavailable_rate_keeps_non_sharpe_metrics_and_records_error():
    class SuccessfulFundAdapter:
        def fetch(self, code: str) -> FundSnapshot:
            return FundSnapshot(code=code, nav=_five_year_nav())

    rate_adapter = StaticRateAdapter(error=RuntimeError("ChinaBond unavailable"))
    result = ComparisonService(SuccessfulFundAdapter(), rate_adapter).compare(
        ["000001"]
    )

    assert result.risk_free_rate is None
    assert result.errors == ["ChinaBond unavailable"]
    assert rate_adapter.calls == 1
    assert list(result.funds[0].metrics) == [1, 3, 5]
    for metrics in result.funds[0].metrics.values():
        assert metrics is not None
        assert metrics.cumulative_return != 0
        assert metrics.max_drawdown < 0
        assert metrics.annual_volatility is not None
        assert metrics.annual_volatility > 0
        assert metrics.sharpe_ratio is None


@pytest.fixture
def rate(source_record) -> RiskFreeRate:
    return RiskFreeRate(
        annual_rate=0.02,
        data_date=source_record.data_date,
        source=source_record,
    )


@pytest.fixture
def source_record():
    return SourceRecord(
        label="ChinaBond",
        url="https://example.com/rate",
        data_date=date(2024, 1, 1),
        fetched_at=datetime(2024, 1, 2),
    )
