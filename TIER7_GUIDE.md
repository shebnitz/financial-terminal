# Tier 7 Guide: TTM (Trailing Twelve Months) Column

Every Income Statement and Cash Flow Statement table on the Single
Company tab now opens with a **TTM** column, ahead of the actual dated
periods -- the sum of the four most recent quarters SEC has reported,
computed the same honest way Comparables Analysis's own TTM math
(`_ttm_sum()`, Tier 3) already works. Balance Sheet doesn't get one
(it's a snapshot, not a flow -- there's no such thing as "TTM Total
assets"), and neither does Annual mode (each column there is already a
full fiscal year).

Two files changed (`sec_edgar.py`, `app.py`), four test files touched
(one new: `tests/test_ttm_column.py`; three with a new or updated test:
`tests/test_trend_chart.py`, `tests/test_app.py`,
`tests/test_period_type.py`).

---

## Part 1 -- See it, run it, try it

### 1. Run the tests

```powershell
.venv\Scripts\python.exe -m pytest tests/ -v
```

**You'll know it worked when** you see `94 passed` (up from 85 -- 7 new
tests in `tests/test_ttm_column.py`, plus one each added to
`tests/test_trend_chart.py` and `tests/test_app.py`, plus one existing
`tests/test_period_type.py` assertion updated to expect the new column).

### 2. Run the app and look at Income Statement or Cash Flow Statement

```powershell
.venv\Scripts\python.exe -m streamlit run app.py
```

Fetch META (or any ticker) with **Period type** left on **Quarterly
(10-Q)** and **Statement** set to **Income Statement**. The table's
leftmost column is now **TTM**, ahead of the most recent actual quarter
-- scaled by the same $mm/$bn toggle as everything else, and included
in the CSV export. A few things worth trying on purpose:

- **Switch to Balance Sheet.** No TTM column -- by design, see Part 2.
- **Switch Period type to Annual (10-K).** No TTM column there either,
  even on Income Statement -- also by design.
- **Pick a margin row (Operating margin %, say) for the Trend chart.**
  The TTM column does NOT show up as a point on the chart -- it isn't a
  real point in time, and charting it would draw a misleading extra
  point that looks like it comes after the latest quarter.
- **Drag "How many recent quarters?" down to 1.** TTM still reflects a
  real four-quarter sum (so long as SEC has that much history) -- it's
  not limited to whatever's on screen.

### 3. Comparables Analysis is unchanged

Its own internal TTM math (`_ttm_sum()`) already existed since Tier 3
and isn't touched by this -- this tier is specifically about surfacing
a TTM column on the Single Company tab's own statement tables, which
never had one before.

---

## Part 2 -- What the new syntax means

### Two passes, not one: sum first, then recompute

The naive approach -- sum each of the four quarterly VALUES already
shown in the table, row by row -- works fine for a plain dollar line
item (Total revenue, Operating income, ...), but it's wrong for a
derived *ratio* like Operating margin %. Averaging four quarterly
margins is a different number from the real TTM margin (TTM Operating
income / TTM Total revenue), because each quarter's margin is already
a ratio of that quarter's own two numbers -- averaging ratios isn't
the same as taking the ratio of the sums. So `build_statement()` does
this in two passes, mirroring exactly how it already computes a normal
period column:

```python
if statement in ("Income Statement", "Cash Flow Statement") and period_type == "quarterly":
    ttm_ends = sorted(all_period_ends, reverse=True)[:4]
    if ttm_ends:
        for item in line_items:
            values = [v for v in (row_data[item.label].get(end) for end in ttm_ends) if v is not None]
            row_data[item.label]["TTM"] = sum(values) if values else None
        for metric in derived_metrics:
            period_values = {label: values.get("TTM") for label, values in row_data.items() if label != metric.label}
            row_data[metric.label]["TTM"] = metric.formula(period_values)
        df.insert(0, "TTM", [row_data[label].get("TTM") for label in all_labels])
```

Pass 1 sums every RAW line item's four most recent quarters into
`row_data[label]["TTM"]`. Pass 2 then runs every `DerivedMetric`'s own
`formula` -- the exact same lambda that computes, say, "Operating
margin %" for a single quarter -- but hands it the TTM-summed inputs
instead of one period's raw values. The formula itself (`_safe_div(r.get("Operating income"), r.get("Total revenue"))`)
doesn't know or care whether the numbers it's dividing came from one
quarter or a four-quarter sum -- it just divides what it's given. That
reuse is exactly why this stayed simple: no new margin-specific TTM
logic was needed, just a second, differently-sourced run of the
logic that already existed.

