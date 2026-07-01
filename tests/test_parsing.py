from fund_compare.parsing import parse_fund_codes


def test_parse_codes_accepts_common_separators_and_deduplicates():
    valid, invalid = parse_fund_codes(
        "000001, 110022\n000001 005827，161725；001632;003096"
    )
    assert valid == ["000001", "110022", "005827", "161725", "001632", "003096"]
    assert invalid == []


def test_parse_codes_reports_invalid_tokens():
    valid, invalid = parse_fund_codes("000001 abc 12345 1234567")
    assert valid == ["000001"]
    assert invalid == ["abc", "12345", "1234567"]


def test_parse_codes_rejects_full_width_digits():
    valid, invalid = parse_fund_codes("000001 １２３４５６")
    assert valid == ["000001"]
    assert invalid == ["１２３４５６"]
