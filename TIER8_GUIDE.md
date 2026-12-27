# Tier 8 Guide: Growth % Chart Toggle

The Trend chart (Tier 5) now has a **Chart view** toggle right above it:
**Value** (the original $ or ratio line, unchanged) or **Growth %** (a
QoQ or YoY percent-change line) -- the feature you asked for after
sending the "Azure is growing faster each quarter" screenshot, where
growth rate was plotted right alongside the dollar bars. The owner's call
on scope was explicit: a toggle on the *existing* chart, not a second
chart, and not standard-on -- "not standard in every chart."

One file changed (`app.py`), one new test file
(`tests/test_growth_chart.py`, 10 tests).

---

## Part 1 -- See it, run it, try it

### 1. Run the tests

```powershell
.venv\Scripts\python.exe -m pytest tests/ -v
```

**You'll know it worked when** you see `104 passed` (up from 94 -- 10
new tests, all in the new `tests/test_growth_chart.py`; no existing
test file needed a change this time).

### 2. Run the app and try the toggle

```powershell
.venv\Scripts\python.exe -m streamlit run app.py
```

Fetch META (or any ticker), **Statement** = Income Statement, and pick
**Total revenue** for "Metric to chart." Right above the chart:

- **Chart view: Value / Growth %.** Defaults to **Value** -- the same
  chart Tier 5 always drew. Click **Growth %** and the same line turns
  into a percent-change line.