### Why `all_period_ends`, not `period_ends`

`period_ends` (used for the normal table columns) is capped at
`n_periods` -- whatever the "How many recent quarters?" slider on
screen asked for. `all_period_ends` is the FULL set of every period
SEC has ever reported for any line item on this statement, collected
earlier in the function before that cap is applied. TTM always draws
its four quarters from `all_period_ends`, not `period_ends` -- so
someone who dragged the slider down to showing just 1 quarter still
gets a real trailing-four-quarter TTM, not a one-quarter "sum" that
happens to equal that single quarter's own value.

### The honest-partial-sum rule, inherited from `_ttm_sum()`

```python
values = [v for v in (row_data[item.label].get(end) for end in ttm_ends) if v is not None]
row_data[item.label]["TTM"] = sum(values) if values else None
```

A company with fewer than four quarters of history (a recent IPO, or a
tag-coverage gap) gets a TTM that's the sum of whatever it actually
has -- two quarters, say -- rather than either padding the missing
quarters with a guess (which would understate the real trailing-twelve
figure while looking like a full one) or refusing to show TTM at all.
This is the exact same trade-off Comparables Analysis's `_ttm_sum()`
already made and documented back in Tier 3 -- Tier 7 just applies it
in a second place.

### `df.insert(0, "TTM", ...)` -- added after, not built into the main pass

The TTM column is appended via `df.insert(0, ...)` AFTER the normal
`df` (with its `period_ends` columns, already sorted most-recent-first)
is fully built -- not woven into the main per-period loop. This keeps
the change small and low-risk: every existing column's construction is
completely untouched, and TTM is purely an additive step at the end
that either runs (duration statement, quarterly mode) or doesn't.

### Why the Trend chart needed a one-line fix

```python
series = df.loc[label].drop(labels=["TTM"], errors="ignore").sort_index()  # oldest period first, no TTM
```

`_trend_series()` (Tier 5) sorts a row's columns to go oldest-to-newest
for a left-to-right line. "TTM" is a string, not a date -- sorted
alongside real date strings like "2026-06-30", it lands at the very
END (since the character "T" sorts after any digit), which would draw
it as if it were the NEWEST point on the chart, after the actual latest
quarter. `.drop(labels=["TTM"], errors="ignore")` removes it before the
sort -- `errors="ignore"` so this works unchanged for Balance Sheet
rows, which never had a "TTM" column to drop in the first place.

### `LineItem.additive` -- not every "duration" field adds up (2026-11-01)

The owner's follow-up question, right after the fix above: does the same
FY-minus-9-month subtraction make sense for something like Shares
Outstanding? No -- and checking it against MSFT's real
`WeightedAverageNumberOfSharesOutstandingBasic` facts showed why not.
A dollar flow (revenue, expenses) genuinely accumulates over the
fiscal year, so subtracting one cumulative total from the next
recovers a real quarter. A WEIGHTED AVERAGE doesn't accumulate --
MSFT's FY and 9-month weighted average basic shares are both ~7.43
billion (an average stays roughly the same size no matter the
window), so `FY - 9mo` doesn't recover Q4's share count, it recovers
noise: -1,000,000 "shares" on the real numbers. `LineItem` now has an
`additive: bool = True` field (see its own docstring in `sec_edgar.py`
for the full reasoning, including why EPS stays `additive=True` on
purpose -- summing/subtracting EPS across quarters is a standard,
widely-used approximation in real financial data, not the same hazard
as a raw share count). Both "Weighted avg. shares, basic" and
"Weighted avg. shares, diluted" are now `additive=False`, which does
two things: `_quarterly_points()` skips the whole cumulative-chain
derivation for them (an undisclosed quarter is left blank, same as
any other no-baseline gap, rather than subtracted into nonsense), and
`build_statement()`'s TTM pass skips summing them into a "TTM share
count" at all (not a real concept the way TTM revenue is -- that cell
is just blank). Every other line item on every statement defaults to
`additive=True` and is completely unaffected.

---

## Part 3 -- What's still open

- **No per-tranche or per-period TTM breakdown control** -- TTM is
  always exactly the trailing four quarters; there's no way to pick a
  different window (trailing 8 quarters averaged to an annualized
  figure, say).
