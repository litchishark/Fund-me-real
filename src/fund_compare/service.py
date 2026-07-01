from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Protocol

from fund_compare.analytics import calculate_all_periods
from fund_compare.models import ComparisonResult, FundSnapshot, RiskFreeRate


class FundAdapter(Protocol):
    def fetch(self, code: str) -> FundSnapshot: ...


class RateAdapter(Protocol):
    def fetch(self) -> RiskFreeRate: ...


class ComparisonService:
    def __init__(self, fund_adapter: FundAdapter, rate_adapter: RateAdapter):
        self._fund_adapter = fund_adapter
        self._rate_adapter = rate_adapter

    def compare(
        self, codes: list[str], trading_days: int = 252
    ) -> ComparisonResult:
        unique_codes = list(dict.fromkeys(codes))
        funds = self._fetch_funds(unique_codes)

        risk_free_rate = None
        errors: list[str] = []
        try:
            risk_free_rate = self._rate_adapter.fetch()
        except Exception as exc:
            errors.append(str(exc))

        annual_rate = (
            None if risk_free_rate is None else risk_free_rate.annual_rate
        )
        for fund in funds:
            fund.metrics = calculate_all_periods(
                fund.nav,
                annual_risk_free_rate=annual_rate,
                trading_days=trading_days,
            )

        return ComparisonResult(
            funds=funds,
            risk_free_rate=risk_free_rate,
            errors=errors,
        )

    def _fetch_funds(self, codes: list[str]) -> list[FundSnapshot]:
        funds: list[FundSnapshot | None] = [None] * len(codes)
        max_workers = min(8, max(1, len(codes)))

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_positions = {
                executor.submit(self._fund_adapter.fetch, code): (position, code)
                for position, code in enumerate(codes)
            }
            for future in as_completed(future_positions):
                position, code = future_positions[future]
                try:
                    funds[position] = future.result()
                except Exception as exc:
                    funds[position] = FundSnapshot(code=code, errors=[str(exc)])

        return [fund for fund in funds if fund is not None]
