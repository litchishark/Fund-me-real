from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import TYPE_CHECKING

import pandas as pd

if TYPE_CHECKING:
    from fund_compare.analytics import PeriodMetrics


@dataclass(frozen=True)
class SourceRecord:
    label: str
    url: str
    data_date: date
    fetched_at: datetime
    cached: bool = False


@dataclass(frozen=True)
class Holding:
    asset_type: str
    code: str
    name: str
    weight: float
    report_period: date
    source: SourceRecord


@dataclass
class FundSnapshot:
    code: str
    name: str | None = None
    fund_type: str | None = None
    inception_date: date | None = None
    scale: float | None = None
    scale_date: date | None = None
    management_fee: str | None = None
    custody_fee: str | None = None
    sales_service_fee: str | None = None
    subscription_fee: str | None = None
    redemption_fee: str | None = None
    nav: pd.DataFrame = field(default_factory=pd.DataFrame)
    stock_holdings: list[Holding] = field(default_factory=list)
    bond_holdings: list[Holding] = field(default_factory=list)
    sources: list[SourceRecord] = field(default_factory=list)
    field_sources: dict[str, SourceRecord] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    metrics: dict[int, PeriodMetrics | None] = field(default_factory=dict)


@dataclass(frozen=True)
class RiskFreeRate:
    annual_rate: float
    data_date: date
    source: SourceRecord


@dataclass
class ComparisonResult:
    funds: list[FundSnapshot] = field(default_factory=list)
    risk_free_rate: RiskFreeRate | None = None
    errors: list[str] = field(default_factory=list)
