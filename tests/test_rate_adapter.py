from datetime import date, datetime

import pytest

from fund_compare.adapters.rates import (
    CHINABOND_SOURCE_URL,
    ChinaBondRateAdapter,
    RateUnavailableError,
    _parse_one_year_yield,
)


NOW = datetime(2025, 1, 3, 9, 15)
REPRESENTATIVE_PAYLOAD = """
<table>
  <thead>
    <tr>
      <th>2025-01-02(%)</th><th>3月</th><th>6月</th><th>1年</th><th>3年</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td>中债国债收益率曲线</td><td>0.9000</td><td>1.0000</td><td>1.2345</td><td>1.5000</td>
    </tr>
    <tr>
      <td>中债商业银行普通债收益率曲线(AAA)</td><td>1.1000</td><td>1.2000</td><td>9.9999</td><td>1.6000</td>
    </tr>
  </tbody>
</table>
"""


class FakeResponse:
    def __init__(self, text: str):
        self.text = text

    def raise_for_status(self) -> None:
        return None


class FakeSession:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_parser_extracts_dated_one_year_government_yield_as_annual_decimal():
    annual_rate, data_date = _parse_one_year_yield(REPRESENTATIVE_PAYLOAD)

    assert annual_rate == pytest.approx(0.012345)
    assert data_date == date(2025, 1, 2)


def test_parser_keeps_table_pairing_and_selects_latest_valid_observation():
    payload = """
    <table>
      <tr><th>2025-01-09(%)</th><th>1年</th></tr>
      <tr><td>中债商业银行普通债收益率曲线(AAA)</td><td>9.9999</td></tr>
    </table>
    <table>
      <tr><th>2025-01-02(%)</th><th>1年</th></tr>
      <tr><td>中债国债收益率曲线</td><td>1.2222</td></tr>
    </table>
    <table>
      <tr><th>2025-01-06(%)</th><th>1年</th></tr>
      <tr><td>中债国债收益率曲线</td><td>1.6666</td></tr>
    </table>
    """

    annual_rate, data_date = _parse_one_year_yield(payload)

    assert annual_rate == pytest.approx(0.016666)
    assert data_date == date(2025, 1, 6)


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "<html><body>no yield table</body></html>",
        REPRESENTATIVE_PAYLOAD.replace("1.2345", "--"),
        REPRESENTATIVE_PAYLOAD.replace("2025-01-02", "not-a-date"),
        REPRESENTATIVE_PAYLOAD.replace("中债国债收益率曲线", "其他收益率曲线", 1),
    ],
)
def test_parser_rejects_empty_or_malformed_payloads(payload):
    with pytest.raises(RateUnavailableError):
        _parse_one_year_yield(payload)


def test_fetch_uses_chinabond_contract_and_returns_dated_provenance():
    session = FakeSession([FakeResponse(REPRESENTATIVE_PAYLOAD)])
    adapter = ChinaBondRateAdapter(
        session=session,
        clock=lambda: NOW,
        sleeper=lambda _: None,
    )

    result = adapter.fetch()

    assert result.annual_rate == pytest.approx(0.012345)
    assert result.data_date == date(2025, 1, 2)
    assert result.source.label == "中国债券信息网中债国债收益率曲线"
    assert result.source.url == CHINABOND_SOURCE_URL
    assert result.source.data_date == result.data_date
    assert result.source.fetched_at == NOW
    assert result.source.cached is False
    assert len(session.calls) == 1
    url, kwargs = session.calls[0]
    assert url == CHINABOND_SOURCE_URL
    assert kwargs["timeout"] == (5, 15)
    assert kwargs["headers"]["Accept"] == "text/html,application/xhtml+xml"
    assert kwargs["headers"]["User-Agent"].startswith("Mozilla/5.0")


def test_fetch_retries_three_times_then_raises_rate_unavailable_without_fallback():
    session = FakeSession(
        [
            TimeoutError("first"),
            TimeoutError("second"),
            TimeoutError("third"),
        ]
    )
    adapter = ChinaBondRateAdapter(
        session=session,
        clock=lambda: NOW,
        sleeper=lambda _: None,
    )

    with pytest.raises(RateUnavailableError):
        adapter.fetch()

    assert len(session.calls) == 3
