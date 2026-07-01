# Fund Comparison Tool Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a locally runnable Streamlit tool that compares multiple mainland China public funds, computes transparent return/risk metrics, shows source links, and exports a four-sheet Excel workbook.

**Architecture:** A typed domain package separates deterministic analytics and normalization from network adapters. AKShare is the primary fund-data gateway, with Eastmoney page links retained as provenance; an independent ChinaBond adapter supplies the one-year government-bond yield. A service composes partial results without letting one failed field abort the comparison, while Streamlit owns caching and presentation.

**Tech Stack:** Python 3.11+, Streamlit, pandas, NumPy, AKShare, requests, tenacity, openpyxl, pytest

## Global Constraints

- Cover mainland China public funds identified by exact six-digit share-class codes.
- Show management, custody, sales-service, subscription, and redemption fees.
- Show cumulative returns and maximum drawdown, annualized volatility, and Sharpe ratio for trailing 1/3/5-year periods.
- Use the latest available one-year China government-bond yield from ChinaBond; do not silently substitute another rate.
- Show separately the latest disclosed top-ten stock and top-ten bond holdings.
- Every fetched value must retain a source URL, data date, fetch time, and cache status.
- Missing data must be explicit and must not abort otherwise valid funds.
- The application must not output buy, sell, hold, ranking, or allocation recommendations.
- The Excel workbook must contain `基金对比`, `股票持仓`, `债券持仓`, and `数据来源与口径`.

---

## File Structure

```text
app.py                              Streamlit composition and presentation
pyproject.toml                      Runtime and test dependencies
README.md                           Install, run, scope, and data caveats
src/fund_compare/__init__.py        Package marker
src/fund_compare/models.py          Typed domain records and provenance
src/fund_compare/parsing.py         Fund-code parsing and validation
src/fund_compare/analytics.py       Pure trailing-period calculations
src/fund_compare/sources.py         Canonical human-facing source URLs
src/fund_compare/adapters/funds.py  AKShare/Eastmoney fund adapter
src/fund_compare/adapters/rates.py  ChinaBond one-year yield adapter
src/fund_compare/service.py         Partial-result orchestration
src/fund_compare/exporter.py        Four-sheet Excel generation
tests/test_parsing.py
tests/test_analytics.py
tests/test_fund_adapter.py
tests/test_rate_adapter.py
tests/test_service.py
tests/test_exporter.py
tests/test_app_smoke.py
```

### Task 1: Project foundation, domain records, and code parsing

**Files:**
- Create: `pyproject.toml`
- Create: `src/fund_compare/__init__.py`
- Create: `src/fund_compare/models.py`
- Create: `src/fund_compare/parsing.py`
- Create: `tests/test_parsing.py`

**Interfaces:**
- Produces: `parse_fund_codes(raw: str) -> tuple[list[str], list[str]]`
- Produces: `SourceRecord`, `Holding`, `FundSnapshot`, `RiskFreeRate`, and `ComparisonResult` dataclasses.

- [ ] **Step 1: Write failing parsing tests**

```python
from fund_compare.parsing import parse_fund_codes

def test_parse_codes_accepts_common_separators_and_deduplicates():
    valid, invalid = parse_fund_codes("000001, 110022\n000001 005827")
    assert valid == ["000001", "110022", "005827"]
    assert invalid == []

def test_parse_codes_reports_invalid_tokens():
    valid, invalid = parse_fund_codes("000001 abc 12345 1234567")
    assert valid == ["000001"]
    assert invalid == ["abc", "12345", "1234567"]
```

- [ ] **Step 2: Run tests and confirm import failure**

Run: `python -m pytest tests/test_parsing.py -v`  
Expected: FAIL because `fund_compare` does not exist.

- [ ] **Step 3: Add packaging and typed records**

Use a `src` package in `pyproject.toml`, require Python `>=3.11`, and declare runtime dependencies `streamlit`, `pandas`, `numpy`, `akshare`, `requests`, `tenacity`, and `openpyxl`; add `pytest` under the `test` optional dependency.

Define immutable `SourceRecord(label, url, data_date, fetched_at, cached=False)`, `Holding(asset_type, code, name, weight, report_period, source)`, and `RiskFreeRate(annual_rate, data_date, source)`. Define mutable `FundSnapshot` with optional basic fields, fee display strings, NAV `DataFrame`, stock/bond holding lists, sources, and errors. Define `ComparisonResult(funds, risk_free_rate, errors)`.

Implement parsing as:

