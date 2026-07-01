import math
from dataclasses import dataclass
from datetime import date

import pandas as pd


@dataclass(frozen=True)
class PeriodMetrics:
    years: int
    start_date: date
    end_date: date
    cumulative_return: float
    max_drawdown: float
    annual_volatility: float | None
    sharpe_ratio: float | None


def _normalize_nav(nav: pd.DataFrame) -> pd.DataFrame:
    if not {"date", "nav"}.issubset(nav.columns):
        return pd.DataFrame(columns=["date", "nav"])

    normalized = nav.loc[:, ["date", "nav"]].copy()
    normalized["date"] = pd.to_datetime(
        normalized["date"], errors="coerce", format="mixed"
    ).dt.normalize()
    normalized["nav"] = pd.to_numeric(normalized["nav"], errors="coerce")
    normalized = normalized.dropna(subset=["date", "nav"])
    normalized = normalized[
        normalized["nav"].map(math.isfinite) & (normalized["nav"] > 0)
    ]
    normalized = normalized.drop_duplicates(subset="date", keep="last")
    return normalized.sort_values("date").reset_index(drop=True)


def calculate_period_metrics(
    nav: pd.DataFrame,
    years: int,
    annual_risk_free_rate: float | None,
    trading_days: int = 252,
    as_of=None,
) -> PeriodMetrics | None:
    normalized = _normalize_nav(nav)
    if normalized.empty:
        return None

    end_limit = (
        normalized["date"].max()
        if as_of is None
        else pd.to_datetime(as_of, errors="coerce")
    )
    if pd.isna(end_limit):
        return None
    end_limit = pd.Timestamp(end_limit).normalize()

    target_start = end_limit - pd.DateOffset(years=years)
    available = normalized[
        (normalized["date"] >= target_start) & (normalized["date"] <= end_limit)
    ]
    if available.empty:
        return None

    start = available["date"].iloc[0]
    if start > target_start + pd.Timedelta(days=7):
        return None

    daily = available["nav"].pct_change().dropna()
    if daily.empty or not daily.map(math.isfinite).all():
        return None

    cumulative_return = available["nav"].iloc[-1] / available["nav"].iloc[0] - 1
    drawdown = available["nav"] / available["nav"].cummax() - 1
    max_drawdown = drawdown.min()
    if not all(math.isfinite(value) for value in (cumulative_return, max_drawdown)):
        return None

    daily_std = None
    annual_volatility = None
    if len(daily) >= 2:
        daily_std = daily.std(ddof=1)
        calculated_volatility = daily_std * math.sqrt(trading_days)
        if not all(math.isfinite(value) for value in (daily_std, calculated_volatility)):
            return None
        annual_volatility = calculated_volatility

    sharpe_ratio = None
    if (
        daily_std is not None
        and daily_std != 0
        and annual_risk_free_rate is not None
        and math.isfinite(annual_risk_free_rate)
        and annual_risk_free_rate > -1
    ):
        daily_risk_free_rate = (
            (1 + annual_risk_free_rate) ** (1 / trading_days) - 1
        )
        calculated_sharpe = (
            (daily - daily_risk_free_rate).mean() / daily_std
        ) * math.sqrt(trading_days)
        if math.isfinite(calculated_sharpe):
            sharpe_ratio = calculated_sharpe

    return PeriodMetrics(
        years=years,
        start_date=start.date(),
        end_date=available["date"].iloc[-1].date(),
        cumulative_return=float(cumulative_return),
        max_drawdown=float(max_drawdown),
        annual_volatility=(
            None if annual_volatility is None else float(annual_volatility)
        ),
        sharpe_ratio=None if sharpe_ratio is None else float(sharpe_ratio),
    )


def calculate_all_periods(
    nav: pd.DataFrame,
    annual_risk_free_rate: float | None,
    trading_days: int = 252,
    as_of=None,
) -> dict[int, PeriodMetrics | None]:
    return {
        years: calculate_period_metrics(
            nav,
            years=years,
            annual_risk_free_rate=annual_risk_free_rate,
            trading_days=trading_days,
            as_of=as_of,
        )
        for years in (1, 3, 5)
    }
