# Tier 5 Guide: Trend Chart, Launcher, and Concurrent Peer Fetching

This guide covers Tier 5's stretch goals as they ship, one section per
item. **Stretch Goal 1** (below): a **Trend** chart under the Single
Company table, picking any one line item and plotting it across every
period you fetched, using Streamlit's own `st.line_chart`. Alongside
it: `Launch Financial Terminal.bat`, a double-clickable shortcut so you
don't have to open VS Code and type a command every time you want to
run the app -- it still opens in Chrome exactly like it does now.
**Stretch Goal 2** (further down): Comparables Analysis now fetches
every ticker's data concurrently instead of one at a time, so a
10-ticker run is much closer to one ticker's own time than ten times
it.

Stretch Goal 1: two files changed (`app.py`, one new test file), one
new file added (`tests/test_trend_chart.py`), one new convenience file
added (`Launch Financial Terminal.bat`, not part of the app itself, so
it's not covered by the tests). Stretch Goal 2: two files changed
(`sec_edgar.py`, `app.py`), one test file changed
(`tests/test_error_handling.py`), one new test file added
(`tests/test_concurrent_comparables.py`).

---

# Stretch Goal 1: Trend Chart + Launcher

## Part 1 -- See it, run it, try it

### 1. The easier launch, first

Double-click `Launch Financial Terminal.bat` in your project folder.
A terminal window opens, runs the app the same way `streamlit run
app.py` always has, and Chrome opens to it automatically -- same as
today, just without opening VS Code first. Closing that terminal
window stops the app, same as `Ctrl+C` always did.

**To get a desktop icon for it:** right-click the `.bat` file -> *Send
to* -> *Desktop (create shortcut)*. Now it's a double-click from your
desktop, no different in spirit from clicking any other app's icon --
it just happens to open in a browser tab instead of its own window,
which is the part you said you liked.

**On bookmarking the URL directly:** you can bookmark
`http://localhost:8501` in Chrome, but a bookmark can only *open* a
page -- it can't *start* a program. Clicking it only works while the
app's terminal window is still running. Treat it as a quick way back
to an already-running app (say, if you close the tab by accident), not
as the launch step itself -- the `.bat` shortcut is still what starts
things.

### 2. Run the tests

```powershell
.venv\Scripts\python.exe -m pytest tests/ -v
```

**You'll know it worked when** you see `80 passed` (up from 74 -- 6
new tests in `tests/test_trend_chart.py`).

### 3. Run the app and try the Trend chart

```powershell
.venv\Scripts\python.exe -m streamlit run app.py
```

(Or just double-click the `.bat` file now -- same thing.)

Fetch META's Income Statement as usual, then look below the table and
the CSV export button for a new **Trend** section. Pick a metric from
the **Metric to chart** dropdown -- try "Total revenue" -- and you'll
get a line chart across every period you fetched, oldest on the left.
A few things worth trying on purpose:

- **Switch the $mm/$bn toggle** (Tier 4's Dollar units radio) while a
  dollar metric is charted -- the chart's y-axis rescales right along
  with the table, same as it should.
- **Pick EPS, diluted** -- notice it does NOT get divided by a
  million even in $ millions mode (same rule as the table).
- **Pick a metric most companies don't report** (a less-common
  Balance Sheet line, say) -- if every period came back empty for it,
  you'll get a plain caption ("No data to chart...") instead of a
  blank or broken chart.
- **Switch statements** without re-fetching -- the metric picker
  resets to that statement's own fields rather than trying to reuse a
  label the new statement doesn't have.

Note this is independent of the field checkboxes above it -- you can
chart a metric you've unchecked from the table (charting is "let me
look at anything," not "export this"), and unchecking every field (the
table's own "nothing checked" warning) doesn't touch the chart at all.

---

## Part 2 -- What the new syntax means

### Why `_trend_series()` is a plain function, not inline widget code

