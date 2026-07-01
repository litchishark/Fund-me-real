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
                "2024-01-01 16:00:00",
            ],
            "nav": [90.0, 100.0, 110.0],
        }
    )

    metrics = calculate_period_metrics(
        nav, years=1, annual_risk_free_rate=0.0, as_of="2024-01-01"
    )

    assert metrics is not None
    assert metrics.start_date == date(2023, 1, 1)
    assert metrics.end_date == date(2024, 1, 1)
    assert metrics.cumulative_return == pytest.approx(0.10)


def test_nonzero_risk_free_rate_reduces_sharpe_ratio():
    nav = pd.DataFrame(
        {
            "date": pd.to_datetime(
                ["2023-01-02", "2023-04-03", "2023-07-03", "2024-01-02"]
            ),
            "nav": [100.0, 110.0, 108.0, 125.0],
        }
    )

    zero_rate = calculate_period_metrics(
        nav, years=1, annual_risk_free_rate=0.0, as_of="2024-01-02"
    )
    nonzero_rate = calculate_period_metrics(
        nav, years=1, annual_risk_free_rate=0.05, as_of="2024-01-02"
    )

    assert zero_rate is not None and zero_rate.sharpe_ratio is not None
    assert nonzero_rate is not None and nonzero_rate.sharpe_ratio is not None
    assert nonzero_rate.sharpe_ratio < zero_rate.sharpe_ratio


def test_fewer_than_two_daily_returns_has_no_sharpe_ratio():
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
    assert pd.isna(metrics.annual_volatility)
    assert metrics.sharpe_ratio is None


def test_calculate_all_periods_returns_one_three_and_five_year_results():
    nav = pd.DataFrame(
        {
            "date": pd.date_range("2019-01-01", "2024-01-01", freq="YS"),
            "nav": [100.0, 105.0, 110.0, 120.0, 130.0, 140.0],
        }
    )

    results = calculate_all_periods(
        nav, annual_risk_free_rate=0.0, as_of="2024-01-01"
    )

    assert list(results) == [1, 3, 5]
    assert all(results[years] is not None for years in (1, 3, 5))
