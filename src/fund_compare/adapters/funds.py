import inspect
import queue
import re
import threading
import time
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

import pandas as pd

from fund_compare.models import FundSnapshot, Holding, SourceRecord
from fund_compare.sources import eastmoney_urls


class AkshareFundAdapter:
    """Normalize AKShare public-fund endpoints into a FundSnapshot."""

    def __init__(
        self,
        client: Any,
        clock: Callable[[], datetime],
        *,
        call_timeout: float = 15.0,
        retry_backoff: tuple[float, float] = (0.1, 0.25),
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._client = client
        self._clock = clock
        self._call_timeout = call_timeout
        self._retry_backoff = retry_backoff
        self._sleep = sleep

    def _call_akshare(self, operation: Callable[..., Any], /, **kwargs: Any) -> Any:
        call_kwargs = dict(kwargs)
        try:
            parameters = inspect.signature(operation).parameters
        except (TypeError, ValueError):
            parameters = {}
        if "timeout" in parameters and "timeout" not in call_kwargs:
            call_kwargs["timeout"] = self._call_timeout

        last_error: BaseException | None = None
        for attempt in range(3):
            outcome: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)

            def invoke() -> None:
                try:
                    outcome.put((True, operation(**call_kwargs)))
                except BaseException as exc:
                    outcome.put((False, exc))

            worker = threading.Thread(
                target=invoke,
                name=f"akshare-{getattr(operation, '__name__', 'call')}",
                daemon=True,
            )
            worker.start()
            try:
                succeeded, value = outcome.get(timeout=self._call_timeout)
            except queue.Empty:
                last_error = TimeoutError(
                    f"AKShare call exceeded {self._call_timeout:g} seconds"
                )
            else:
                if succeeded:
                    return value
                if not isinstance(value, (ConnectionError, TimeoutError, OSError)):
                    raise value
                last_error = value

            if attempt < 2:
                self._sleep(self._retry_backoff[attempt])

        assert last_error is not None
        raise last_error

    def fetch(self, code: str) -> FundSnapshot:
        snapshot = FundSnapshot(code=code)
        fetched_at = self._clock()
        urls = eastmoney_urls(code)
        loaders = (
            ("基本信息", self._fetch_overview),
            ("运作费用", self._fetch_operation_fees),
            ("申购费率", self._fetch_subscription_fee),
            ("赎回费率", self._fetch_redemption_fee),
            ("净值走势", self._fetch_nav),
            ("股票持仓", self._fetch_stock_holdings),
            ("债券持仓", self._fetch_bond_holdings),
        )
        for error_label, loader in loaders:
            try:
                loader(snapshot, code, fetched_at, urls)
            except Exception as exc:
                snapshot.errors.append(f"{error_label}：{exc}")
        return snapshot

    def _fetch_overview(
        self,
        snapshot: FundSnapshot,
        code: str,
        fetched_at: datetime,
        urls: dict[str, str],
    ) -> None:
        frame = self._call_akshare(
            self._client.fund_individual_basic_info_xq, symbol=code
        )
        values = dict(zip(frame["item"], frame["value"], strict=False))
        snapshot.name = _text_or_none(
            values.get("基金简称", values.get("基金名称"))
        )
        snapshot.fund_type = _text_or_none(values.get("基金类型"))
        snapshot.inception_date = _parse_date(values.get("成立时间"))
        scale_value = values.get("资产规模", values.get("最新规模"))
        snapshot.scale = _parse_scale(scale_value)
        snapshot.scale_date = _parse_date(values.get("规模日期"))
        if snapshot.scale_date is None:
            snapshot.scale_date = _parse_embedded_date(scale_value)

        fields = {
            "name": snapshot.name,
            "fund_type": snapshot.fund_type,
            "inception_date": snapshot.inception_date,
            "scale": snapshot.scale,
            "scale_date": snapshot.scale_date,
        }
        data_date = snapshot.scale_date or fetched_at.date()
        self._record_source(
            snapshot,
            "基金基本信息",
            urls["overview"],
            data_date,
            fetched_at,
            [field for field, value in fields.items() if value is not None],
        )

    def _fetch_operation_fees(
        self,
        snapshot: FundSnapshot,
        code: str,
        fetched_at: datetime,
        urls: dict[str, str],
    ) -> None:
        frame = self._call_akshare(
            self._client.fund_fee_em, symbol=code, indicator="运作费用"
        )
        fees = _operation_fees(frame)
        snapshot.management_fee = _text_or_none(fees.get("管理费率"))
        snapshot.custody_fee = _text_or_none(fees.get("托管费率"))
        snapshot.sales_service_fee = _text_or_none(fees.get("销售服务费率"))
        fields = {
            "management_fee": snapshot.management_fee,
            "custody_fee": snapshot.custody_fee,
            "sales_service_fee": snapshot.sales_service_fee,
        }
        self._record_source(
            snapshot,
            "基金运作费用",
            urls["fees"],
            fetched_at.date(),
            fetched_at,
            [field for field, value in fields.items() if value is not None],
        )

    def _fetch_subscription_fee(
        self,
        snapshot: FundSnapshot,
        code: str,
        fetched_at: datetime,
        urls: dict[str, str],
    ) -> None:
        try:
            frame = self._call_akshare(
                self._client.fund_fee_em,
                symbol=code,
                indicator="申购费率（前端）",
            )
        except (AssertionError, KeyError):
            frame = self._call_akshare(
                self._client.fund_fee_em, symbol=code, indicator="申购费率"
            )
        snapshot.subscription_fee = _format_fee_tiers(
            frame,
            ("申购金额", "适用金额"),
            ("标准费率", "原费率", "费率", "原费率|天天基金优惠费率"),
        )
        if snapshot.subscription_fee is not None:
            self._record_source(
                snapshot,
                "基金申购费率",
                urls["fees"],
                fetched_at.date(),
                fetched_at,
                ["subscription_fee"],
            )

    def _fetch_redemption_fee(
        self,
        snapshot: FundSnapshot,
        code: str,
        fetched_at: datetime,
        urls: dict[str, str],
    ) -> None:
        frame = self._call_akshare(
            self._client.fund_fee_em, symbol=code, indicator="赎回费率"
        )
        snapshot.redemption_fee = _format_fee_tiers(
            frame,
            ("持有期限", "适用期限"),
            ("标准费率", "赎回费率", "费率", "原费率"),
        )
        if snapshot.redemption_fee is not None:
            self._record_source(
                snapshot,
                "基金赎回费率",
                urls["fees"],
                fetched_at.date(),
                fetched_at,
                ["redemption_fee"],
            )

    def _fetch_nav(
        self,
        snapshot: FundSnapshot,
        code: str,
        fetched_at: datetime,
        urls: dict[str, str],
    ) -> None:
        frame = self._call_akshare(
            self._client.fund_open_fund_info_em,
            symbol=code,
            indicator="单位净值走势",
        )
        normalized = pd.DataFrame(
            {
                "date": pd.to_datetime(frame["净值日期"], errors="coerce"),
                "nav": pd.to_numeric(frame["单位净值"], errors="coerce"),
                "daily_return": frame["日增长率"].map(_parse_percentage),
            }
        )
        normalized = (
            normalized.dropna(subset=["date"])
            .sort_values("date")
            .reset_index(drop=True)
        )
        snapshot.nav = normalized
        if not normalized.empty:
            data_date = normalized["date"].max().date()
            self._record_source(
                snapshot,
                "基金单位净值走势",
                urls["nav"],
                data_date,
                fetched_at,
                ["nav"],
            )

    def _fetch_stock_holdings(
        self,
        snapshot: FundSnapshot,
        code: str,
        fetched_at: datetime,
        urls: dict[str, str],
    ) -> None:
        frame = self._fetch_holding_years(
            self._client.fund_portfolio_hold_em, code, fetched_at.year
        )
        snapshot.stock_holdings = self._normalize_holdings(
            frame,
            asset_type="stock",
            code_column="股票代码",
            name_column="股票名称",
            fetched_at=fetched_at,
            source_url=urls["holdings"],
        )
        if snapshot.stock_holdings:
            source = snapshot.stock_holdings[0].source
            snapshot.sources.append(source)
            snapshot.field_sources["stock_holdings"] = source

    def _fetch_bond_holdings(
        self,
        snapshot: FundSnapshot,
        code: str,
        fetched_at: datetime,
        urls: dict[str, str],
    ) -> None:
        frame = self._fetch_holding_years(
            self._client.fund_portfolio_bond_hold_em, code, fetched_at.year
        )
        snapshot.bond_holdings = self._normalize_holdings(
            frame,
            asset_type="bond",
            code_column="债券代码",
            name_column="债券名称",
            fetched_at=fetched_at,
            source_url=urls["holdings"],
        )
        if snapshot.bond_holdings:
            source = snapshot.bond_holdings[0].source
            snapshot.sources.append(source)
            snapshot.field_sources["bond_holdings"] = source

    def _fetch_holding_years(
        self,
        operation: Callable[..., pd.DataFrame],
        code: str,
        current_year: int,
    ) -> pd.DataFrame:
        current = self._call_akshare(
            operation, symbol=code, date=str(current_year)
        )
        if not current.empty:
            return current
        return self._call_akshare(
            operation, symbol=code, date=str(current_year - 1)
        )

    @staticmethod
    def _normalize_holdings(
        frame: pd.DataFrame,
        *,
        asset_type: str,
        code_column: str,
        name_column: str,
        fetched_at: datetime,
        source_url: str,
    ) -> list[Holding]:
        period_rows: list[tuple[pd.Series, date]] = []
        for _, row in frame.iterrows():
            report_period = _parse_report_period(row.get("季度"))
            if report_period is not None:
                period_rows.append((row, report_period))
        if not period_rows:
            return []

        data_date = max(report_period for _, report_period in period_rows)
        parsed_rows = [
            (row, report_period, weight)
            for row, report_period in period_rows
            if report_period == data_date
            if (weight := _parse_percentage(row.get("占净值比例"))) is not None
        ]
        if not parsed_rows:
            raise ValueError("最新报告期无有效权重")
        selected_rows = sorted(
            parsed_rows,
            key=lambda row: row[2],
            reverse=True,
        )[:10]
        source = SourceRecord(
            label=f"{'股票' if asset_type == 'stock' else '债券'}持仓",
            url=source_url,
            data_date=data_date,
            fetched_at=fetched_at,
        )
        return [
            Holding(
                asset_type=asset_type,
                code=str(row[code_column]),
                name=str(row[name_column]),
                weight=weight,
                report_period=report_period,
                source=source,
            )
            for row, report_period, weight in selected_rows
        ]

    @staticmethod
    def _record_source(
        snapshot: FundSnapshot,
        label: str,
        url: str,
        data_date: date,
        fetched_at: datetime,
        fields: list[str],
    ) -> None:
        if not fields:
            return
        source = SourceRecord(
            label=label,
            url=url,
            data_date=data_date,
            fetched_at=fetched_at,
        )
        snapshot.sources.append(source)
        for field in fields:
            snapshot.field_sources[field] = source


