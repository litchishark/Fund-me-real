import math
import re
import time
from collections.abc import Callable
from datetime import date, datetime
from html.parser import HTMLParser

import requests
from tenacity import Retrying, stop_after_attempt, wait_exponential

from fund_compare.models import RiskFreeRate, SourceRecord


CHINABOND_SOURCE_URL = (
    "https://yield.chinabond.com.cn/cbweb-pbc-web/pbc/more?locale=cn_zh"
)
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml",
}


class RateUnavailableError(RuntimeError):
    """Raised when ChinaBond does not provide a dated one-year yield."""


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell_parts: list[str] | None = None

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "table":
            self._table = []
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in {"th", "td"} and self._row is not None:
            self._cell_parts = []

    def handle_data(self, data: str) -> None:
        if self._cell_parts is not None:
            self._cell_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"th", "td"} and self._row is not None:
            text = "".join(self._cell_parts or ())
            self._row.append(" ".join(text.split()))
            self._cell_parts = None
        elif tag == "tr" and self._row is not None and self._table is not None:
            self._table.append(self._row)
            self._row = None
            self._cell_parts = None
        elif tag == "table" and self._table is not None:
            self.tables.append(self._table)
            self._table = None


def _parse_one_year_yield(payload: str) -> tuple[float, date]:
    """Extract the dated one-year government yield from ChinaBond HTML."""
    if not isinstance(payload, str) or not payload.strip():
        raise RateUnavailableError("ChinaBond returned an empty response")

    parser = _TableParser()
    parser.feed(payload)

    observations: list[tuple[date, float]] = []
    for table in parser.tables:
        for header_index, header in enumerate(table):
            term_index = _one_year_column(header)
            data_date = _date_from_cells(header)
            if term_index is None or data_date is None:
                continue

            section_rows = table[header_index + 1 :]
            next_header = next(
                (
                    index
                    for index, row in enumerate(section_rows)
                    if _one_year_column(row) is not None
                    and _date_from_cells(row) is not None
                ),
                len(section_rows),
            )
            for row in section_rows[:next_header]:
                if not row or row[0].strip() != "中债国债收益率曲线":
                    continue
                if term_index >= len(row):
                    break
                try:
                    percent = float(row[term_index].replace(",", "").strip())
                except (TypeError, ValueError):
                    break
                if math.isfinite(percent):
                    observations.append((data_date, percent / 100))
                break

    if observations:
        data_date, annual_rate = max(observations, key=lambda item: item[0])
        return annual_rate, data_date

    raise RateUnavailableError(
        "ChinaBond response has no dated one-year government-bond yield"
    )


def _one_year_column(cells: list[str]) -> int | None:
    return next(
        (
            index
            for index, cell in enumerate(cells)
            if re.fullmatch(r"1\s*年", cell)
        ),
        None,
    )


def _date_from_cells(cells: list[str]) -> date | None:
    for cell in cells:
        match = re.search(r"\b(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})", cell)
        if match is None:
            continue
        try:
            return date(*(int(part) for part in match.groups()))
        except ValueError:
            return None
    return None


class ChinaBondRateAdapter:
    """Fetch the latest published one-year China government-bond yield."""

    def __init__(
        self,
        session: requests.Session | None = None,
        *,
        clock: Callable[[], datetime] = datetime.now,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self._session = session or requests.Session()
        self._clock = clock
        self._sleeper = sleeper

    def fetch(self) -> RiskFreeRate:
        try:
            for attempt in Retrying(
                stop=stop_after_attempt(3),
                wait=wait_exponential(multiplier=1, min=1, max=4),
                sleep=self._sleeper,
                reraise=True,
            ):
                with attempt:
                    response = self._session.get(
                        CHINABOND_SOURCE_URL,
                        headers=_HEADERS,
                        timeout=(5, 15),
                    )
                    response.raise_for_status()
                    annual_rate, data_date = _parse_one_year_yield(response.text)
        except Exception as exc:
            raise RateUnavailableError(
                "Unable to obtain the dated one-year ChinaBond yield"
            ) from exc

        fetched_at = self._clock()
        source = SourceRecord(
            label="中国债券信息网中债国债收益率曲线",
            url=CHINABOND_SOURCE_URL,
            data_date=data_date,
            fetched_at=fetched_at,
        )
        return RiskFreeRate(
            annual_rate=annual_rate,
            data_date=data_date,
            source=source,
        )