```python
def _trend_series(df: pd.DataFrame, label: str, is_dollar_amount: bool, dollar_divisor: float) -> pd.Series:
    series = df.loc[label].sort_index()
    if is_dollar_amount:
        series = series / dollar_divisor
    return series.dropna()
```

Everything else UI-related in `app.py` (`format_value`, the checkbox
logic) lives inside the big `if st.session_state.df is not None:`
block, as a closure over `df`/`formats`/`units` -- fine for things
only Streamlit ever calls. `_trend_series()` is pulled out to plain
module level, taking its inputs as plain arguments instead of reading
them from the enclosing scope, specifically so `tests/test_trend_chart.py`
can call it directly with a hand-built DataFrame and assert on a plain
`pandas.Series` -- no `AppTest`, no Streamlit runtime, no simulated
button clicks. Four of this tier's six new tests work this way; only
the last two actually drive the widget through `AppTest`, to confirm
the picker and the chart show up at all. This is the same reason
`sec_edgar.py`'s logic has always lived separately from `app.py`'s
display code -- the more logic you can test as a plain function, the
less you need a whole fake browser session just to catch a bug.

### `df.loc[label].sort_index()` -- undoing a sort on purpose

`build_statement()` always returns columns newest-period-first (so
the table reads left-to-right as "most recent first," which is what
you want scanning a table). A trend line wants the opposite --
chronological, oldest on the left -- so `_trend_series()` re-sorts
that one row's dates ascending before handing it to `st.line_chart`.
Nothing about `build_statement()`'s own sort changes; this is purely
how the chart consumes it afterward.

### `.dropna()` -- a missing quarter should be a gap, not a zero

If a company didn't report some tag for one period, that period shows
up as `NaN` in `df`. Charting `NaN` directly would either crash or (depending
on the charting library) draw a misleading dip to zero. `.dropna()`
removes those periods from the series entirely, so the line just skips
straight from the last good point to the next one -- an honest "we
don't have data here" instead of a fake data point.

### Reusing `_is_dollar_amount()` instead of inventing a second rule

```python
trend_data = _trend_series(df, trend_metric, _is_dollar_amount(trend_metric), dollar_divisor)
```

