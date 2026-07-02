# Final Review Fix Report

Date: 2026-07-02

## Scope

Implemented the five required final-review fixes while preserving partial field
errors, missing-data behavior, and the tool's non-advisory scope.

## RED evidence

### Initial focused regression run

Command:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_fund_adapter.py tests/test_app_smoke.py tests/test_exporter.py -q
```

Observed before production changes:

```text
8 failed, 15 passed in 2.12s
```

Expected failures:

1. January holdings did not query the prior report year, so both year-end stock
   and bond disclosures were absent.
2. `AkshareFundAdapter` did not accept deadline/backoff configuration and had no
   bounded retry/deadline helper.
3. The static AKShare documentation link was absent from the interface.
4. A first cache load retained fake pre-marked cache flags instead of truthfully
   reporting a live load.
5. The eyebrow and focus colors still used the old cyan/translucent outline.
6. The Excel methodology sheet did not contain the static AKShare documentation
   link.

### Timeout forwarding regression

Command:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_fund_adapter.py::test_akshare_call_passes_timeout_when_endpoint_declares_it -q
```

Observed before production changes:

```text
1 failed in 0.69s
TypeError: AkshareFundAdapter.__init__() got an unexpected keyword argument 'call_timeout'
```

This demonstrated that endpoint-declared timeout parameters were not supported.

## GREEN implementation and evidence

### Holdings and AKShare call behavior

- Stock and bond holdings query the current report year first and query the
  prior year only when the current-year frame is empty. A nonempty frame is
  passed through the existing newest-period normalization. That normalization
  still raises when the newest disclosed period has no valid weights, so it
  cannot silently select an older period.
- Every AKShare field call now has three total attempts, bounded backoff, and a
  configurable per-attempt deadline.
- Endpoint methods that declare `timeout` receive the deadline.
- Deadline enforcement uses daemon worker threads; a blocked client worker does
  not make interpreter shutdown wait for it.
- Exhausted transient failures continue to reach the existing field-level error
  collection.

Command:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_fund_adapter.py -q
```

Result:

```text
14 passed in 0.96s
```

### Cache provenance, UI contrast/link, and Excel link

- The cached function creates a UUID generation token only on cache creation.
  An uncached lock-protected registry identifies whether that generation has
  already been served. A newly created generation is therefore a miss, including
  after eviction; a repeated token is a hit.
- Each returned result is copied and all source records are rebuilt with one
  truthful status across fund sources, field sources, stock/bond holding sources,
  and the risk-free-rate source.
- The eyebrow and focus outline now use opaque `#0B6674`.
- The labeled AKShare public-fund interface documentation link is present in the
  page and as a static hyperlink in the Excel `数据来源与口径` sheet, separate
  from dated provenance records.

Command:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_app_smoke.py tests/test_exporter.py -q
```

Result:

```text
10 passed in 1.84s
```

## Final verification

Commands:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m compileall -q app.py src tests
git diff --check
```

Results:

```text
52 passed in 2.57s
compileall exit code 0
git diff --check exit code 0
```

No investment recommendation, ranking, or fabricated fallback value was added.

## Re-review follow-up: lazy prior-year holdings lookup

The final re-review identified that eagerly querying the prior year could discard
a valid current-year frame when the unnecessary prior endpoint failed. It could
also replace the correct malformed-current-period normalization error with the
prior endpoint error.

### RED

Command:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_fund_adapter.py::test_nonempty_current_holdings_skip_failing_prior_year_for_both_assets tests/test_fund_adapter.py::test_nonempty_malformed_current_holdings_do_not_query_or_fall_back_to_prior -q
```

Observed before the follow-up production change:

```text
2 failed in 0.72s
```

The first regression showed valid current stock and bond holdings becoming empty
after the prior endpoints raised. The second showed the stock call sequence as
`["2025", "2024"]` despite a nonempty malformed current-year frame.

### GREEN

The helper now returns the current-year frame immediately when it is nonempty,
and performs the prior-year request only when the current frame is empty.

Focused commands and results:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_fund_adapter.py::test_nonempty_current_holdings_skip_failing_prior_year_for_both_assets tests/test_fund_adapter.py::test_nonempty_malformed_current_holdings_do_not_query_or_fall_back_to_prior -q
# 2 passed in 0.45s

.\.venv\Scripts\python.exe -m pytest tests/test_fund_adapter.py -q
# 16 passed in 0.99s
```

Final verification:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
# 54 passed in 2.53s

.\.venv\Scripts\python.exe -m compileall -q app.py src tests
# exit code 0

git diff --check
# exit code 0
```