```python
TOKEN_SPLIT = re.compile(r"[\s,，;；]+")

def parse_fund_codes(raw: str) -> tuple[list[str], list[str]]:
    tokens = [item for item in TOKEN_SPLIT.split(raw.strip()) if item]
    valid, invalid = [], []
    for token in tokens:
        target = valid if re.fullmatch(r"\d{6}", token) else invalid
        if token not in target:
            target.append(token)
    return valid, invalid
```

- [ ] **Step 4: Run foundation tests**

Run: `python -m pytest tests/test_parsing.py -v`  
Expected: 2 passed.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml src/fund_compare tests/test_parsing.py
git commit -m "feat: add fund comparison domain foundation"
```

### Task 2: Deterministic return and risk analytics

**Files:**
- Create: `src/fund_compare/analytics.py`
- Create: `tests/test_analytics.py`

**Interfaces:**
- Consumes: NAV data with `date: datetime64[ns]` and `nav: float`.
- Produces: `calculate_period_metrics(nav, years, annual_risk_free_rate, trading_days=252, as_of=None) -> PeriodMetrics | None`
- Produces: `calculate_all_periods(...) -> dict[int, PeriodMetrics | None]`.

- [ ] **Step 1: Write failing metric tests**

Create tests using fixed daily NAV series for: cumulative return, a known peak-to-trough drawdown, zero-volatility Sharpe returning `None`, insufficient history returning `None`, and a nonzero risk-free rate reducing Sharpe. Assert `start_date` is the first available date on or after `as_of - DateOffset(years=n)`.

- [ ] **Step 2: Run tests and confirm failure**

Run: `python -m pytest tests/test_analytics.py -v`  
Expected: FAIL because analytics functions do not exist.

- [ ] **Step 3: Implement pure analytics**

Define:

```python
@dataclass(frozen=True)
class PeriodMetrics:
    years: int
    start_date: date
    end_date: date
    cumulative_return: float
    max_drawdown: float
    annual_volatility: float
    sharpe_ratio: float | None
```

Normalize dates, drop invalid/duplicate rows, require a NAV observation at or before the target start tolerance of seven calendar days, and calculate:

```python
daily = window["nav"].pct_change().dropna()
cumulative = window["nav"].iloc[-1] / window["nav"].iloc[0] - 1
drawdown = window["nav"] / window["nav"].cummax() - 1
volatility = daily.std(ddof=1) * math.sqrt(trading_days)
daily_rf = (1 + annual_risk_free_rate) ** (1 / trading_days) - 1
sharpe = ((daily - daily_rf).mean() / daily.std(ddof=1)) * math.sqrt(trading_days)
```

Return `None` for insufficient history, and `None` Sharpe for fewer than two daily returns or zero standard deviation.

- [ ] **Step 4: Run analytics tests**

Run: `python -m pytest tests/test_analytics.py -v`  
Expected: all analytics tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/fund_compare/analytics.py tests/test_analytics.py
git commit -m "feat: calculate trailing fund risk metrics"
```

### Task 3: Fund source URLs and AKShare adapter

**Files:**
- Create: `src/fund_compare/sources.py`
- Create: `src/fund_compare/adapters/__init__.py`
- Create: `src/fund_compare/adapters/funds.py`
- Create: `tests/test_fund_adapter.py`

**Interfaces:**
- Produces: `eastmoney_urls(code: str) -> dict[str, str]`.
- Produces: `AkshareFundAdapter.fetch(code: str) -> FundSnapshot`.
- Dependency injection: constructor accepts an AKShare-like client and a clock.

- [ ] **Step 1: Write failing adapter tests**

Use a fake AKShare client returning representative Chinese-column `DataFrame` objects. Verify normalization of basic information, management/custody/sales fees, subscription/redemption fee text, ascending NAV dates, separate stock/bond holdings, report periods, and source records. Add one test where the bond endpoint raises and assert stock/basic data survive with an error entry.

- [ ] **Step 2: Run tests and confirm failure**

Run: `python -m pytest tests/test_fund_adapter.py -v`  
Expected: FAIL because the adapter does not exist.

- [ ] **Step 3: Implement canonical URLs**

Return human-facing links for:

```python
{
    "overview": f"https://fundf10.eastmoney.com/jbgk_{code}.html",
    "fees": f"https://fundf10.eastmoney.com/jjfl_{code}.html",
    "nav": f"https://fundf10.eastmoney.com/jjjz_{code}.html",
    "holdings": f"https://fundf10.eastmoney.com/ccmx_{code}.html",
    "akshare_docs": "https://akshare.akfamily.xyz/data/fund/fund_public.html",
}
```

