from datetime import date, datetime

from fund_compare.models import FundSnapshot, SourceRecord


def test_fund_snapshot_tracks_independent_per_field_sources():
    source = SourceRecord(
        label="基金概况",
        url="https://example.com/fund/000001",
        data_date=date(2026, 6, 30),
        fetched_at=datetime(2026, 7, 1, 9, 0),
    )
    first = FundSnapshot(code="000001")
    second = FundSnapshot(code="110022")

    first.field_sources["name"] = source

    assert first.field_sources == {"name": source}
    assert second.field_sources == {}
    assert first.field_sources is not second.field_sources
