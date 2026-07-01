import math
from dataclasses import FrozenInstanceError
from datetime import date

import pandas as pd
import pytest

from fund_compare.analytics import calculate_all_periods, calculate_period_metrics


def test_calculates_cumulative_return_and_peak_to_trough_drawdown():
    nav = pd.DataFrame(
        {
            "date": pd.to_datetime(
                ["2023-01-02", "2023-04-03", "2023-07-03", "2024-01-02"]
            ),
            "nav": [100.0, 120.0, 90.0, 110.0],
        }
    )

    metrics = calculate_period_metrics(
        nav, years=1, annual_risk_free_rate=0.0, as_of="2024-01-02"
    )

    assert metrics is not None
    assert metrics.years == 1
    assert metrics.start_date == date(2023, 1, 2)
    assert metrics.end_date == date(2024, 1, 2)
    assert metrics.cumulative_return == pytest.approx(0.10)
    assert metrics.max_drawdown == pytest.approx(-0.25)
    with pytest.raises(FrozenInstanceError):
        metrics.years = 2


def test_zero_volatility_returns_no_sharpe_ratio():
    nav = pd.DataFrame(
        {
            "date": pd.to_datetime(
                ["2023-01-02", "2023-06-01", "2023-09-01", "2024-01-02"]
            ),
            "nav": [100.0, 100.0, 100.0, 100.0],
        }
    )

    metrics = calculate_period_metrics(
        nav, years=1, annual_risk_free_rate=0.0, as_of="2024-01-02"
    )

    assert metrics is not None
    assert metrics.annual_volatility == pytest.approx(0.0)
    assert metrics.sharpe_ratio is None


def test_one_daily_return_keeps_period_metrics_with_no_sharpe_ratio():
    nav = pd.DataFrame(
        {
            "date": pd.to_datetime(["2023-01-01", "2024-01-01"]),
            "nav": [100.0, 110.0],
        }
    )

    metrics = calculate_period_metrics(
        nav, years=1, annual_risk_free_rate=0.0, as_of="2024-01-01"
    )

    assert metrics is not None
    assert metrics.cumulative_return == pytest.approx(0.10)
    assert metrics.max_drawdown == pytest.approx(0.0)
    assert metrics.annual_volatility is None
    assert metrics.sharpe_ratio is None


def test_returns_none_when_first_nav_after_target_is_more_than_seven_days_late():
    nav = pd.DataFrame(
        {
            "date": pd.to_datetime(["2023-01-10", "2023-06-01", "2024-01-01"]),
            "nav": [100.0, 105.0, 110.0],
        }
    )

    assert (
        calculate_period_metrics(
            nav, years=1, annual_risk_free_rate=0.0, as_of="2024-01-01"
        )
        is None
    )


def test_uses_first_valid_nav_on_or_after_target_date():
    nav = pd.DataFrame(
        {
            "date": [
                "not-a-date",
                "2022-12-30",
                "2023-01-03",
                "2023-01-03",
                "2023-01-05",
                "2024-01-01",
            ],
            "nav": [999.0, 90.0, "invalid", 100.0, 105.0, 120.0],
        }
    )

    metrics = calculate_period_metrics(
        nav, years=1, annual_risk_free_rate=0.0, as_of="2024-01-01"
    )

    assert metrics is not None
    assert metrics.start_date == date(2023, 1, 3)
    assert metrics.end_date == date(2024, 1, 1)
    assert metrics.cumulative_return == pytest.approx(0.20)


def test_normalizes_timestamps_before_deduplicating_nav_dates():
    nav = pd.DataFrame(
        {
            "date": [
                "2023-01-01 09:00:00",
                "2023-01-01 16:00:00",
                "2023-06-01 16:00:00",
                "2024-01-01 16:00:00",
            ],
            "nav": [90.0, 100.0, 105.0, 110.0],
        }
    )

    metrics = calculate_period_metrics(
        nav, years=1, annual_risk_free_rate=0.0, as_of="2024-01-01"
    )

    assert metrics is not None
    assert metrics.start_date == date(2023, 1, 1)
    assert metrics.end_date == date(2024, 1, 1)
    assert metrics.cumulative_return == pytest.approx(0.10)