def _text_or_none(value: Any) -> str | None:
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    return text or None


def _parse_date(value: Any) -> date | None:
    parsed = pd.to_datetime(value, errors="coerce")
    return None if pd.isna(parsed) else parsed.date()


def _parse_scale(value: Any) -> float | None:
    text = _text_or_none(value)
    if text is None:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", text.replace(",", ""))
    return float(match.group()) if match else None


def _parse_embedded_date(value: Any) -> date | None:
    text = _text_or_none(value)
    if text is None:
        return None
    match = re.search(r"\d{4}-\d{1,2}-\d{1,2}", text)
    return None if match is None else _parse_date(match.group())


def _parse_percentage(value: Any) -> float | None:
    if value is None or pd.isna(value):
        return None
    text = str(value).strip().removesuffix("%")
    parsed = pd.to_numeric(text, errors="coerce")
    return None if pd.isna(parsed) else float(parsed) / 100


def _operation_fees(frame: pd.DataFrame) -> dict[str, Any]:
    if {"费用类型", "年费率"}.issubset(frame.columns):
        return dict(zip(frame["费用类型"], frame["年费率"], strict=False))

    fees: dict[str, Any] = {}
    for row in frame.itertuples(index=False, name=None):
        for index in range(0, len(row) - 1, 2):
            label = _text_or_none(row[index])
            if label is not None:
                fees[label] = row[index + 1]
    return fees