- [ ] **Step 4: Implement the fund adapter**

Wrap AKShare calls behind small private methods for overview, fee indicators, NAV, stock holdings, and bond holdings. Convert percentages to decimal numbers, fund scale to `亿元`, parse dates with `errors="coerce"`, and keep fee tiers as display text rather than inventing a single applicable transaction rate. Catch exceptions per method, append a Chinese error such as `债券持仓：接口超时`, and return all successful fields.

- [ ] **Step 5: Run adapter tests**

Run: `python -m pytest tests/test_fund_adapter.py -v`  
Expected: all adapter tests pass without live network calls.

- [ ] **Step 6: Commit**

```bash
git add src/fund_compare/sources.py src/fund_compare/adapters tests/test_fund_adapter.py
git commit -m "feat: add layered public fund data adapter"
```

### Task 4: ChinaBond one-year yield adapter

**Files:**
- Create: `src/fund_compare/adapters/rates.py`
- Create: `tests/test_rate_adapter.py`

**Interfaces:**
- Produces: `ChinaBondRateAdapter.fetch() -> RiskFreeRate`.
- Raises: `RateUnavailableError` when a dated one-year government-bond yield cannot be obtained.

- [ ] **Step 1: Write failing parser and failure-path tests**

Store minimal representative ChinaBond response payloads directly in tests. Assert `1.2345` percent becomes `0.012345`, the published date is preserved, the source URL is `https://yield.chinabond.com.cn/cbweb-pbc-web/pbc/more?locale=cn_zh`, and malformed/empty responses raise `RateUnavailableError`.

- [ ] **Step 2: Run tests and confirm failure**

Run: `python -m pytest tests/test_rate_adapter.py -v`  
Expected: FAIL because the rate adapter does not exist.

- [ ] **Step 3: Implement retried rate retrieval**

Use a `requests.Session`, explicit connect/read timeouts `(5, 15)`, a browser-like user agent, and `tenacity` with three exponential-backoff attempts. Keep response parsing in a pure `_parse_one_year_yield(payload)` helper. Never return a fallback rate.

- [ ] **Step 4: Run rate tests**

Run: `python -m pytest tests/test_rate_adapter.py -v`  
Expected: all rate tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/fund_compare/adapters/rates.py tests/test_rate_adapter.py
git commit -m "feat: fetch ChinaBond risk free rate"
```

### Task 5: Comparison orchestration and partial failure behavior

**Files:**
- Create: `src/fund_compare/service.py`
- Create: `tests/test_service.py`

**Interfaces:**
- Consumes: objects implementing `fetch(code) -> FundSnapshot` and `fetch() -> RiskFreeRate`.
- Produces: `ComparisonService.compare(codes, trading_days=252) -> ComparisonResult`.
- Adds: `metrics: dict[int, PeriodMetrics | None]` to each `FundSnapshot`.

- [ ] **Step 1: Write failing service tests**

Test preserved input order, duplicate removal, concurrent fund fetches, one completely failed fund alongside one successful fund, metric calculation for periods `(1, 3, 5)`, and unavailable risk-free rate causing Sharpe values to remain missing while return/drawdown/volatility still calculate.

- [ ] **Step 2: Run tests and confirm failure**

Run: `python -m pytest tests/test_service.py -v`  
Expected: FAIL because `ComparisonService` does not exist.

- [ ] **Step 3: Implement orchestration**

Use `ThreadPoolExecutor(max_workers=min(8, max(1, len(codes))))`, map futures back to original positions, and create an error-only `FundSnapshot(code=code)` when a full fetch fails. Fetch the risk-free rate once per comparison. Calculate all three periods for every usable NAV series; when the rate is unavailable, calculate other metrics and set Sharpe to `None`.

- [ ] **Step 4: Run service tests**

Run: `python -m pytest tests/test_service.py -v`  
Expected: all service tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/fund_compare/models.py src/fund_compare/service.py tests/test_service.py
git commit -m "feat: orchestrate resilient multi-fund comparisons"
```

### Task 6: Excel exporter

**Files:**
- Create: `src/fund_compare/exporter.py`
- Create: `tests/test_exporter.py`

**Interfaces:**
- Produces: `build_workbook(result: ComparisonResult, trading_days: int) -> bytes`.

- [ ] **Step 1: Write failing workbook tests**