- **FIXED, 2026-11-01 -- a real bug, not just an overstated caveat.**
  The owner spotted it by hand, from real numbers on screen: MSFT's
  derived 6/30 "Q4" revenue was coming out around $249B, when FY total
  minus the real nine-month cumulative is only about $90B -- a ~2.8x
  overstatement, not the three-months-too-much this entry originally
  (and wrongly) guessed at. Root cause: `_quarterly_points()` derives
  an undisclosed Q4 as `full-year total - 9-month year-to-date total`,
  walking each fiscal-year-start-anchored chain of cumulative entries
  in order. The old code picked that subtraction's running baseline
  from whatever value happened to already sit in the shared `by_end`
  dict at each date -- which works fine for a company that ONLY ever
  tags cumulative totals (Meta's debt-issuance line, Tier 3/7's
  original test case), but breaks for a company that ALSO tags a
  genuine DISCRETE quarter, under a different start date, for the same
  end date as its cumulative entry. MSFT does exactly that for Q2 and
  Q3 -- a 6-month/9-month year-to-date fact AND a separate ~90-day
  standalone-quarter fact, both ending on the same dates. The old code
  grabbed that single quarter's value as if it were the nine-month
  cumulative total, so Q4 came out as roughly FY-minus-one-quarter
  instead of FY-minus-nine-months. Fixed by having each cumulative
  chain track its own running total independently of `by_end`, so a
  different chain writing a same-end, different-meaning value there
  can't poison it. Two new regression tests pin this down with MSFT's
  actual live FY2026 revenue facts:
  `test_quarterly_points_q4_derivation_survives_a_colliding_discrete_quarter_at_q2_or_q3`
  in `tests/test_sec_edgar.py`, and
  `test_ttm_column_correct_against_msfts_real_fy2026_revenue_facts` in
  `tests/test_ttm_column.py`. The other edge case -- a brand-new filer
  with a 10-K but literally no 10-Q ever filed for that fiscal year, so
  there's no 9-month figure to subtract from at all -- was already
  correct and still is: that period is left out of the data entirely
  (an honest partial TTM from whatever real quarters DO exist), never
  guessed at.
- **FIXED, 2026-11-01 -- a second, different bug the owner's follow-up
  question caught.** Weighted avg. shares, basic/diluted were going
  through the exact same FY-minus-9-month derivation as revenue, which
  is simply the wrong operation for an average (see Part 2's new
  `LineItem.additive` section above for the full mechanism and the
  real MSFT numbers: a 7.43-billion-share FY and 9-month cumulative
  deriving to a bogus -1,000,000 "Q4 shares" before this fix). Fixed
  with a new `additive` flag on `LineItem`, defaulting `True`
  (unchanged behavior for every dollar-flow line item) and set `False`
  only on the two weighted-average-shares rows. Two new tests pin this
  down: `test_quarterly_points_additive_false_skips_cumulative_derivation_for_averages`
  and `test_build_statement_weighted_avg_shares_has_no_derived_q4_and_no_ttm`,
  both in `tests/test_sec_edgar.py`.
- **Export filename doesn't change** -- the CSV export's filename
  still doesn't call out that it now includes a TTM column; the column
  itself is there, just not flagged in the filename.
- **Tier 6 (Valuation Engine) is still unbuilt** -- that work (Cost of
  Debt, Cost of Equity, WACC, the FRED connector, lease capitalization)
  is still just a charter plan as of this tier.

---

## Part 4 -- Ship it: branch, commit, push, pull request, merge

```powershell
git checkout -b feature/ttm-column
git add sec_edgar.py app.py tests/test_ttm_column.py tests/test_trend_chart.py tests/test_app.py tests/test_period_type.py TIER7_GUIDE.md
git commit -m "Add a TTM column to Income Statement and Cash Flow Statement tables"
git push -u origin feature/ttm-column
```

Click the URL the output gives you, **Compare & pull request**, skim
the diff, **Create pull request**, then **Merge pull request** ->
**Confirm merge**. Back in VS Code:

```powershell
git checkout main
git pull
git branch -d feature/ttm-column
```

**You'll know it worked when** `git status` says you're on `main` with
nothing to commit, `pytest tests/ -v` shows `110 passed`, and an Income
Statement or Cash Flow Statement fetch shows a TTM column on the left.

The project charter is up to date on claude.ai -- nothing to pull for
that one, it's not a file in your repo.