def _first_column(frame: pd.DataFrame, candidates: tuple[str, ...]) -> str:
    for candidate in candidates:
        if candidate in frame.columns:
            return candidate
    raise KeyError(candidates[0])


def _standard_fee(value: Any) -> Any:
    if isinstance(value, str) and "|" in value:
        return value.split("|", 1)[0].strip()
    return value


def _format_fee_tiers(
    frame: pd.DataFrame,
    condition_columns: str | tuple[str, ...],
    fee_columns: str | tuple[str, ...],
) -> str | None:
    if frame.empty:
        return None
    if isinstance(condition_columns, str):
        condition_columns = (condition_columns,)
    if isinstance(fee_columns, str):
        fee_columns = (fee_columns,)
    condition_column = _first_column(frame, condition_columns)
    fee_column = _first_column(frame, fee_columns)
    tiers = [
        f"{condition}：{_standard_fee(fee)}"
        for condition, fee in zip(
            frame[condition_column], frame[fee_column], strict=False
        )
        if not pd.isna(condition) and not pd.isna(fee)
    ]
    return "；".join(tiers) or None


def _parse_report_period(value: Any) -> date | None:
    text = _text_or_none(value)
    if text is None:
        return None
    match = re.search(r"(\d{4})年([1-4])季度", text)
    if match is None:
        return None
    year, quarter = map(int, match.groups())
    month = quarter * 3
    day = 31 if month in (3, 12) else 30
    return date(year, month, day)