`_is_dollar_amount()` already existed (Tier 4's $mm/$bn toggle) to
decide which rows are genuine USD amounts vs. EPS/share counts. The
chart calls the exact same function rather than writing a similar-but-
separate check -- if that rule ever needs to change (a new unit kind,
say), there's one place to fix it, and the table and the chart can
never quietly disagree about which rows get scaled.

### `st.get("vega_lite_chart")` in the tests

`st.line_chart` doesn't have its own dedicated type in Streamlit's
`AppTest` the way `st.button` or `st.dataframe` do -- it shows up as a
generic element you look up by its internal Streamlit name,
`"vega_lite_chart"` (Vega-Lite is the charting library Streamlit builds
`line_chart` on top of). `at.get("vega_lite_chart")` finds it anywhere
in the page, including inside a tab, the same way `at.sidebar.checkbox`
finds checkboxes inside the sidebar container. The tests only check
*that* a chart rendered (`len(...) == 1`, or `== 0` for the empty-data
case) -- not reaching into its internal Vega-Lite spec to check exact
plotted numbers. That's what `_trend_series()`'s own direct unit tests
are for; asking `AppTest` to verify exact chart data would mean picking
apart Streamlit's internal chart-serialization format, which is far
more likely to break on a future Streamlit upgrade than the feature
itself is.

---

## Part 3 -- What's still open

- **One metric at a time** -- this is deliberately the "simple" trend
  chart from the Tier 5 stretch list. Multiple lines on one chart
  (comparing, say, revenue vs. operating income together) is a
  reasonable follow-up, not part of this pass.
- **No chart on Comparables Analysis** -- that tab shows one TTM
  snapshot per company, not a time series, so "trend over time" doesn't
  apply there the same way. Unchanged.
- **The other Tier 5 stretch items are still unbuilt as of this
  section**: concurrent/multithreaded peer fetching (see Stretch Goal
  2 below -- it's since shipped), the multipage Streamlit restructure,
  and swapping the JSON file cache for SQLite.
- **The `.bat` launcher isn't part of the test suite** -- it's a
  convenience file, not app logic, so there's nothing in
  `tests/test_trend_chart.py` (or anywhere else) that exercises it.
  If it ever stops working (e.g. your venv folder gets renamed), you'd
  find out by double-clicking it, not by a failing test.

---

## Part 4 -- Ship it: branch, commit, push, pull request, merge

```powershell
git checkout -b feature/trend-chart
git add app.py tests/test_trend_chart.py "Launch Financial Terminal.bat" TIER5_GUIDE.md
git commit -m "Add Tier 5 trend chart for one metric over time, plus a one-click launcher"
git push -u origin feature/trend-chart
```

Click the URL the output gives you, **Compare & pull request**, skim
the diff, **Create pull request**, then **Merge pull request** ->
**Confirm merge**. Back in VS Code:

```powershell
git checkout main
git pull
git branch -d feature/trend-chart
```

**You'll know it worked when** `git status` says you're on `main`
with nothing to commit, `pytest tests/ -v` shows `80 passed`, and the
Trend chart still renders correctly when you re-fetch any company.

The project charter is up to date on claude.ai -- nothing to pull for
that one, it's not a file in your repo.

---

# Stretch Goal 2: Concurrent/Multithreaded Peer Fetching

Comparables Analysis used to fetch each ticker's data one at a time:
look up ticker 1's CIK, pull its three statements, hit Finviz for its
market data, *then* start on ticker 2, and so on. With up to 10
tickers allowed, and each one meaning several SEC EDGAR calls plus a
Finviz lookup, a full 10-ticker run added up. Now `build_comparables_table()`
hands each ticker's work to its own worker thread and runs several of
them at once, so the wall-clock time for 10 tickers is much closer to
the time for 1 ticker than to 10x it. The table you get back, the
error handling, the formatting -- none of that changed. Only the speed
did.

## Part 1 -- See it, run it, try it

### 1. Run the tests

```powershell
.venv\Scripts\python.exe -m pytest tests/ -v
```

**You'll know it worked when** you see `85 passed` (up from 80 -- 5
new tests in `tests/test_concurrent_comparables.py`).

### 2. Run the app and try Comparables Analysis

```powershell
.venv\Scripts\python.exe -m streamlit run app.py
```

Go to the **Comparables Analysis** tab, type in a full batch of 8-10
real tickers (e.g. `KO, PEP, KDP, MNST, FIZZ, MDLZ, HSY, GIS, K, CPB`),
and click **Run Comparables Analysis**. There's nothing new to look at
in the result -- same table, same star-marking, same Average/Median
rows -- the thing to notice is that a batch this size no longer feels
like it's crawling through the list one name at a time. If you want to
actually feel the difference, try timing a 10-ticker run with a
completely cold cache (delete everything in your cache folder first)
before and after -- though honestly, SEC's own network latency varies
enough run to run that a stopwatch comparison is more "this feels
faster" than a precise number, which is exactly why
`tests/test_concurrent_comparables.py`'s own timing test uses a
generous threshold instead of a tight one (see Part 2).

### 3. Try a mixed good/bad batch

Type a list with one bad ticker in it (e.g. `KO, NOTREAL, PEP`) and
run it. You should still see Coca-Cola and Pepsi's rows plus a warning
about `NOTREAL` -- the error-isolation behavior from Tier 3 is exactly
the same as before, just running underneath a thread pool now instead
of a plain loop.

---

## Part 2 -- What the new syntax means

### Splitting out `_fetch_comparable_row()`

The old sequential version had one big `for ticker in tickers:` loop
in `build_comparables_table()` with all of one ticker's work inlined
inside it. To run that work on a thread pool, it first had to become a
*function* -- something `concurrent.futures.ThreadPoolExecutor` can be
handed once per ticker. `_fetch_comparable_row(ticker)` is exactly the
old loop body, unchanged in what it does, just lifted out so it can be
called independently on its own thread:

```python
def _fetch_comparable_row(ticker: str) -> tuple[str, dict[str, float | None]]:
    cik = get_cik_for_ticker(ticker)
    ...
    return name, row
```

### `ThreadPoolExecutor` and `as_completed`

```python
with concurrent.futures.ThreadPoolExecutor(max_workers=min(MAX_COMPARABLES_WORKERS, len(tickers))) as executor:
    future_to_ticker = {executor.submit(_fetch_comparable_row, t): t for t in tickers}
    for future in concurrent.futures.as_completed(future_to_ticker):
        ticker = future_to_ticker[future]
        try:
            successes[ticker] = future.result()
        except (SecEdgarError, MarketDataError) as e:
            errors[ticker] = str(e)
        except Exception as e:
            errors[ticker] = f"Unexpected error: {e}"
```

`executor.submit(...)` hands one `_fetch_comparable_row` call to the
thread pool and immediately returns a `Future` -- a placeholder for
"the answer, whenever it's ready" -- without waiting for it. Doing
that once per ticker gets every ticker's work started right away
(up to `MAX_COMPARABLES_WORKERS` running at once; the rest queue up
and start as a slot frees). `as_completed()` then yields each
`Future` as soon as IT finishes, in whatever order that happens to
be -- NOT the order the tickers were submitted in. Calling
`future.result()` either returns `_fetch_comparable_row`'s return
value, or re-raises whatever exception it raised on that thread --
which is why the exact same `try/except (SecEdgarError,
MarketDataError)` / broad `except Exception` pattern from the old
loop still works here: one ticker's exception only ever affects that
one `future.result()` call, never the others.

**Threads, not separate processes:** this work is "I/O-bound" --
almost all the real time is spent waiting on a network response from
SEC or Finviz, not doing CPU work in Python. Python's threads release
the GIL (the thing that normally lets only one thread run Python code
at a time) while waiting on I/O, so several threads can genuinely have
requests in flight to SEC/Finviz at once. A CPU-heavy job would need
separate *processes* (`multiprocessing`) to get real parallelism; this
one doesn't.

### Why completion order isn't display order

```python
for ticker in tickers:
    if ticker in successes:
        name, row = successes[ticker]
        rows[name] = row
```

Because `as_completed()` hands back whichever ticker's thread happens
to finish first, `successes` fills up in a basically random order from
one run to the next. Rather than let the final table's row order
depend on that, every result is stashed in the `successes` dict first,
then `rows` (the dict the DataFrame actually gets built from) is
filled by walking the *original* `tickers` list in order. The table
you see always lists companies in the order you typed them, exactly
like the old sequential loop always did -- `tests/test_concurrent_comparables.py`'s
`test_concurrent_fetch_preserves_input_order_regardless_of_completion_order`
proves this by making the FIRST ticker deliberately the slowest one,
and checking it still lands first in the result.

### `_throttle_http_request()` -- a rate limiter shared across threads

SEC's own fair-access guidance (already noted elsewhere in this file's
comments) asks for no more than roughly 10 requests/second, total. Run
several tickers at once with no coordination between their threads,
and a 10-ticker batch with a cold cache could easily burst well past
that for a moment. `_throttle_http_request()` is a small gate every
actual outbound SEC request passes through first (never a cache hit --
see `_get_json`), enforcing one shared minimum gap between requests
*no matter which thread is making them*:

```python
_HTTP_RATE_LOCK = threading.Lock()
_last_http_request_at = 0.0
_MIN_SECONDS_BETWEEN_HTTP_REQUESTS = 0.15  # ~6-7 req/sec

def _throttle_http_request() -> None:
    global _last_http_request_at
    with _HTTP_RATE_LOCK:
        wait = _MIN_SECONDS_BETWEEN_HTTP_REQUESTS - (time.monotonic() - _last_http_request_at)
        if wait > 0:
            time.sleep(wait)
        _last_http_request_at = time.monotonic()
```

The key word is *shared*. A `threading.Lock()` only lets one thread
run the code between `with _HTTP_RATE_LOCK:` and the end of that block
at a time -- so even if five threads all reach this function in the
same instant, they queue up one at a time to check and update the same
single `_last_http_request_at` timestamp. If each thread instead had
its *own* rate limiter (capping only its own requests to, say, 6/sec),
the combined total across 4 worker threads could climb to ~24/sec --
well past SEC's guidance -- the moment a second worker joined in. One
shared lock avoids that: no matter how many workers are running, the
*total* request rate across all of them stays capped.

`tests/test_concurrent_comparables.py::test_throttle_http_request_enforces_a_minimum_gap_across_threads`
checks this directly, by firing several threads at the limiter at once
and confirming the total time taken reflects them queuing up, not all
sailing through together.