def test_daily_nav_series_has_exact_annualized_volatility_and_sharpe_ratio():
    dates = pd.date_range("2023-01-01", "2024-01-01", freq="D")
    daily_returns = pd.Series(
        [0.01 if day % 2 == 0 else -0.005 for day in range(len(dates) - 1)]
    )
    nav_values = pd.concat(
        [pd.Series([100.0]), 100.0 * (1.0 + daily_returns).cumprod()],
        ignore_index=True,
    )
    nav = pd.DataFrame(
        {
            "date": dates,
            "nav": nav_values,
        }
    )
    annual_risk_free_rate = 0.03

    metrics = calculate_period_metrics(
        nav,
        years=1,
        annual_risk_free_rate=annual_risk_free_rate,
        as_of="2024-01-01",
    )
    zero_rate_metrics = calculate_period_metrics(
        nav, years=1, annual_risk_free_rate=0.0, as_of="2024-01-01"
    )

    assert metrics is not None
    assert zero_rate_metrics is not None
    assert metrics.annual_volatility == pytest.approx(0.11922179170117497)
    assert metrics.sharpe_ratio == pytest.approx(5.079755451280733)
    assert zero_rate_metrics.sharpe_ratio is not None
    assert metrics.sharpe_ratio < zero_rate_metrics.sharpe_ratio


def test_drops_nonpositive_nav_values_and_returns_only_finite_metrics():
    nav = pd.DataFrame(
        {
            "date": pd.to_datetime(
                [
                    "2023-01-01",
                    "2023-01-02",
                    "2023-01-03",
                    "2023-01-04",
                    "2024-01-01",
                ]
            ),
            "nav": [100.0, 0.0, 101.0, -5.0, 103.0],
        }
    )

    metrics = calculate_period_metrics(
        nav, years=1, annual_risk_free_rate=0.0, as_of="2024-01-01"
    )

    assert metrics is not None
    assert metrics.cumulative_return == pytest.approx(0.03)
    assert metrics.max_drawdown == pytest.approx(0.0)
    assert all(
        math.isfinite(value)
        for value in (
            metrics.cumulative_return,
            metrics.max_drawdown,
            metrics.annual_volatility,
            metrics.sharpe_ratio,
        )
    )


@pytest.mark.parametrize("invalid_nav", [0.0, -1.0])
def test_returns_none_when_nonpositive_nav_leaves_insufficient_history(invalid_nav):
    nav = pd.DataFrame(
        {
            "date": pd.to_datetime(
                ["2023-01-01", "2023-06-01", "2024-01-01"]
            ),
            "nav": [100.0, invalid_nav, invalid_nav],
        }
    )

    assert (
        calculate_period_metrics(
            nav, years=1, annual_risk_free_rate=0.0, as_of="2024-01-01"
        )
        is None
    )


def test_calculate_all_periods_returns_one_three_and_five_year_results():
    dates = pd.date_range("2019-01-01", "2024-01-01", freq="D")
    nav = pd.DataFrame(
        {
            "date": dates,
            "nav": [100.0 + day * 0.01 for day in range(len(dates))],
        }
    )

    results = calculate_all_periods(
        nav, annual_risk_free_rate=0.0, as_of="2024-01-01"
    )

    assert list(results) == [1, 3, 5]
    assert all(results[years] is not None for years in (1, 3, 5))


def test_missing_risk_free_rate_calculates_metrics_without_sharpe():
    dates = pd.date_range("2023-01-01", "2024-01-01", freq="D")
    nav = pd.DataFrame(
        {
            "date": dates,
            "nav": [
                100.0 + day * 0.01 + (day % 2) * 0.005
                for day in range(len(dates))
            ],
        }
    )

    metrics = calculate_period_metrics(
        nav, years=1, annual_risk_free_rate=None, as_of="2024-01-01"
    )

    assert metrics is not None
    assert metrics.cumulative_return > 0
    assert metrics.annual_volatility is not None
    assert metrics.sharpe_ratio is None