- **Growth basis: QoQ / YoY** (only shows up in Quarterly mode, and
  only once you've picked Growth %). Defaults to **QoQ**. Switch to
  **YoY** and the line recomputes against the same quarter a year ago
  instead of the prior quarter.
- **Switch Period type to Annual (10-K).** The Growth basis radio
  disappears entirely -- in annual mode there's no QoQ/YoY distinction
  to offer, since each column is already a full fiscal year, so Growth
  % there is just period-over-period (effectively YoY already).
- **Drag "How many recent quarters?" down to 2 or 3, then pick YoY.**
  You'll see a caption explaining there aren't enough quarters fetched
  for even one YoY comparison, with a pointer back at that same slider
  -- not a bare "no data."
- **Pick a margin row (Operating margin %) and switch to Growth %.**
  The caption under the chart spells out that this is percent change
  in the margin's *own value*, not a percentage-point move -- a margin
  going from 20% to 25% shows as +25% growth here, not +5.

### 3. Every other chart/table is unaffected

TTM (Tier 7), the field presets, CSV export, Comparables Analysis --
none of it touches or is touched by this. The only new UI is the two
radios sitting between the metric picker and the chart itself.

---

## Part 2 -- What the new syntax means

### `_growth_series()` -- `_trend_series()`'s sibling, not its replacement

```python
def _growth_series(df: pd.DataFrame, label: str, periods_back: int) -> pd.Series:
    series = df.loc[label].drop(labels=["TTM"], errors="ignore").sort_index()
    return series.pct_change(periods=periods_back).dropna()
```

Same opening move as `_trend_series()`: drop the "TTM" column (it's a
summary, not a real period -- see the Tier 7 guide) and sort
chronologically. Then `pandas.Series.pct_change(periods=N)` does the
actual work -- for each point, `(value - value N positions back) /
value N positions back`. `periods_back=1` is QoQ (one quarter back);
`periods_back=4` is YoY in quarterly mode (four quarters back, the
same quarter last year). `.dropna()` drops any point that has no
Nth-back value to compare against (the first `N` points in the
series, or any point whose comparison landed on a missing quarter) --
same "don't fake a 0% or infinite growth number" instinct the TTM and
Trend code already follows for missing data.

One deliberate thing it does *not* do: apply `dollar_divisor`. A
percent change is scale-invariant -- $400M to $440M and $400B to $440B
are both +10% -- so unlike `_trend_series()` there's no scaling
argument to pass in at all.

### The honest limitation, written right into the docstring

```python
"""
...
One honest limitation, the same trade-off _ttm_sum() already accepts
in sec_edgar.py: this compares POSITIONS in the available series, not
calendar-aligned periods. If SEC is missing a quarter in the middle of
the data (a tag-coverage gap), "4 positions back" quietly stops
meaning "four quarters ago" and starts meaning "four REPORTED periods
ago" -- a different, unflagged calendar span.
"""
```

This is the same family of trade-off as `_ttm_sum()`'s partial-sum
behavior (Tier 3/7) and `_company_period_is_annual_only`'s
positional reasoning (Comparables Analysis): rather than building real
calendar-date math to detect and label a gap, the code is honest in
its own docs about what "N periods back" actually measures when SEC's
own data has a hole in it. This hasn't come up in practice with the
tickers you've tried, but it's worth knowing before trusting a YoY
number for a company with sparse SEC history.

### The UI block: one radio feeding another, cleanly separated

```python
chart_view = st.radio("Chart view", ["Value", "Growth %"], horizontal=True, key=f"trend_view__{shown_statement}")
growth_basis = None
if chart_view == "Growth %":
    if shown_period_type == "annual":
        growth_basis = "YoY"
        periods_back = 1
    else:
        growth_basis = st.radio("Growth basis", ["QoQ", "YoY"], horizontal=True, key=f"trend_growth_basis__{shown_statement}")
        periods_back = 1 if growth_basis == "QoQ" else 4
    trend_data = _growth_series(df, trend_metric, periods_back)
else:
    trend_data = _trend_series(df, trend_metric, _is_dollar_amount(trend_metric), dollar_divisor)
```

Notice annual mode still sets `growth_basis = "YoY"` and
`periods_back = 1` -- it just never shows the radio to ask, because in
annual mode "one period back" already *is* one year back. This keeps
the caption logic below from needing a third special case for "annual
growth" -- it's YoY under the hood either way, just silently.

The `key=f"...__{shown_statement}"` suffix on both radios is the same
per-statement-state pattern the rest of the sidebar already uses
(Tier 2's preset checkboxes, Tier 4's period-type radio) -- so flipping
to Balance Sheet and back doesn't reset your Growth %/QoQ choice on
Income Statement.

### Two different empty states, told apart

```python
if trend_data.empty:
    if chart_view == "Growth %":
        non_ttm_periods = len([c for c in df.columns if c != "TTM"])
        if growth_basis == "YoY" and non_ttm_periods <= periods_back:
            st.caption(f"No YoY growth to chart for {trend_metric} -- that needs at least "
                       f"{periods_back + 1} quarters fetched to find even one same-quarter-last-year "
                       f"comparison. Try raising \"How many recent quarters?\" in the sidebar.")
        else:
            st.caption(f"No {growth_basis} growth to chart for {trend_metric} -- every "
                       f"period-over-period comparison came back empty.")
    else:
        st.caption(f"No data to chart for {trend_metric} -- every period came back empty.")
```

"Not enough quarters fetched" (fixable with the slider) and
"every comparison happened to come back empty" (a genuine data gap,
not a slider problem) are different situations with different fixes,
so they get different messages -- the first names the exact control to
go adjust.

---

## Part 3 -- What's still open

- **No dual-axis combo chart** -- the screenshot that inspired this
  showed bars (dollar amount) and a line (YoY%) on the *same* chart,
  on two axes. What shipped is a toggle that swaps between two single
  lines, per your own confirmed scope ("Toggle on the existing chart
  (Recommended)"). A real side-by-side dual-axis view would be a
  separate, larger piece of work (`st.line_chart` can't do a second
  axis at all -- it'd need a different charting library, likely
  Plotly or Altair directly).
- **Positional, not calendar-aware, period matching** -- documented
  above and in the code; a mid-history gap in SEC's own reporting
  would silently change what "4 periods back" means.
- **QoQ/YoY only -- no custom lookback** -- no way to ask for, say,
  growth vs. 2 quarters ago or 3 years ago.
- **Tier 6 (Valuation Engine) is still unbuilt** -- unrelated to this
  tier, still just a charter plan.

---

## Part 4 -- Ship it: branch, commit, push, pull request, merge

```powershell
git checkout -b feature/growth-pct-toggle
git add app.py tests/test_growth_chart.py TIER8_GUIDE.md
git commit -m "Add a Growth %% (QoQ/YoY) toggle to the Trend chart"
git push -u origin feature/growth-pct-toggle
```

Click the URL the output gives you, **Compare & pull request**, skim
the diff, **Create pull request**, then **Merge pull request** ->
**Confirm merge**. Back in VS Code:

```powershell
git checkout main
git pull
git branch -d feature/growth-pct-toggle
```

**You'll know it worked when** `git status` says you're on `main` with
nothing to commit, `pytest tests/ -v` shows `104 passed`, and the
Trend chart on any Income Statement or Cash Flow Statement fetch shows
a working Chart view toggle.

The project charter is up to date on claude.ai -- nothing to pull for
that one, it's not a file in your repo.