### Why `tests/test_error_handling.py` needed one small change

That file's retry/backoff tests monkeypatch `time.sleep` and assert on
the *exact* list of delays it was called with (e.g. `[7.0]` for one
honored `Retry-After` header). `_throttle_http_request()` also calls
`time.sleep()` -- a separate, legitimate call for a separate reason --
which was adding extra entries to those same lists and breaking the
exact-match assertions. Since those tests are specifically about
retry/backoff behavior, not rate-limit pacing, their shared
`_install_common_fakes()` fixture now also monkeypatches
`_throttle_http_request` itself to a no-op, so the two concerns stay
cleanly separated in the tests the same way they are in the real code.

---

## Part 3 -- What's still open

- **No real per-ticker progress bar** -- `app.py`'s progress bar still
  only shows two steps (start, done), same as before. This is now
  *because of* the concurrency rather than despite it: Streamlit's
  widgets aren't safe to update from a worker thread, so a genuine
  per-ticker bar would need the worker threads reporting back through
  a thread-safe queue the main thread polls, instead of a simple
  callback. Worth doing later if ten-ticker runs still feel slow
  enough to want finer feedback; not done here.
- **`MAX_COMPARABLES_WORKERS` (4) is a fixed constant**, not something
  exposed in the UI. Raising it would fetch faster per batch but put
  more simultaneous load against `_throttle_http_request()`'s shared
  gate (which still caps the total rate regardless), and against
  Finviz, which has no documented rate-limit guidance at all to size
  against.
- **The rate limiter is a simple fixed-gap gate**, not a true token
  bucket with burst allowance -- plenty for this app's scale (at most
  10 tickers, a handful of requests each), but worth knowing if this
  code ever gets reused somewhere with heavier traffic.
- **The other two Tier 5 stretch items are still unbuilt**: the
  multipage Streamlit restructure, and swapping the JSON file cache
  for SQLite.

---

## Part 4 -- Ship it: branch, commit, push, pull request, merge

```powershell
git checkout -b feature/concurrent-comps-fetch
git add sec_edgar.py app.py tests/test_concurrent_comparables.py tests/test_error_handling.py TIER5_GUIDE.md
git commit -m "Fetch Comparables Analysis peers concurrently, with a shared SEC rate limiter"
git push -u origin feature/concurrent-comps-fetch
```

Click the URL the output gives you, **Compare & pull request**, skim
the diff, **Create pull request**, then **Merge pull request** ->
**Confirm merge**. Back in VS Code:

```powershell
git checkout main
git pull
git branch -d feature/concurrent-comps-fetch
```

**You'll know it worked when** `git status` says you're on `main`
with nothing to commit, `pytest tests/ -v` shows `85 passed`, and a
10-ticker Comparables Analysis run still produces the exact same table
you'd have gotten before -- just faster.

The project charter is up to date on claude.ai -- nothing to pull for
that one, it's not a file in your repo.