Build an in-memory `ComparisonResult`, load returned bytes with `openpyxl.load_workbook(BytesIO(data))`, and assert the exact four sheet names, one row per fund, separate stock/bond rows, clickable source hyperlinks, Chinese methodology text, percentage number formats, frozen headers, and risk disclaimer.

- [ ] **Step 2: Run tests and confirm failure**

Run: `python -m pytest tests/test_exporter.py -v`  
Expected: FAIL because `build_workbook` does not exist.

- [ ] **Step 3: Implement workbook generation**

Use `pandas.ExcelWriter(BytesIO(), engine="openpyxl")`. Flatten optional period metrics into stable Chinese columns. Write holdings as long-form tables. Write one provenance row per `SourceRecord`, followed by formulas/assumptions and the four fixed risk warnings. Apply filters, freeze panes, widths, date/percentage formats, and hyperlink styles.

- [ ] **Step 4: Run exporter tests**

Run: `python -m pytest tests/test_exporter.py -v`  
Expected: all exporter tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/fund_compare/exporter.py tests/test_exporter.py
git commit -m "feat: export fund comparisons to Excel"
```

### Task 7: Streamlit application

**Files:**
- Create: `app.py`
- Create: `tests/test_app_smoke.py`

**Interfaces:**
- Consumes: `parse_fund_codes`, `ComparisonService.compare`, and `build_workbook`.
- Produces: local Streamlit UI and `.xlsx` download.

- [ ] **Step 1: Write failing AppTest smoke tests**

Use `streamlit.testing.v1.AppTest` with adapter factories monkeypatched to deterministic fakes. Assert the title, code input, query button, invalid-code feedback, result table, one stock and one bond holdings section, source hyperlinks, risk warnings, and download button.

- [ ] **Step 2: Run smoke tests and confirm failure**

Run: `python -m pytest tests/test_app_smoke.py -v`  
Expected: FAIL because `app.py` does not exist.

- [ ] **Step 3: Implement cached data loading**

Create a cached function with `@st.cache_data(ttl=3600, show_spinner=False)` accepting a tuple of codes, trading days, and a refresh nonce. Return only serializable `ComparisonResult` data. The “强制刷新” button increments the nonce; it must not clear unrelated Streamlit caches.

- [ ] **Step 4: Implement the page**

Configure a wide page; add sidebar text area, trading-days number input defaulting to `252`, query and refresh controls. Render a wide comparison dataframe, per-fund expanders with separate holdings tables, an error panel, current ChinaBond rate/date, provenance links, formulas, and fixed warnings. Add an Excel download named `基金对比_YYYYMMDD.xlsx`. Do not calculate rankings or use recommendation language.

- [ ] **Step 5: Run UI tests**

Run: `python -m pytest tests/test_app_smoke.py -v`  
Expected: all smoke tests pass.

- [ ] **Step 6: Commit**

```bash
git add app.py tests/test_app_smoke.py
git commit -m "feat: add Streamlit fund comparison interface"
```

### Task 8: Live-contract check, documentation, and final verification

**Files:**
- Create: `README.md`
- Modify: adapter code only if live response fields differ from recorded contracts.

**Interfaces:**
- Produces: documented install/run workflow and verified end-to-end application.

- [ ] **Step 1: Install the project**

Run: `python -m pip install -e ".[test]"`  
Expected: installation succeeds with no dependency-resolution error.

- [ ] **Step 2: Run live adapter probes**

Probe at least one stock/mixed fund, one bond fund, one money-market fund, and one fund younger than three years. Print only field presence, row counts, report periods, source URLs, and errors—never recommendations. Record no live payloads containing credentials because no credentials are used.

- [ ] **Step 3: Fix contract mismatches test-first**

For each mismatch, add the smallest sanitized response fixture that reproduces it to the relevant adapter test, run that test to see it fail, update the parser, then rerun it to pass.

- [ ] **Step 4: Write README**

Document Python 3.11+, virtual-environment setup, `pip install -e ".[test]"`, `streamlit run app.py`, supported inputs, all source sites, cache behavior, metric formulas, Excel sheets, disclosure lag, and the non-advisory limitation.

- [ ] **Step 5: Run full verification**

Run: `python -m pytest -q`  
Expected: all tests pass.

Run: `python -m compileall -q app.py src`  
Expected: exit code 0 and no output.

Run: `streamlit run app.py --server.headless true --server.port 8501`  
Expected: server starts and prints a local URL; manually query the four probe funds, inspect source links, download Excel, then stop the server.

- [ ] **Step 6: Commit**

```bash
git add README.md app.py src tests pyproject.toml
git commit -m "docs: add local setup and data methodology"
```

