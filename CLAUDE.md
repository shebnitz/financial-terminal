# CLAUDE.md — Financial Terminal: Project Blueprint & Charter

**This file is the canonical, turnkey source of truth for this project.** It exists so that
Claude Code (or any other LLM, or a human picking this up cold) can open this repo and have
everything needed to keep building without re-deriving context: the full charter, every
decision made and why, what's built, what's left, what's still open, and how the owner likes to
work. It supersedes the Claude Docs charter as the living document — see Section 0 for why,
and keep *this* file updated with every future change, the same discipline the old charter
followed.

Last synced from the Claude Docs charter (`520a4d43-dd8d-4fb6-a0fb-3c3b090418e4`) at **v1.15
(2026-12-20)**; maintained directly in this file since then (current: **v1.29, 2026-12-29**). If you change scope, ship a tier, fix a bug, or make a decision worth
remembering, update this file in the same commit/session — don't let it drift the way a
second source of truth always eventually does.

---

## 0. Why this file exists, and how to use it

The project owner is a professional financial analyst / economic researcher with a
trading account, who is also learning Python, Git, and GitHub by building this project. The
project has two purposes, stated by the owner from the start: (1) build a genuinely useful free
financial-data terminal, and (2) learn Python/VS Code/GitHub along the way.

**Decided 2026-12-27: the switch happened.** Development now runs in Claude Code under the
Working Agreement v2 in Section 5. Background, kept for the record: as of 2026-12-26 the owner
was weighing a switch from this Claude Docs + Cowork-style session
(file edits proxied through a device bridge: stage → edit → commit → verify, with no direct
`device_bash` on his machine) to **Claude Code running directly in this repo**, specifically
to speed up the build. Claude Code's convention of auto-loading a `CLAUDE.md` at the repo root
as persistent project context is *exactly* the mechanism the owner asked for when he said the
charter needs to be "the best possible source for a turnkey blueprint to hand off to another
LLM, or in the event it needs to start from scratch." That's why this file exists, why it's
named `CLAUDE.md` rather than `CHARTER.md`, and why it lives at the repo root instead of in
Claude's own Docs product.

**How to use this file, if you're an LLM picking this project up for the first time:**
1. Read Section 1 in full — it is the project charter, reproduced faithfully. It is long on
   purpose. Don't skim it; the field-by-field tag tables in particular are load-bearing.
2. Read Section 2 (current state) and Section 3 (what's left) to know where to pick up.
3. Read Section 4 (known gaps) before you assume a field "should" have data — some genuinely
   don't, for company-specific tagging reasons already diagnosed.
4. Read Section 5 (working conventions) before you touch code — the owner has specific, explicit
   preferences about process (branches, PRs, who types the code, when to propose vs. build).
5. Section 6 catalogs the existing teaching-style guides. They're historical — see that
   section for whether to keep writing them.

**What changed vs. the old process:** the charter used to live as a Claude Doc and get updated
by Claude through a docs-editing API. Going forward (if the owner adopts Claude Code), **this
markdown file is the one to edit** — plain file edits, same as the code. The Claude Doc isn't
being deleted; see Section 9 for the recommendation on what happens to it.

---

## 1. The Project Charter (full text)

> Everything in this Section 1 is reproduced from the Claude Docs charter as of v1.15
> (2026-12-20), as faithfully as a markdown transcription allows. Tables and checklists are
> the charter's actual content, not a paraphrase. Section numbers below match the original
> charter's own section numbers for easy cross-reference.

### 1.1 Executive Summary & Project Scope

**Status as of this charter:** the first working slice is built and running — `sec_edgar.py`
looks up any ticker's CIK, fetches its XBRL company facts, and builds a table for one of the
three statements; `app.py` is the Streamlit GUI on top of it (ticker box, statement picker,
CSV export); an offline test suite (3 tests, at charter-creation time — now 321) verifies the
trickier parsing logic without touching the network. The owner has it running end-to-end and is
partway through setting up Git/GitHub.

**Purpose of this charter:** before writing more code, lock down the design of the two next
major features the owner wants — (1) a full field library with on/off toggles and named presets,
and (2) a 10-company peer comparison panel — so both get built once, correctly, instead of
iterated on blind.

(In practice the charter kept growing well past those two features — see the Version History
in 1.12 — but that original purpose is why the document exists at all and why it's structured
as a field-by-field spec rather than a narrative.)

### 1.2 Guiding Principles & Constraints

1. **Free tools only, two sources now.** SEC EDGAR's XBRL API stays the primary source for
   every financial-statement line item — no Bloomberg, no paid Financial Modeling Prep tier,
   no paid API keys of any kind. Market-data fields SEC simply doesn't carry (Market cap,
   Beta, P/E, P/B, P/S) come from Finviz via the `finvizfinance` package instead: also free,
   but an unofficial scraper against Finviz's website rather than a sanctioned API. It's used
   sparingly, cached the same way SEC calls are, and every field it supplies is labeled
   Finviz-sourced in the UI so the owner always knows which numbers are SEC-official and which
   aren't.
2. **SEC fair-access policy, respected by design.** Every request carries a real name + email
   in its User-Agent (`config.py` / `.env`), and responses are cached to disk (12-hour TTL) so
   the app never re-hammers SEC's servers on every Streamlit rerun. SEC's own guidance asks for
   a soft ceiling of roughly 10 requests/second; the peer comparison panel (Section 1.5) is
   designed around staying well under that.
3. **Learning-first, not just working.** Every feature is also a lesson: code favors clarity
   over cleverness, the data layer (`sec_edgar.py`) stays completely ignorant of the GUI so it
   can be tested and reasoned about on its own, and every roadmap tier (Section 1.7) maps to
   specific Python and Git concepts (Section 1.8).
4. **Local-first scope — now provisional, not permanent.** The app runs on the owner's machine via
   VS Code today. His GitHub repo is already public, which is the one prerequisite for free
   deployment via Streamlit Community Cloud later — so this constraint can change (Section
   1.9), though there's no active plan to deploy yet.
5. **Show your work — a finance teaching tool (added v1.21, the owner's words, 2026-12-28).**
   The app teaches finance (curriculum parallels: CFA, NYU Stern / Damodaran) and Bloomberg
   terminal standards, so the best answer isn't enough: every figure must be laid out so its
   components can be seen and its path traced — formula, inputs, source, as-of date. Use the
   most standard sources (SEC first) and standard definitions, named as such (e.g. Bloomberg's
   EVA = EBIT(1−t) − WACC × (TE + LTD)). Show uncertainty (beta's R², analyst counts). And
   make every value usable in third-party tools — the owner's own DCF workbooks: copy/paste
   individual cells, CSV, and Excel exports built from **live formulas**, not pasted values.

> **Note for whoever builds next:** principle 3 ("learning-first, code gets written and
> explained, not just handed over") is the one principle in direct tension with the owner's stated
> reason for considering Claude Code — speed. See Section 9 for how this tension should
> probably resolve.

### 1.3 Data Architecture: Full Field Taxonomy & Coverage Matrix

This is the field-by-field spec: every line item the app surfaces, the candidate XBRL tag(s)
tried for it (in order — first tag with data for a given period wins; later tags are
fallbacks, not replacements), and whether it was already built at charter-creation time ("New"
= planned at charter time, since built; "Built" = already working before the charter existed).
All of it is implemented in `sec_edgar.py`'s `STATEMENTS` dict now, modulo the gaps noted in
Section 4.

#### Balance Sheet

| Field | Candidate XBRL tag(s) | Status |
|---|---|---|
| Cash and cash equivalents | `CashAndCashEquivalentsAtCarryingValue`, `Cash`, `CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents` (v1.29, CVX/PG — includes restricted cash) | Built |
| Short-term investments | `ShortTermInvestments`, `MarketableSecuritiesCurrent` | Built |
| Accounts receivable, net | `AccountsReceivableNetCurrent` | New |
| Inventory | `InventoryNet` | New |
| Prepaid expenses & other current assets | `PrepaidExpenseAndOtherAssetsCurrent` | New |
| **Total current assets** | `AssetsCurrent` | Built |
| Property and equipment, net | `PropertyPlantAndEquipmentNet` | Built |
| Operating lease right-of-use assets | `OperatingLeaseRightOfUseAsset` | New |
| Goodwill | `Goodwill` | New |
| Intangible assets, net | `FiniteLivedIntangibleAssetsNet` | New |
| Long-term investments | `LongTermInvestments` | New |
| Deferred tax assets | `DeferredTaxAssetsNetNoncurrent` | New |
| Other non-current assets | `OtherAssetsNoncurrent` | New |
| **Total assets** | `Assets` | Built |
| Accounts payable | `AccountsPayableCurrent` | New |
| Accrued and other current liabilities | `AccruedLiabilitiesCurrent` | New |
| Operating lease liabilities, current | `OperatingLeaseLiabilityCurrent` | New |
| Short-term borrowings | `ShortTermBorrowings`, `NotesAndLoansPayable` (v1.27, KO), `CommercialPaper`, `OtherShortTermBorrowings` | **v1.16** |
| Long-term debt, current portion | `LongTermDebtCurrent`, `NotesPayableCurrent` (v1.15), `LongTermDebtAndCapitalLeaseObligationsCurrent`, `DebtCurrent` (both v1.16) | New |
| Current debt, total (reference; v1.28) | `DebtCurrent` — all current debt in one figure, when tagged | **v1.28** |
| **Total current liabilities** | `LiabilitiesCurrent` | Built |
| Long-term debt | `LongTermDebtNoncurrent`, `LongTermDebtAndCapitalLeaseObligations`, `LongTermNotesAndLoans`, `LongTermNotesPayable` (all three v1.16), `LongTermDebt` | Built |
| Operating lease liabilities, non-current | `OperatingLeaseLiabilityNoncurrent` | New |
| Operating lease liabilities, total | `OperatingLeaseLiability`; else current + non-current | **v1.25** |
| Finance lease liabilities, current | `FinanceLeaseLiabilityCurrent` | **v1.16** |
| Finance lease liabilities, non-current | `FinanceLeaseLiabilityNoncurrent` | **v1.16** |
| Finance lease liabilities, total | `FinanceLeaseLiability`; else current + non-current | **v1.16** |
| Deferred tax liabilities | `DeferredTaxLiabilitiesNoncurrent` | New |
| Other long-term liabilities | `OtherLiabilitiesNoncurrent` | New |
| **Total liabilities** | `Liabilities` | Built |
| Common stock & additional paid-in capital | `AdditionalPaidInCapital` | New |
| Accumulated other comprehensive income (loss) | `AccumulatedOtherComprehensiveIncomeLossNetOfTax` | New |
| Retained earnings | `RetainedEarningsAccumulatedDeficit` | New |
| **Total stockholders' equity** | `StockholdersEquity`, `StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest` (v1.21, T) | Built |
| **Total liabilities and equity** | `LiabilitiesAndStockholdersEquity` | Built |

#### Income Statement

| Field | Candidate XBRL tag(s) | Status |
|---|---|---|
| Total revenue | `Revenues`, `RevenueFromContractWithCustomerExcludingAssessedTax` | Built |
| Cost of revenue | `CostOfRevenue` | Built |
| Gross profit | `GrossProfit` | Built |
| Research and development | `ResearchAndDevelopmentExpense` | Built |
| Sales and marketing | `SellingAndMarketingExpense` | New |
| General and administrative | `GeneralAndAdministrativeExpense` | New |
| Selling, general and administrative (combined) | `SellingGeneralAndAdministrativeExpense` | Built |
| Total operating expenses | `CostsAndExpenses` | New |
| Operating income | `OperatingIncomeLoss` | Built |
| Interest income | `InvestmentIncomeInterest` | New |
| Interest expense | `InterestExpense`, `InterestExpenseNonoperating`, `InterestExpenseOperating` (**split by the 2024 taxonomy update — see 1.12 v1.14**), `InterestExpenseDebt` (v1.18, META) | New |
| Other income (expense), net | `NonoperatingIncomeExpense` | New |
| Income before taxes | `IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest`, `IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments` (v1.29, CVX/AMZN) | New |
| Provision for income taxes | `IncomeTaxExpenseBenefit` | New |
| **Net income** | `NetIncomeLoss` | Built |
| EPS, basic | `EarningsPerShareBasic` | New |
| EPS, diluted | `EarningsPerShareDiluted` | Built |
| Weighted avg. shares, basic | `WeightedAverageNumberOfSharesOutstandingBasic` | New |
| Weighted avg. shares, diluted | `WeightedAverageNumberOfDilutedSharesOutstanding` | New |

> Weighted avg. shares (basic and diluted) are the only two fields in the entire codebase
> flagged `additive=False` on their `LineItem` — see 1.12 v1.13 for why, and don't flip this
> without reading that entry: summing a share count across quarters isn't a real number.

#### Cash Flow Statement

| Field | Candidate XBRL tag(s) | Status |
|---|---|---|
| Depreciation and amortization | `DepreciationDepletionAndAmortization` (**plus plain `Depreciation` fallback — see 1.12 v1.14**) | New |
| Stock-based compensation | `ShareBasedCompensation` | New |
| Deferred income taxes | `DeferredIncomeTaxExpenseBenefit` | New |
| **Net cash from operating activities** | `NetCashProvidedByUsedInOperatingActivities` | Built |
| Capital expenditures | `PaymentsToAcquirePropertyPlantAndEquipment`, `PaymentsToAcquireProductiveAssets` (v1.22, NVDA/T) | Built |
| Purchases of investments | `PaymentsToAcquireInvestments`, `PaymentsToAcquireMarketableSecurities` (v1.16), `PaymentsToAcquireAvailableForSaleSecuritiesDebt` | New |
| Maturities/sales of investments | `ProceedsFromSaleMaturityAndCollectionsOfInvestments` (**plus the AFS-securities fallback — see 1.12 v1.14**) | New |
| Acquisitions, net of cash acquired | `PaymentsToAcquireBusinessesNetOfCashAcquired` | New |
| **Net cash from investing activities** | `NetCashProvidedByUsedInInvestingActivities` | Built |
| Repurchases of common stock | `PaymentsForRepurchaseOfCommonStock` | New |
| Proceeds from debt issuance | `ProceedsFromIssuanceOfLongTermDebt` | New |
| Repayments of debt | `RepaymentsOfLongTermDebt` | New |
| **Net cash from financing activities** | `NetCashProvidedByUsedInFinancingActivities` | Built |
| Effect of exchange rate changes | `EffectOfExchangeRateOnCashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents` | New |
| **Net change in cash** | `CashAndCashEquivalentsPeriodIncreaseDecrease` | Built |

#### Derived metrics (computed, not fetched)

| Metric | Formula |
|---|---|
| Gross margin % | Gross profit / Total revenue |
| Operating margin % | Operating income / Total revenue |
| Net margin % | Net income / Total revenue |
| Free cash flow | Net cash from operating activities − Capital expenditures |
| **Total debt** | Short-term borrowings + Long-term debt, current portion + Long-term debt + Finance lease liabilities — tag-aware, see note below (v1.16) |
| **Total debt incl. operating leases** | Total debt + Operating lease liabilities, total (v1.25; blank when Total debt is blank) |
| ↳ *parts* (v1.26) | Indented sub-rows under each total: Short-term borrowings, Current portion of long-term debt, Long-term debt non-current, Finance lease liabilities (under Total debt); Operating lease liabilities (under incl. operating leases). Each shows what it *contributes*, so they add up to the total exactly |
| Debt / equity | Total debt / Total stockholders' equity |
| Current ratio | Total current assets / Total current liabilities |
| LT (non-current) liabilities | `LiabilitiesNoncurrent` tag when reported; else Total liabilities − Total current liabilities |

> **Total debt (v1.16) is tag-aware.** `build_statement()` records which XBRL tag supplied each
> line item's value for each period, and `_total_debt()` uses that to avoid double-counting:
> a debt line sourced from a lease-inclusive tag (`LongTermDebtAndCapitalLeaseObligations*`,
> `DebtCurrent`) doesn't get finance leases added again; a `DebtCurrent`-sourced current line
> already includes short-term borrowings; and a Short-term borrowings figure within 2% of the
> current-debt figure is treated as the same balance tagged twice (IBM). Finance leases use the
> current/non-current split when reported, else the total (MSFT reports only the total).
> Validated against live SEC data for ORCL, GOOGL, MSFT, AAPL, META, AMZN, TSLA, NVDA, KO, T,
> IBM — e.g. T FY2025 = $136,100M, matching its `LongTermDebt` + finance leases exactly.
> Residual imperfections are listed in Section 4.
>
> **Total debt's breakdown (v1.26).** `debt_components()` returns each part's contribution and,
> when a reported part adds nothing, why (`df.attrs["_debt_notes"]`, shown as "in other line").
> The parts are `DerivedMetric`s with `parent=` set: no sidebar checkbox, shown indented (↳)
> whenever the parent row is (`rows_to_show()`). `missing_parts()` flags a part that's blank in
> a period while another period of the same table reports a non-zero value — the table shades
> that cell and its total amber ("⚠ missing") so a smaller quarter reads as missing data, not
> less debt — unless the nearest reported values on both sides are zero (v1.27: companies drop
> a balance-sheet line when it's zero). Values are never filled in or carried forward. The
> "tagged twice" rule (IBM) applies only when the short-term figure comes from the broad
> `ShortTermBorrowings` tag (v1.27). When `ShortTermBorrowings` equals `DebtCurrent` (all current
> debt), the current maturities are already inside it and aren't added again (v1.28, JNJ).
>
> **Balance-sheet dates (v1.28).** Point-in-time facts are kept only on dates the company files a
> balance sheet for — where it reports total assets or total equity, or a reporting period
> (quarter to full year) of net income or operating cash flow ends (`_balance_sheet_dates()`).
> This drops issuance dates (JNJ 2024-05-15) and accounting-standard opening balances
> (2019-01-01 for IBM / MCD, TSLA's 2021-01-01 and 2024-01-01), which used to appear as columns.
>
> **Which balance sheet valuation uses (v1.29).** `valuation_balance_sheet()` — called by the
> Valuation tab (so WACC and the DCF), Comparables EV and the industry comparison — returns the
> newest balance sheet, unless it reports no long-term debt at all while one within the last
> five quarters does; then the latest complete balance sheet is used for debt, cash and equity
> alike, with a note (Valuation notes; † in Comparables). Of 25 large companies only CVX falls
> back (its 10-Q long-term debt is under company-specific tags).

#### Market data (Finviz-sourced, via `finvizfinance`'s `stock_fundament()`)

| Field | Source field |
|---|---|
| Market cap | `Market Cap` |
| Beta | `Beta` |
| P/E | `P/E` |
| P/B | `P/B` |
| P/S | `P/S` |

### 1.4 Field Toggles & Presets

Individual per-field toggles (grouped checkboxes by statement section, replacing an original
flat multiselect) plus five named presets:

| Preset | Fields included |
|---|---|
| Concise | Total revenue, Net income, Total assets, Total debt, Total stockholders' equity, Net cash from operating activities, Free cash flow, Cash and cash equivalents, Capital expenditures, Depreciation and amortization, Interest expense, Operating income, Total operating expenses |
| Full | Every field in Section 1.3 |
| Free Cash Flow Mode | Total revenue, Net income, Net cash from operating activities, Capital expenditures, Free cash flow |
| Profitability Mode | Total revenue, Gross profit, Gross margin %, Operating income, Operating margin %, Net income, Net margin %, EPS diluted |
| Leverage Mode | Total assets, Total liabilities, Total debt, Total debt incl. operating leases (v1.25), Total stockholders' equity, Debt/equity, Cash and cash equivalents |

Preset composition was confirmed as-is (2026-09-20) — see Section 1.9 for that decision
record. The `Preset` structure (a small `dataclass`, matching `LineItem`'s style) lives in
`sec_edgar.py` next to `STATEMENTS`, since it's still data about fields, not GUI code — and
it's state-managed via `st.session_state` so a chosen preset survives switching statements.

### 1.5 Comparables Analysis Specification

Shipped as the **"Comparables Analysis" tab** (renamed from the originally-planned "Peer
Comparison" — the owner supplied a real comps-table screenshot to match, so a fixed-shape
`build_comparables_table()` shipped instead of the more open-ended `build_peer_comparison()`
originally sketched).

**Data model** — Price / Market Cap / EV across the top; Sales / EBITDA / EBIT / Earnings
(all TTM) / Beta in the middle; EV/Sales, EV/EBITDA, EV/EBIT, P/E on the right; Average row at
the bottom (no Median — see below). Up to 10 tickers at once.

- **P/E basis** (resolved 2026-09-27, logged 2026-09-28): P/E in this table is computed as
  Market cap / Earnings (TTM) from EDGAR data, **not** pulled from Finviz's own P/E figure —
  kept consistent with the other three multiples, all of which are EDGAR-derived.
- **v1.1** (2026-09-27): added the data model itself (Price/Market Cap/TEV at the time;
  Sales/EBITDA/EBIT/Earnings as TTM; EV/Sales, EV/EBITDA, EV/EBIT, P/E).
- **v1.2** (2026-09-28): renamed the TEV column to **EV**, added a **Beta** column with an
  **Average-only** summary row (explicitly no Median), and fixed a `finvizfinance` parsing bug
  that was crashing every single ticker lookup.

**Fetch strategy:** sequential, not concurrent — one ticker at a time with a progress bar
(`st.progress`), reusing the existing on-disk cache so a company already looked up in the
Single Company tab doesn't get re-fetched. Deliberately not using threading/concurrency here
at spec time: it would finish faster, but it also multiplies the risk of tripping SEC's rate
limits and adds a layer of Python the owner hadn't learned yet — flagged as a good Tier 5 stretch
goal rather than a Tier 3 requirement. (**It was in fact built later, concurrently, in v1.7 —
see Section 1.7, Tier 5 — bounded by `MAX_COMPARABLES_WORKERS` and a shared rate limiter.**)

**Partial failures:** one bad ticker (typo, delisted company, no data for that field) shows as
a blank/error for that column only — never crashes the whole panel or blocks the other 9
companies from displaying.

**Period alignment:** align by MRQ (most recently reported quarter) for each company, not by
matching fiscal year — judged too volatile company to company. A company whose MRQ is a 10-K
period gets computed an implied Q4 (full-year total minus already-reported quarters) and a
star marker in the grid, since that period's duration-type figures are annual totals, not one
quarter; this falls back to a starred annual total only when Q1–Q3 data is unavailable.

**Output:** the side-by-side table on screen, plus one CSV export of the full grid (same
`st.download_button` pattern as the Single Company tab, just wider).

**Known gap vs. original spec:** a shared Quarterly/TTM period-mode toggle (for both Single
Company and Comparables Analysis) was specced but **not built** — Comparables Analysis is
TTM-only, with no toggle, and Single Company has its own separate Annual/Quarterly control
(Tier 4) rather than a shared one. Not currently prioritized; flag it if the owner brings it up.

### 1.6 Technical Architecture

**What exists today:**
- `config.py` — reads SEC contact info from `.env`
- `sec_edgar.py` — the data layer: CIK lookup, company facts fetch + disk cache, the
  `STATEMENTS` tag map, `build_statement()`
- `app.py` — the Streamlit GUI: ticker input, statement picker, quarter slider, row
  multiselect, CSV export
- `tests/test_sec_edgar.py` — offline tests against hand-built fake SEC data
- `sec_edgar.py`'s Comparables Analysis additions (v1.1) — `get_market_data()` (Finviz, via
  `finvizfinance`), `_company_period_is_annual_only()`, `_ttm_sum()`,
  `build_comparables_table()`, `comparables_field_formats()`; `tests/test_comparables.py`
- `app.py`'s Comparables Analysis tab (v1.1) — `st.tabs(["Single Company", "Comparables
  Analysis"])`, its own ticker input, progress bar, per-ticker error warnings, CSV export;
  `tests/test_app_comparables.py`
- `sec_edgar.py`'s Tier 4 additions (v1.3) — `period_type` param on
  `build_statement()`/`_quarterly_points()` (Annual 10-K vs Quarterly 10-Q), retry-with-backoff
  in `_get_json()` for network errors/429/5xx; `tests/test_period_type.py`,
  `tests/test_error_handling.py`
- `app.py`'s Period type radio (v1.3) — Quarterly (10-Q) / Annual (10-K) choice on the Single
  Company tab, relabeled period-count slider, annual-mode empty-result warning
- `app.py`'s Dollar units toggle (v1.4) — $ millions / $ billions radio next to Period type;
  scales every dollar line item except EPS and share counts (via `field_units()`), fixes an
  EPS-rounding display bug, scales the CSV export to match
- `app.py`'s Trend chart (v1.5) — a "Metric to chart" selectbox plus `st.line_chart` under the
  Single Company table, scaled consistently with the millions/billions toggle via the pure
  `_trend_series()` helper
- (Not listed in this bullet list at charter-read time, but shipped per the version history
  and confirmed in code this session: the Tier 7 TTM column, the Tier 8 Growth % toggle, Tier
  5's concurrent comparables fetching, and the Tier 2 Preset/toggle system.)

**What Tiers X+ would add** (as specced; cross-check against Section 1.7/Section 3 for actual
ship status):
- A `Preset` structure mapping preset names to field lists — lives in `sec_edgar.py`, next to
  `STATEMENTS` *(shipped, Tier 2)*
- A `build_peer_comparison(tickers, statement, fields, period_end)` function in `sec_edgar.py`,
  built on top of `build_statement()` *(superseded by `build_comparables_table()`, Tier 3)*
- In `app.py`: `st.tabs(["Single Company", "Peer Comparison"])`, grouped sidebar checkboxes,
  preset `st.selectbox` *(shipped under the "Comparables Analysis" name, Tier 3)*
- A period-mode parameter (Quarterly / TTM) on `build_statement()` and
  `build_peer_comparison()`, plus a helper that computes an implied quarter — used for both
  TTM math and 10-K-only MRQ periods *(the implied-quarter helper shipped as part of Tier 3's
  MRQ alignment; the general TTM column shipped as Tier 7; the shared Quarterly/TTM toggle
  across both tabs did not ship — see the gap noted at the end of Section 1.5)*

**What deliberately isn't built yet:** the data layer's `_quarterly_points()`/
`build_statement()` functions are the foundation everything else (TTM, growth %, comparables)
is built on top of — resist the urge to build a parallel path for a new feature; extend these.

### 1.7 Feature Roadmap (Tiers)

All of the following have shipped except where noted. Status markers reflect the charter's own
checklist checkmarks plus the version-history entries in 1.12.

**Tier 1 — Full Field Taxonomy + Derived Metrics** *(shipped)*
- [x] Remove the accidentally-cloned `finvizfinance` folder from the project and add
  `finvizfinance` to `requirements.txt` as a normal pip dependency instead
- [x] Expand `STATEMENTS` to the full field list in Section 1.3, including LT (non-current)
  liabilities
- [x] Add a derived-metrics layer (gross/operating/net margin, free cash flow, total debt,
  debt/equity, current ratio, LT liabilities)
- [x] Extend the offline test suite to cover the new fields and derived metrics

**Tier 2 — Field Toggle & Preset System** *(shipped)*
- [x] Build the `Preset` data structure and the 5 presets in Section 1.4
- [x] Replace the flat multiselect with grouped checkboxes per statement section
- [x] Wire up the preset selectbox and session_state persistence per statement

**Tier 3 — Comparables Analysis** *(shipped, v1.1/v1.2, with one noted gap)*
- [x] Add the "Comparables Analysis" tab (renamed from the originally-planned "Peer
  Comparison") and up-to-10-ticker input — done 2026-09-27
- Superseded 2026-09-27: `build_comparables_table()` shipped instead of the more open-ended
  `build_peer_comparison()` originally sketched, per the owner's real comps-table screenshot. v1.2
  (2026-09-28) renamed TEV to EV and added the Beta column/Average row, plus a `finvizfinance`
  parsing-bug fix.
- [x] Integrate `finvizfinance` for Market cap / Beta / P/E / P/B / P/S, clearly labeled as
  Finviz-sourced in the UI
- [x] Sequential fetch with progress bar and per-ticker error isolation
- [x] Align by MRQ; compute implied Q4 for companies whose MRQ is a 10-K period (star-marked),
  falling back to a starred annual total only when Q1–Q3 data is unavailable
- [ ] Add a Quarterly / TTM period-mode toggle, shared by Single Company and Comparables
  Analysis — **NOT done as of v1.1**; Comparables Analysis is TTM-only (no toggle), Single
  Company has its own separate period-type control (see Tier 4), not a shared one
- [x] CSV export of the comparison grid

**Tier 4 — Polish & Robustness** *(shipped, v1.3)*
- [x] Annual (10-K) vs. quarterly (10-Q) toggle — done 2026-09-28: Single Company tab only;
  Comparables Analysis still has no period-type choice of its own
- [x] Clearer error messages (bad ticker, SEC downtime, rate-limit backoff) — done 2026-09-28:
  `_get_json()` retries a network failure, SEC 5xx, or SEC 429 (respecting Retry-After) with
  exponential backoff before raising a plain-English `SecEdgarError`; 404/403 fail immediately,
  never retried
- [x] Handle the fiscal-period-alignment decision from Section 1.9 once it's made — done:
  already satisfied by Tier 3's MRQ alignment + star-marking; confirmed 2026-09-28, no new
  Tier 4 work needed

**Tier 5 — Stretch Goals** *(shipped)*
- [x] Simple trend chart for one metric over time (`st.line_chart`) — done (v1.5)
- [x] Concurrent/multithreaded peer fetching (with rate-limit safeguards) — done (v1.7)
- [ ] Multipage Streamlit restructure — **not done**
- [ ] Swap the JSON file cache for SQLite — **not done**
- Long-term direction (The owner's own framing, 2026-10-05): eventually push this toward something
  as close as possible to a Bloomberg Terminal, with as much agentic functionality as the
  free-data constraint allows — e.g. an MCP server (`edgartools` was the concrete example
  discussed) or a similar LLM-tool layer wired into the app itself, not just used to help build
  it. Explicitly deferred: the near-term priority stays establishing the most accurate free
  data foundation possible (Tiers 1–4) before adding any agentic layer on top. *(See Section
  1.11, Long-Term Vision, for the fuller version of this.)*

**Tier 6 — Valuation Engine (Cost of Debt / Cost of Equity / WACC)** *(core shipped — 6a
v1.16, 6b v1.17, 6c v1.18, 6d v1.19, 6e v1.20; stretch items deferred)*
Bumped ahead of the remaining Tier 5 stretch items per the owner's priority call (v1.8,
2026-10-23); v1.9 added the Total-debt expansion. Builds toward the comps-style valuation
workbook the owner keeps by hand, from free data only. Approved plan (2026-12-27), one PR each:
- [x] **6a — Debt foundation (v1.16):** Short-term borrowings and Finance lease liabilities
  folded into a tag-aware Total debt; ORCL's non-current debt tag found
  (`LongTermNotesAndLoans` / `LongTermNotesPayable`); KO/T long-term debt (combined tag);
  GOOGL/AMZN Purchases of investments; GOOG Maturities/sales confirmed already working.
- [x] **6b — FRED connector (v1.17):** `fred_data.py` — 10-year Treasury (`DGS10`) and ICE
  BofA option-adjusted spreads for AAA, AA, A, BBB, BB, B and CCC & lower (plus blended IG/HY),
  with the same 12-hour disk cache and retry/backoff pattern as `_get_json`. **No API key:**
  uses FRED's public CSV download (`fred.stlouisfed.org/graph/fredgraph.csv?id=…`) — the
  official API needs a key in the URL, which the cloud credential store can't inject, and the
  CSV serves the same data with no signup. Helpers return decimals plus as-of dates
  (`risk_free_rate()`, `credit_spreads()`, `latest_value()`). Data layer only — the UI comes in
  6d's Valuation tab.
- [x] **6c — Cost of Debt (v1.18):** `valuation.py`, data layer only. Assumptions confirmed by
  the owner 2026-12-27: **Damodaran's coverage → rating table** (fetched live from his NYU page,
  cached a week, built-in January 2026 snapshot as fallback; large non-financial table by
  default, financial-firm table selectable) and **Plan A for maturity — the company's own 10-K
  principal maturity schedule** (`LongTermDebtMaturitiesRepaymentsOfPrincipal*`), priced as one
  amortizing bond at the effective coupon (TTM interest / Total debt) and discounted at the Cost
  of Debt; the "after year five" lump is spread at the year-1-to-5 pace (Damodaran's lease
  convention, capped at 30 years) and backed out of `LongTermDebt` when untagged (KO). Plan B,
  only with no schedule (NVDA): Damodaran's level-coupon approximation, assumed N = 5 years (a
  placeholder). Pre-tax Kd = 10Y Treasury + CRP (default 0; 6d adds Damodaran's CRP table) +
  the rating bucket's live ICE BofA OAS (default) or Damodaran's notch spread. Finance leases
  added at book; operating leases capitalized as the PV of the 10-K payment schedule at Kd,
  scaled to today's reported liability. `credit_spread_matrix()` gives the full
  rating-by-rating sensitivity table. Cross-check: the company's own `LongTermDebtFairValue`
  where tagged. `python valuation.py MSFT ORCL` prints the build-up.
- [x] **6d — Cost of Equity + WACC (v1.19):** in `valuation.py` plus a new **Valuation** tab in
  `app.py`. Ke = 10Y Treasury + β × (ERP + CRP) — Damodaran's "beta approach". ERP = his
  monthly implied ERP (headline: trailing 12 month, adjusted payout), parsed from his home page
  and measured against the same raw Treasury the app uses as rf. Country risk from his
  `ctryprem.html` table (178 countries): equity CRP and sovereign default spread, both taken
  **relative to the US** (the US itself is Aa1 with a 0.23% spread already embedded in the
  Treasury), so a US company gets zero and an Aaa country slightly negative; the default spread
  feeds 6c's Kd. Tax rate = the country's marginal rate from his table (US 25%). β = Finviz
  regression beta, overridable. WACC on market values: Finviz market cap and 6c's MV of debt
  including finance leases, plus capitalized operating leases by default (toggle). Every
  Damodaran input is fetched live (weekly cache) with built-in snapshots in
  `damodaran_snapshot.py` as fallback; the country picker never hits the network to render.
  The tab shows Ke / Kd / after-tax Kd / WACC, a sourced build-up table, the credit spread
  sensitivity matrix, warnings (e.g. a beta so low that Ke ≈ Kd), and a CSV export.
- [x] **6e — Company-specific beta (v1.20):** `beta.py`, approved by the owner 2026-12-27 (he
  prefers a company-specific beta over industry betas). Our own OLS regression of the stock's
  returns on the S&P 500 Total Return index (`^SP500TR`; `^GSPC` fallback), from Yahoo
  Finance's free chart endpoint (adjusted close, 10 years of daily prices per request, 12-hour
  disk cache; Yahoo 429s requests' default User-Agent, so a generic browser-style one is sent).
  Window (1/2/3/5Y) and frequency (daily/weekly/monthly) are selectable; default **5Y monthly**
  (the convention behind Yahoo/Finviz betas — our raw numbers match Finviz within ~0.07).
  The cost of equity uses the **Blume-adjusted** beta (0.67 × raw + 0.33, Bloomberg's "Adj
  Beta") by default; raw, Finviz, or a typed-in beta are the alternatives. Every estimate
  carries R², standard error, a 95% range and n; a low R² (< 0.10) raises a warning. If Yahoo
  fails, Finviz's beta is used with a note. The tab shows all betas side by side, marking the
  one used.
- [ ] Stretch, deferred — per-tranche coupon/maturity via `FilingSummary.xml` + rendered
  Financial Report tables (individual notes share dimensional tags the companyfacts API
  doesn't expose); off-balance-sheet purchase/capacity commitments.

**Tier 7 — TTM Column** *(shipped, v1.10, with two real bugs found and fixed post-ship)*
- [x] TTM column added to Income Statement and Cash Flow Statement tables, quarterly mode only
- [x] Derived metrics (margins, Free cash flow, …) recomputed from TTM-summed inputs, not
  averaged
- [x] Balance Sheet and Annual mode correctly excluded
- [x] TTM always reflects the real trailing four quarters, independent of the "How many recent
  quarters?" display slider
- [x] Honest partial TTM for a company with fewer than four quarters of history (no padding),
  matching the precedent `_ttm_sum()` set in Tier 3
- [x] Trend chart updated to exclude the TTM column from the charted line — it's a summary, not
  a real point in time
- [x] CSV export carries the TTM column through automatically, matching the screen

Two real bugs were found and fixed after shipping (both documented in `TIER7_GUIDE.md` and the
version history, 1.12): (1) the undisclosed-Q4 derivation was grabbing a discrete quarter's
value instead of a running nine-month cumulative total when a company tagged both — overstated
derived Q4 by ~2.8x for MSFT before the fix (v1.12); (2) the same FY-minus-9-month derivation
was wrongly applied to share counts, which don't accumulate like dollar flows — fixed by adding
an `additive` flag to `LineItem` (default `True`), set `False` only on the two
Weighted-avg-shares fields (v1.13).

**Tier 8 — Growth % Chart Toggle** *(shipped, v1.11)*
- [x] Chart view toggle (Value / Growth %) added to the existing Trend chart, not a second
  chart
- [x] Growth basis (QoQ / YoY) selectable in Quarterly mode, both computed via pandas
  `pct_change`
- [x] Annual mode skips the Growth basis picker — one period back is already one year back
  there
- [x] TTM column excluded from the growth series, same as the Trend chart's Value view
- [x] Missing-prior-period comparisons dropped rather than shown as a fake 0% or infinite
  change
- [x] Helpful empty-state messaging distinguishes "not enough quarters fetched for YoY" from
  "every comparison came back empty"
- [x] Percent-of-a-percent-row semantics documented (a margin's own value change, not a
  percentage-point move)

### 1.8 Learning Objectives

| Tier | Python concepts | Git/GitHub practice |
|---|---|---|
| Tier 1 | Dataclasses (already used for `LineItem`), dictionaries, list comprehensions | `git checkout -b feature/full-field-taxonomy`, commit, push, open a pull request into `main`, merge it |
| Tier 2 | More dataclasses, `st.session_state`, nested data structures (dict of dicts) | Same branch→commit→PR→merge cycle, on `feature/toggle-presets` |
| Tier 3 | Functions with multiple return shapes, loops with per-item error handling (`try`/`except` inside a loop) | `feature/peer-comparison`, plus practice reviewing your own PR diff before merging |
| Tier 4 | Enums or string constants, defensive coding (validating input before using it) | Smaller, more frequent branches — one per polish item |
| Tier 5 | Threading/concurrency (`concurrent.futures`), SQL basics (if SQLite is picked up) | Same workflow, by now second nature |

### 1.9 Open Questions (all resolved as of this charter)

1. **Preset composition** — do the 5 presets and their field sets in Section 1.4 look right?
   *Resolved 2026-09-20: confirmed as-is (Concise, Full, Free Cash Flow Mode, Profitability
   Mode, Leverage Mode).*
2. **Annual vs. quarterly in peer comparison** — *Resolved 2026-09-20: 10-K support ships at
   Tier 4, not required for Tier 3's launch.*
3. **Fiscal-year misalignment** — align by "most recently reported quarter" per company, or by
   matching calendar quarter? *Resolved 2026-09-20: align by MRQ, not matching fiscal year —
   FY-to-FY was judged too volatile company to company. A company whose MRQ is a 10-K period
   gets a star marker in the peer grid, since that period's duration-type figures are annual
   totals, not one quarter.*
4. **Deployment** — *Resolved 2026-09-20: the GitHub repo is already public, the prerequisite
   for free deployment via Streamlit Community Cloud. Section 1.2's "local-first" constraint is
   now provisional, not permanent — no immediate move to deploy, but nothing blocks it later.*
5. **Comparables Analysis P/E basis and tab naming** — *Resolved 2026-09-27: built directly per
   the owner's explicit "update the code, plan, and charter accordingly" request (screenshot
   supplied), rather than flagged first per the usual working-agreement sequencing (Section
   1.10) — logged after the fact for visibility.* See Section 1.5 for the resolution itself.

No open questions remain unresolved in the charter as of v1.15. If new ones come up, log them
here (in this file, going forward) the same way, with a resolution note once decided — don't
let them live only in chat history.

### 1.10 Working Conventions & Preferences

> **Superseded 2026-12-27 by Working Agreement v2 (Section 5)** for items 3 and 5 below. Kept
> verbatim as the historical record.

These are the owner's explicit process preferences. They matter as much as the technical content —
read Section 9 (the Claude Code recommendation) for how to adapt the ones that were specific to
the old collaboration style:

1. Scope changes get proposed and recorded here (in this file, going forward), before any code
   changes — the roadmap in Section 1.7 is the single source of truth for what's next.
2. Every new function in `sec_edgar.py` gets an offline test before a feature is called "done,"
   matching the pattern already established.
3. The owner drives the terminal and VS Code himself for each build step; code gets written and
   explained, not just handed over — consistent with how the initial build and setup guide were
   done. **(This is the principle most directly in tension with "ramp up the speed of building
   out the app" — see Section 9.)**
4. Claude proposes designs and flags open questions (Section 1.9); the owner decides and approves
   scope before building begins on a tier.
5. Nothing syncs to GitHub automatically — `git add`/`commit`/`push` only happens when the owner
   runs it. Since the repo is public, double-check `.env` never shows up as tracked (`git
   status`) before any push.

### 1.11 Long-Term Vision

The owner's own framing (2026-10-05, reaffirmed 2026-10-23 when this section was added at v1.6):
push this toward something as close as possible to a **Bloomberg-style terminal**, with as much
agentic functionality as the free-data constraint allows. Added to the charter as "planning
only — nothing shipped as code" at v1.6; it remains planning-only.

**The four pillars** discussed:
- **Charts** — TradingView widgets (free tier) for price/volume charting, embedded in the app
- **Options** — analysis via yfinance-adjacent free APIs, likely as a dedicated "Options Lab"
  view/artifact
- **Economic indicators** — Leading/Coincident/Lagging indicator tracking, likely paired with a
  "Macro Tracker" Google Sheet rather than built entirely inside the app
- **Analyst consensus / news sentiment** — via `finvizfinance`/`yfinance`-adjacent free sources

**Budget ladder:** capped at **$99/month** for any paid component of this vision (none has been
adopted yet — everything shipped so far is free).

**Phased roadmap** (high-level, resequenceable — restored v1.16 from the charter's v1.13 Word
export):
- **Phase A** — settle the frontend-stack question; stand up the free TradingView widget
  embed; register for Schwab's Trader API and confirm what it actually returns.
- **Phase B** — Economic Indicators panel from free gov/FRED APIs, categorized
  Leading/Coincident/Lagging (Leading: ISM New Orders, Building Permits, 10Y–2Y spread,
  Initial Jobless Claims; Coincident: Nonfarm Payrolls, Industrial Production, Real Personal
  Income; Lagging: Unemployment Rate, CPI).
- **Phase C** — Analyst Consensus + News Sentiment scorecard (Finviz/yfinance + local
  FinBERT/VADER scoring of free RSS headlines).
- **Phase D** — Options Analysis wired to real Schwab chains (the owner has a Schwab/thinkorswim
  account; Schwab's Trader API is free for individual account holders), reusing the owner's
  Options Lab Black-Scholes/Greeks engine. Fallbacks: Tradier sandbox, FlashAlpha free tier.

Ordering is a default, not a commitment. **Open questions before Phase A:** (1) frontend stack
— stay in Streamlit, or move to a React/Svelte + Python-backend split or desktop wrapper (decide
before the Tier 5 multipage restructure, which would be partly throwaway under React);
(2) Schwab Trader API registration details and what the individual tier returns for options
chains; (3) the Macro Tracker Google Sheet — reference material, or a programmatic data
source? A visual mockup of the target layout exists as a Claude artifact
(`claude.ai/artifact/5jU7GWjnRRhN84Q69wUFU3`).

**Explicitly deferred, as of the most recent restatement:** establishing the most accurate free
data foundation possible (Tiers 1–4, all shipped) before adding any agentic layer on top. No
work has started on any of the four pillars, an MCP server, or an LLM-tool layer wired into the
app itself.

### 1.12 Version History

The charter's own change log, reproduced verbatim — this is the project's full decision log
and should be extended (in this file, going forward) every time something ships or a real
decision gets made:

- **v1.0** (2026-09-18) — initial charter.
- **v1.1** (2026-09-27) — adds the Comparables Analysis data model (Price/Market Cap/TEV,
  Sales/EBITDA/EBIT/Earnings as TTM, EV/Sales/EV/EBITDA/EV/EBIT/P-E) to Section 1.5 and Tier
  3's checklist, per the owner's real comps-table screenshot.
- **v1.2** (2026-09-28) — renames the TEV column to EV, adds a Beta column (with an
  Average-only summary row — no Median) to the Comparables Analysis table, and patches a
  `finvizfinance` parsing bug that was crashing every single ticker lookup.
- **v1.3** (2026-09-28) — adds Annual (10-K) vs. Quarterly (10-Q) `period_type` support to
  Single Company (Section 1.5's Data Architecture and the Tier 4 checklist), and
  retry-with-backoff error handling for SEC network failures, rate-limiting, and server errors.
- **v1.4** (2026-10-04) — adds a $ millions / $ billions display + export toggle (a new "Dollar
  units" radio next to Period type) on the Single Company tab; every dollar-denominated line
  item scales, EPS and share counts don't, and a pre-existing bug where EPS was rounding to
  whole dollars got fixed along the way.
- **v1.5** (2026-10-11) — adds a Trend chart (one metric over time, `st.line_chart`) to the
  Single Company tab per Tier 5's stretch-goal list, plus a "Launch Financial Terminal.bat"
  one-click launcher (not part of the app's test suite).
- **v1.6** (2026-10-23) — adds Section 1.11, the Long-Term Vision for a Bloomberg-style
  terminal (charts, options analysis, economic indicators, analyst consensus/news sentiment),
  with a researched free-first data-source plan, a budget ladder capped at $99/month, and a
  visual mockup. Planning only — nothing in this entry shipped as code.
- **v1.7** (2026-10-23) — ships Tier 5's second stretch goal: Comparables Analysis now fetches
  each peer ticker's SEC/Finviz data on its own worker thread instead of one at a time, bounded
  by `MAX_COMPARABLES_WORKERS` and paced against SEC's ~10 req/sec fair-access guidance by a
  shared rate limiter — no change to the table's contents, formatting, or per-ticker error
  isolation, just the speed.
- **v1.8** (2026-10-23) — adds Tier 6, a Valuation Engine (Cost of Debt / Cost of Equity /
  WACC) plan, bumped ahead of the remaining Tier 5 stretch items per the owner's priority call.
  Planning only — nothing in this entry shipped as code.
- **v1.9** (2026-10-24) — adds two Tier 6 checklist items: a standalone Short-term
  debt/borrowings line item and Finance lease liabilities, both folded directly into the Total
  debt formula so it reflects the fullest interest-bearing debt figure available, not just
  Long-term debt plus its current portion. Planning only — nothing in this entry shipped as
  code.
- **v1.10** (2026-10-24) — adds and ships Tier 7, a TTM (trailing-twelve-months) column on
  Income Statement and Cash Flow Statement tables, with derived ratios (margins) correctly
  recomputed from TTM-summed inputs rather than averaged. See `TIER7_GUIDE.md`.
- **v1.11** (2026-10-31) — adds and ships Tier 8, a Growth % (QoQ/YoY) toggle on the Trend
  chart (Single Company tab), switching between the plain $ amount/ratio line and a
  percent-change line, per the owner's own Bloomberg-style chart example. See `TIER8_GUIDE.md`.
- **v1.12** (2026-11-01) — fixes a real Tier 7 TTM derivation bug the owner caught by hand from
  MSFT's own numbers on screen: the undisclosed-Q4 subtraction (full-year total minus
  nine-month cumulative) was picking its running baseline from whatever value already sat at
  that date on screen, which is wrong whenever a company (MSFT included) ALSO tags a genuine
  discrete quarter alongside its cumulative totals for Q2/Q3 — it was grabbing that single
  quarter's value in place of the real nine-month total, overstating the derived Q4 by roughly
  2.8x ($249B shown instead of the real ~$90B). Fixed in `sec_edgar.py` so each cumulative
  chain tracks its own running total independently; two new regression tests pin it down with
  MSFT's real FY2026 revenue facts. See `TIER7_GUIDE.md`'s corrected Part 3.
- **v1.13** (2026-11-01) — fixes a second Tier 7 TTM bug, caught by the owner's own follow-up
  question: does the same FY-minus-9-month derivation apply to Shares Outstanding? No — a
  weighted average doesn't accumulate across sub-periods the way a dollar flow does, so
  subtracting cumulative totals recovers noise, not a real quarter (MSFT's real
  weighted-average-basic-shares facts derived to -1,000,000 "shares" before this fix). Added an
  `additive` flag to `LineItem` (default `True`, unaffected for every dollar-flow item) and set
  it `False` on Weighted avg. shares, basic/diluted — those two rows now correctly leave an
  undisclosed quarter blank instead of deriving garbage, and get no TTM value at all (summing a
  share count across quarters isn't a real concept). See `TIER7_GUIDE.md`'s corrected Part 3.
- **v1.14** (2026-11-01) — fixes three SEC tag-coverage gaps the owner flagged directly:
  Depreciation and amortization was blank for MSFT and GOOG (both use the plain `Depreciation`
  tag — `DepreciationDepletionAndAmortization` is entirely unused by either company — confirmed
  live against data.sec.gov: MSFT FY2026 $34.3B, GOOG FY2025 $21.1B); Maturities/sales of
  investments was blank for MSFT (real tag is
  `ProceedsFromMaturitiesPrepaymentsAndCallsOfAvailableForSaleSecurities`, $90.0B
  9-month-cumulative — GOOG's primary tag for this field is still an open gap); and Interest
  expense was blank almost everywhere for a real, dated reason — the 2024 US-GAAP XBRL taxonomy
  update split the old `InterestExpense` concept into `InterestExpenseOperating` and
  `InterestExpenseNonoperating`, and both MSFT and GOOG switched (MSFT FY2026 $3.05B, GOOG
  FY2026 Q2 $1.28B now land under the Nonoperating tag). Also audited every other
  `duration`-kind field in the codebase against the same additive-quantity question v1.13
  raised — Weighted avg. shares, basic/diluted remain the only `additive=False` fields anywhere.
  Also researched whether Finviz or TradingView could fill SEC gaps — neither is a good fit
  (TradingView has no free API at all; Finviz would mean scraping beyond this app's existing
  narrow Beta-only exception), so `coverage_check.py` stays the right first move for a real gap.
  See `TAG_COVERAGE_GUIDE.md`'s Part 1b and Part 4b.
- **v1.15** (2026-12-20) — fixes the Current portion of LTD field for ORCL: Oracle's real
  balance-sheet caption is "Notes payable and other borrowings, current" ($7,199M FY2026,
  $7,271M FY2025), tagged `NotesPayableCurrent` rather than the `LongTermDebtCurrent` this field
  already tried. Added it as a second candidate tag, listed after `LongTermDebtCurrent` so a
  company that already reports that tag is unaffected — the same background-fallback mechanism
  every other tag fix in this file uses, so the fix lands quietly in the existing field with no
  new output row. ORCL's non-current Long-term debt field remains a separate, still-open gap
  (likely a company-specific custom XBRL extension tag — none of the standard candidates return
  data for it), so ORCL's Total debt is still understated by roughly $122B (FY2026) until that's
  found. See `TAG_COVERAGE_GUIDE.md`'s Part 1c and Part 4c.
- **v1.16** (2026-12-27) — ships **Tier 6a**, the first Claude Code PR under Working Agreement
  v2, validated against live SEC data for 11 companies. Adds Short-term borrowings and Finance
  lease liabilities (current / non-current / total) line items and makes Total debt tag-aware
  (see the note under Section 1.3's derived metrics) so lease-inclusive tags (KO, T, TSLA's
  `DebtCurrent`) and one balance tagged twice (IBM) aren't double-counted. Closes the ORCL gap:
  its non-current debt is `LongTermNotesAndLoans` ($124,927M at 2026-11-30) /
  `LongTermNotesPayable` ($122,342M FY2026), so ORCL Total debt goes from ~$10B to $145.4B. KO
  (every period) and T (every quarter) showed a blank Long-term debt row before (they report
  only the combined debt-plus-leases tag); fixed. Purchases of investments now tries
  `PaymentsToAcquireMarketableSecurities` before the AFS tag — GOOGL was blank and AMZN was
  understated ~40x ($1.4B note figure vs. $54.8B cash-flow line, FY2025). GOOG's
  Maturities/sales "open gap" from v1.14 turned out to be already covered by
  `ProceedsFromSaleAndMaturityOfMarketableSecurities` (comment corrected). **Visible effect:**
  Total debt rises wherever finance leases sit outside the debt line — most dramatically MSFT,
  $35.5B → $106.5B (2026-09-30) from its $71.0B of finance leases — and Comparables EV rises with
  it. 13 new offline tests (`tests/test_total_debt.py`); 130 passing. Same PR also records the
  Working Agreement v2 and the Tier 6 plan, and restores Section 1.11's phased roadmap.
- **v1.17** (2026-12-27) — ships **Tier 6b**, the FRED connector (`fred_data.py`): the 10-year
  Treasury yield and ICE BofA corporate OAS by rating bucket, as decimals with as-of dates, via
  FRED's keyless public CSV download (deviation from the plan's "needs a FRED API key" — no key
  turned out to be needed; see Tier 6 in 1.7). Two live-data findings worth remembering:
  FRED's download firewall silently drops unfamiliar User-Agent strings (a custom
  `financial-terminal/1.0` agent was refused; the standard python-requests agent works), and
  ICE BofA series on FRED only carry ~3 years of history (FRED's licence with ICE). Live check
  2026-12-23: 10Y 5.02%; OAS AAA 47 / AA 68 / A 80 / BBB 121 / BB 208 / B 396 / CCC & lower
  1,332 bps. 9 new offline tests (`tests/test_fred_data.py`); 139 passing.
- **v1.18** (2026-12-27) — ships **Tier 6c**, Cost of Debt (`valuation.py`; details under Tier 6
  in 1.7). Live check, 12 companies: ORCL 4.6x coverage → A2/A, Kd 5.82%, MV of debt $128.7B
  vs $145.4B book; T 3.2x → A3/A-, 5.82%; IBM 6.4x → A1/A+; MSFT, GOOGL, AMZN, META, NVDA, TSLA,
  KO → AAA, 5.49% (10Y 5.02% + AAA OAS 0.47%). Schedule-priced MV tracks companies' own fair
  value disclosures: MSFT $30.3B vs its reported $29.3B; NVDA (Plan B) $28.2B vs $29.4B; GOOGL
  is the weakest match ($97.8B vs $114.9B — recent issuance makes TTM interest understate its
  current coupon). **Also fixes a real Comparables bug dating to Tier 7 (v1.10):** quarterly
  `build_statement()` results carry a TTM column, and `_ttm_sum()` summed every column — so
  Sales, EBIT, EBITDA and Earnings were doubled and every multiple halved (MSFT TTM revenue
  $692.9B instead of $346.4B; P/E now 24.3x, was showing ~12x). Smaller changes:
  `InterestExpenseDebt` added to Interest expense (META's recent quarters were blank);
  `build_statement()` now exposes per-period tag sources in `df.attrs["_sources"]`. 42 new
  offline tests (`tests/test_valuation.py`); 181 passing.
- **v1.19** (2026-12-27) — ships **Tier 6d**, completing the Valuation Engine's core: Cost of
  Equity, WACC and the **Valuation** tab (details under Tier 6 in 1.7). Live check (10Y 5.02%,
  Damodaran implied ERP 4.62% as of 2026-12-01, US tax 25%): MSFT Ke 9.96% / WACC 9.76%; ORCL
  13.52% / 10.67% (31% debt weight); IBM 8.44% / 7.71%; GOOGL 10.61% / 10.40%; AMZN 11.90% /
  11.29%; NVDA 16.06% / 15.94% (Finviz β 2.39). Finviz's raw regression betas are the weak input:
  KO and T both show β 0.23, giving T a Ke (6.08%) barely above its pre-tax Kd (5.82%) — the
  result now warns when that happens, and the tab has a beta override. 21 new offline tests
  (`tests/test_wacc.py`, including AppTest runs of the tab); 202 passing.
- **v1.20** (2026-12-27) — ships **Tier 6e**, our own company-specific beta (`beta.py`; details
  under Tier 6 in 1.7) — the owner's choice over industry betas, after confirming KO and T read
  low on every site he checks. Finding: they all agree because the raw regression really is
  low — and barely meaningful (KO 5Y monthly raw 0.26, R² 0.06, 95% range 0.01–0.52; T 0.25,
  R² 0.02). Default Blume-adjusted 5Y monthly. Live effect on Ke / WACC: KO 6.08% → 7.36% /
  5.90% → 7.06% (β 0.51); T 6.08% → 7.32% / 5.21% → 5.82% (β 0.50); MSFT 9.82% / 9.62% (β 1.04);
  NVDA 16.06% → 13.72% / 15.94% → 13.62% (β 1.88); ORCL 13.52% → 12.18% / 10.67% → 9.74%
  (β 1.55). New allowed host in the cloud environment: `query1.finance.yahoo.com`. 27 new
  offline tests (`tests/test_beta.py`); 229 passing.
- **v1.21** (2026-12-28) — **Tier 9a, "show your work"** (plan approved by the owner 2026-12-28,
  see Section 3). Records guiding principle 5 (Section 1.2). Adds **Economic Value Added**
  (Bloomberg-style: NOPAT = TTM EBIT × (1 − marginal t); invested capital = book equity + book
  Total debt incl. finance leases; ROIC, ROIC − WACC, EVA) to `valuation.py` and the Valuation
  tab. Adds `excel_export.py`: the whole Valuation calculation as an .xlsx of **live formulas**
  — named cells (`=rf+Beta*(ERP+CRP)`, `=We*Ke+Wd*Kd*(1-Tax)`), blue inputs with sources, the
  beta regression re-run by Excel (SLOPE / RSQ / LINEST), the debt maturity schedule priced year
  by year (Plan A) or the level-coupon formula (Plan B), the operating lease PV, the credit
  spread matrix, and notes. Verified by recalculating exported workbooks in LibreOffice: MSFT,
  KO, NVDA (Plan B), AAPL (no interest tagged), ORCL, T and IBM all reproduce the app's numbers
  exactly. Live: MSFT ROIC 21.2% / EVA $66.9B; NVDA 60.0% / $138.6B; AAPL 61.2% / $99.7B; KO
  14.6% / $5.9B; IBM 9.4% / $1.2B; T 6.3% / $1.2B; ORCL 8.5% / −$2.8B (ROIC below WACC).
  **Also fixes** a blank equity row for T: it never tags `StockholdersEquity`, only equity
  including noncontrolling interests — now a fallback tag, which also fills T's Debt/equity.
  New dependency `openpyxl` (the launcher installs it). The owner's Koyfin plan can't export
  estimate values, and a shared Koyfin link isn't readable here (host not allowed, JS app) —
  so 9d adds manual consensus entry. 10 new offline tests (`tests/test_excel_export.py`,
  including a LibreOffice recalculation test, skipped where LibreOffice isn't installed);
  239 passing.
- **v1.22** (2026-12-28) — **Tier 9b, Damodaran industry data** (`damodaran_industry.py`). His
  US industry averages (94 industries plus Total Market; datasets `margin`, `histgr`, `capex`,
  `fundgrEB`, `betas`, `wacc` — .xls, January 5, 2026 vintage) fetched live with a week's cache,
  file by file, falling back to a built-in snapshot (`damodaran_snapshot.INDUSTRY_ROWS`). Ticker
  → industry from his company list (`indname.xlsx`, ~8 MB, cached as a ~6,000-ticker JSON);
  other share classes resolve through SEC's CIK (GOOG → GOOGL, BRK.B → BRK.A); the tab has a
  picker to override. New **Industry comparison** table in the Valuation tab — Company / Industry
  / Total market for revenue CAGR (5y), analysts' expected revenue growth (2y/5y, industry
  level), gross / operating / EBITDA / net margin, sales-to-capital, net capex / sales, ROC,
  reinvestment rate, fundamental EBIT growth, beta, D/E, effective tax, unlevered beta, Ke, Kd,
  D/(D+E), cost of capital — with the company side computed from SEC on his definitions
  (invested capital = book equity + book debt − cash; ROC with the effective tax rate) and each
  formula named. New beta choice **Industry bottom-up**: his cash-corrected unlevered beta
  relevered at the company's market D/E (incl. operating leases), βu × (1 + (1 − t) D/E); always
  shown in the beta table, not the default (the owner prefers company-specific). Excel export
  gains an **Industry** sheet (company SEC inputs, each ratio as a formula, his figures beside
  them) and, when bottom-up is chosen, a beta cell
  `=Industry_unlevered_beta*(1+(1-Tax)*(MV_debt+Lease_PV)/E)`. Live (bottom-up vs regression
  β, WACC): MSFT 1.28 vs 1.04, 10.70% vs 9.62%; KO 0.62 vs 0.51, 7.53% vs 7.06%; NVDA 1.52 vs
  1.88, 11.95% vs 13.62%; T 0.68 vs 0.50; ORCL 1.67 vs 1.55; IBM 1.12 vs 0.86; AAPL 1.34 vs
  1.05 — recalculated in LibreOffice, all seven reproduce the app exactly. **Also fixes**
  Capital expenditures (and so Free cash flow) for NVDA and T, blank since they moved to
  `PaymentsToAcquireProductiveAssets`. New dependency `xlrd` (reads his .xls). 26 new offline
  tests (`tests/test_damodaran_industry.py`, incl. AppTest runs and a LibreOffice
  recalculation); 265 passing.
- **v1.23** (2026-12-28) — **Tier 9c, the DCF tab** (`dcf.py`): a replica of Damodaran's FCFF
  model (his "fcffsimpleginzu"). Base year = SEC TTM revenue and EBIT; ten years of revenue growth
  (year 1, a CAGR for years 2–5, then a linear step down to stable growth), operating margin
  converging linearly to a target by a chosen year, tax moving from effective to marginal over
  years 6–10, reinvestment = Δrevenue ÷ sales-to-capital (one ratio for years 1–5, another for
  6–10), cost of capital moving from the Valuation tab's WACC to a mature rate over years 6–10;
  terminal year with reinvestment = g ÷ RONIC × NOPAT; probability of failure with distress
  proceeds; bridge: − debt (the WACC's market value, incl. leases) − minority interests
  (`MinorityInterest`) + cash and short-term investments + non-operating assets − options, ÷
  shares (SEC cover-page `dei:EntityCommonStockSharesOutstanding` when current, else diluted
  weighted average). **Defaults are deliberately plain, not a story:** growth = the company's
  5-year revenue CAGR for year 1, halfway to stable growth for years 2–5; margin held at today's;
  sales-to-capital = the industry's (a company's book capital carries goodwill); stable growth =
  rf; mature cost of capital = beta-1 equity (rf + ERP) at the whole market's debt weight
  (Damodaran Total Market D/(D+E)) and the company's after-tax Kd; RONIC = that rate (no excess
  returns forever). Damodaran's industry "expected growth" averages were tried as the growth
  default and rejected — they're extreme for some industries (Telecom. Services 55% next year) —
  so they're shown as comparisons only; 9d's company consensus is the intended better default.
  Every driver sits beside Company today / Industry / Total market and its source, with a story
  box per driver group (exported to Excel). Excel export: the whole model as live formulas —
  named inputs (`g_1`, `Margin_target`, `S2C_1_5`, `WACC_stable`, `RONIC`…), the year table
  built from `IF` formulas, terminal value, and the bridge. Also fixes text that starts with "="
  (e.g. a source note) being written to Excel as a broken formula. Live check (defaults, value
  per share vs price): MSFT $348 vs $467; GOOGL $221 vs $293; KO $47 vs $94; T $13 vs $24; ORCL
  $68 vs $120; IBM $114 vs $285; AAPL $136 vs $346; NVDA $557 vs $142 (its 67% trailing CAGR
  carried forward — a default, not a forecast). That plain defaults sit below market prices for
  most names is expected: no margin expansion, no excess returns after year 10. All eight
  workbooks recalculated in LibreOffice reproduce the app's value per share exactly, with no
  formula errors. 19 new offline tests (`tests/test_dcf.py`, incl. AppTest runs, a LibreOffice
  recalculation and a perpetuity check of the engine); 284 passing.
- **v1.24** (2026-12-28) — **Tier 9d, the consensus layer** (`consensus.py`), completing Tier 9.
  Analyst estimates of financial drivers, not ratings: revenue growth next year (Rev FY+1 ÷ Rev
  FY0 − 1), the 5-year revenue CAGR ((Rev FY+5 ÷ Rev FY0)^(1/5) − 1), the implied CAGR for years
  2–5, operating margin at FY+5 (EBIT ÷ revenue), each with source, date, analyst count and the
  low/high range. FY0 is the last 10-K **from SEC**, so growth is measured from the audited base;
  estimates are lined up by fiscal year end (±4 months, so 52/53-week years like NVDA's line up;
  a gap stops the series). Sources: **Financial Modeling Prep** free plan (`stable/analyst-estimates`,
  annual, ≤10 rows per call — the plan's limit; large US companies only, e.g. MU and SMCI are
  refused, which the app says plainly); **manual entry** in the DCF tab (e.g. Koyfin's figures);
  **Finviz "EPS next 5Y"** for context. Yahoo's estimates endpoint was tried and dropped: it
  needs a login cookie from a host the environment doesn't allow. **The FMP key never touches the
  repo:** in the cloud it's a network secret on the `financial-terminal` environment, injected by
  the proxy as an `apikey` header; locally the app sends `FMP_API_KEY` from `.env` (placeholder in
  `.env.example`). **GAAP vs Street:** the Street's FY0 EBIT is compared with SEC operating income
  (KO +27%, T +7%, MSFT +1%, NVDA −3%), and when consensus drives the DCF the target margin is put
  on a GAAP basis by that gap (KO: Street 43.3% → 34.0%), both shown. In the DCF tab a checkbox
  (on when consensus loads) sets growth next year, years 2–5 growth and the target margin
  (reached at the consensus horizon) from the consensus; every source names it with its analyst
  count. Each fetch or manual entry is saved as a dated snapshot (`.cache/consensus_history/`),
  charted as estimate revisions once two exist. Excel: a **Consensus** sheet — estimates as blue
  inputs, growth / CAGR / margin / GAAP gap as named formulas (`Cons_g1`, `Cons_CAGR`,
  `Cons_g_2_5`, `Cons_margin`, `Cons_margin_GAAP`). Live (DCF value per share, plain defaults →
  consensus, vs price): MSFT $348 → $621 vs $467; KO $47 → $44 vs $94; T $13 → $31 vs $24; NVDA
  $557 → $471 vs $142; all four workbooks recalculated in LibreOffice match the app exactly. 14
  new offline tests (`tests/test_consensus.py`, incl. AppTest runs and a LibreOffice
  recalculation); 298 passing.
- **v1.25** (2026-12-28) — **Total debt incl. operating leases**, at the owner's request (Total
  debt is mainly used for valuations). Finance leases were already in Total debt (since v1.16);
  operating leases weren't. New balance-sheet line **Operating lease liabilities, total**
  (`OperatingLeaseLiability`, else current + non-current — MSFT tags the total, $27.5B, but files
  its current portion inside other current liabilities, so the split alone gives $21.7B) and a
  new derived row **Total debt incl. operating leases** = Total debt + that liability, in the
  Leverage Mode preset. Total debt itself, and everything built on it (Valuation, WACC, DCF,
  Comparables EV), is unchanged — the Valuation tab already capitalizes operating leases its own
  way (PV of the payment schedule at Kd, toggle on by default). Live (latest quarter): MSFT
  $106.5B → $133.9B; AMZN $194.8B → $295.1B; ORCL $145.4B → $187.9B; GOOGL $129.8B → $150.3B;
  AAPL $81.6B → $94.5B; T $159.6B → $178.1B. 4 new offline tests (`tests/test_total_debt.py`);
  302 passing.
- **v1.26** (2026-12-28) — **Total debt, itemized**, at the owner's request: stay consistent
  period over period and make missing data visible. Under Total debt the Single Company table
  now shows its parts as indented sub-rows (↳ Short-term borrowings, Current portion of
  long-term debt, Long-term debt non-current, Finance lease liabilities), and under Total debt
  incl. operating leases its operating lease part. Each part shows what it contributes, so the
  parts add up to the total exactly; a part reported but already inside another line (T's
  lease-inclusive tags, IBM's balance tagged twice, TSLA's `DebtCurrent`) reads "in other line".
  Totals are shaded and bold, parts grey; a part missing in a period where another period
  reports it is shaded amber with "⚠ missing", and so is the total it understates. Parts have no
  sidebar checkbox — they follow their total — and go into the CSV as "Total debt: …" rows.
  `_total_debt()` is now the sum of `debt_components()`; no total changed. Live check, 10
  companies × annual and quarterly: parts equal the total in every period. Gaps it surfaces:
  AAPL and IBM tag finance leases only at fiscal year-end, AAPL and KO operating leases too;
  META's current portion of long-term debt, and GOOGL's and KO's short-term borrowings, are
  missing in some quarters. 7 new offline tests (`tests/test_total_debt.py`, incl. an AppTest);
  309 passing.
- **v1.27** (2026-12-29) — **fixes three gaps the itemized view surfaced**, at the owner's
  request. (1) **GOOGL, a real bug since v1.16:** the IBM "one balance tagged twice" rule (2%
  tolerance) treated GOOGL's $1,000M of commercial paper and $999M of current maturities at
  2024-09-30 as one balance, understating that quarter's Total debt by $1B. The rule now applies
  only when the short-term figure comes from the broad `ShortTermBorrowings` tag (IBM's case);
  commercial paper can't hide current maturities. (2) **KO:** its balance-sheet line "Loans and
  notes payable" is `NotesAndLoansPayable` — commercial paper plus other short-term loans
  ($1,495M + $56M = $1,551M at FY2025), tagged every period, while `CommercialPaper` stopped
  after Q1 2026. Added as the second candidate tag (only KO of 20 large companies checked uses
  it), so KO's short-term borrowings fill every quarter (latest $73M; Total debt $41.5B →
  $41.6B) and include the "other" loans the v1.16 note said were dropped. (3) **META's current
  portion and GOOGL's Q1 2026 commercial paper:** genuinely zero — the companies show no such line
  that quarter. `missing_parts()` no longer flags a gap whose nearest reported values on both
  sides are zero; META still shows two flagged 2026 quarters, sitting next to its first non-zero
  current portion ($2,747M at 2026-09-30) with nothing tagged. Live check, 12 companies × annual
  and quarterly: parts equal the total everywhere; no other total changed. Remaining flags are
  real reporting patterns (leases tagged only at fiscal year-end by AAPL, META, IBM, KO, PEP,
  ORCL, JNJ). 3 new offline tests; 312 passing.
- **v1.28** (2026-12-29) — **JNJ fixes**, at the owner's request. (1) **Double count at fiscal
  year-end, since v1.16:** JNJ's "Loans and notes payable" (`ShortTermBorrowings`, $8,495M at
  FY2025) is all its current debt — its `DebtCurrent` is $8,500M — so the $2,000M of current
  maturities it also tags at year-end is already inside it. Total debt now skips the current
  portion when short-term borrowings equal total current debt; JNJ FY Total debt falls by
  $1.5–2.1B every year (FY2025 $49.9B → $47.9B = $8,495M + $39,438M). New reference line
  **Current debt, total** (`DebtCurrent`). (2) **Stray columns:** JNJ tagged $3,600M of
  commercial paper issued on 2024-05-15 and it showed up as a balance-sheet column; companies
  also tag opening balances the day after year-end when adopting a standard (IBM and MCD
  2019-01-01, TSLA 2021-01-01 / 2024-01-01, NVDA 2019-01-28). Point-in-time facts now need a
  real balance-sheet date (`_balance_sheet_dates()`: total assets or equity reported, or a
  reporting period ends — XOM tags total assets at only three recent dates, so assets alone
  wasn't enough). Removing those columns lets older real fiscal years into the annual view.
  Before/after diff of every Total debt figure, 19 companies × annual and quarterly: only JNJ's
  year-end totals change. Found along the way: **CVX's quarterly Total debt is short-term
  borrowings only** ($0.7B at 2026-09-30 vs $43.9B at FY2025) — see Section 4. 4 new offline
  tests; 316 passing.
- **v1.29** (2026-12-29) — **CVX fixed end to end**, at the owner's request. (1) **Debt:** CVX
  tags long-term debt in its 10-Qs only under company-specific extension tags, which SEC's
  companyfacts API doesn't carry, so its newest quarter showed $0.7B of short-term borrowings as
  Total debt. New `valuation_balance_sheet()`: when the newest balance sheet reports no
  long-term debt but one within the last five quarters does, valuation uses that latest complete
  balance sheet (CVX: 2025-12-31, $43.9B) for debt, cash and equity, and says so. Used by the
  Valuation tab, Comparables EV (marked †) and the industry comparison; of 25 large companies,
  only CVX falls back. (2) **Pre-tax income:** CVX (and AMZN — blank until now) tag it as
  `IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments`,
  added as a fallback (CVX Q3 2026 $13,625M reconciles to net income + tax + minority
  interests). CVX tags no operating income, so the Valuation tab's EBIT rebuild (pre-tax +
  interest) failed and the whole valuation errored. (3) **Cash:** CVX stopped tagging plain cash
  after mid-2024; cash including restricted cash
  (`CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents`) is now the last fallback —
  also fills PG's, INTC's older and XOM's blank cash. (4) **Comparables EBIT:** now uses the
  same pre-tax + interest rebuild when no operating income is tagged (CVX, XOM, IBM had blank
  EBIT / EBITDA multiples). Every change only fills blanks: before/after diffs show no reported
  value changed. Live, CVX: coverage 29.5x → AAA, Kd 5.50%, MV of debt $40.0B, Ke 8.10%, WACC
  7.71%; Comparables EV $455.7B (was ~$419.8B), EV/EBIT 11.3x vs XOM 10.8x; DCF (defaults)
  $253.40 vs price $213.21. 5 new offline tests; 321 passing.
- **v1.19.1** (2026-12-27) — the desktop launcher now pulls the latest `main` and installs any
  new requirements before starting the app, so a merged PR is one double-click away from being
  tested. No app code changed.

---

## 2. Current State: What's Built

As of 2026-12-29 (v1.29), in this repo:

- **`sec_edgar.py`** (77,598 bytes) — the data layer. `STATEMENTS` tag map covering all three
  statements per Section 1.3 above, `build_statement()` with the first-tag-wins fallback
  mechanism, `period_type` support (Annual/Quarterly), retry-with-backoff error handling,
  `field_units()` for $ millions/billions scaling, `_trend_series()`, TTM support
  (`_ttm_sum()`), the `additive` flag on `LineItem`, and all the Comparables Analysis machinery
  (`get_market_data()`, `_company_period_is_annual_only()`, `build_comparables_table()`,
  `comparables_field_formats()`, concurrent fetching bounded by `MAX_COMPARABLES_WORKERS`).
- **`app.py`** — the Streamlit GUI: `st.tabs(["Single Company", "Comparables
  Analysis", "Valuation", "DCF"])` (Valuation added v1.19, DCF v1.23), grouped sidebar checkboxes + preset selectbox, Period type radio, Dollar units
  radio, Trend chart with the Value/Growth % toggle, CSV export on both tabs.
- **`fred_data.py`** (v1.17) — the FRED data layer for the Valuation Engine: risk-free rate
  and rating-bucket credit spreads, keyless, cached, no Streamlit imports. `python fred_data.py`
  prints the current values.
- **`valuation.py`** (v1.18/v1.19) — Cost of Debt (synthetic rating, Kd build-up, Market Value
  of Debt from the SEC maturity schedule, capitalized operating leases), Cost of Equity and
  WACC. No Streamlit imports; `python valuation.py MSFT` prints the build-up.
- **`beta.py`** (v1.20) — our own regression beta from Yahoo Finance prices (raw, Blume-adjusted,
  R², standard error). No Streamlit imports; `python beta.py KO T` prints estimates.
- **`excel_export.py`** (v1.21) — the Valuation tab's calculation as an Excel workbook of live,
  named formulas (WACC, EVA, beta regression, debt schedule, leases, credit spreads).
- **`damodaran_industry.py`** (v1.22) — Damodaran's US industry averages, ticker → industry
  mapping, bottom-up beta, and the Company vs Industry comparison. No Streamlit imports;
  `python damodaran_industry.py MSFT` prints the comparison.
- **`dcf.py`** (v1.23) — Damodaran's FCFF valuation: prefilled inputs (`default_inputs`), the
  ten-year model (`run_dcf`), the bridge to value per share. No Streamlit imports;
  `python dcf.py MSFT` prints a valuation. Its Excel export is `excel_export.build_dcf_workbook`.
- **`consensus.py`** (v1.24) — analyst consensus on financial drivers (FMP free plan, manual
  entry, Finviz EPS next 5Y), lined up with SEC's last 10-K, with dated snapshots for revisions.
  No Streamlit imports; `python consensus.py MSFT` prints it.
- **`damodaran_snapshot.py`** (v1.19) — built-in fallback copies of Damodaran's implied ERP,
  country risk table and (v1.22) industry averages, used only when his site can't be reached.
- **`config.py`** (1,409 bytes) — reads SEC contact info from `.env`.
- **`coverage_check.py`** (11,227 bytes) — a proactive diagnostic tool (built as part of the
  Tag Coverage work, not a numbered Tier) for checking whether a given ticker's real SEC filing
  data actually populates every field the app expects, surfacing gaps before the owner finds them
  by hand.
- **`tests/`** — 321 tests passing, across `test_sec_edgar.py`, `test_total_debt.py`, `test_fred_data.py`, `test_valuation.py`, `test_wacc.py`, `test_beta.py`, `test_excel_export.py`, `test_damodaran_industry.py`, `test_dcf.py`, `test_consensus.py`, `test_app.py`,
  `test_app_comparables.py`, `test_comparables.py`, `test_concurrent_comparables.py`,
  `test_coverage_check.py`, `test_dollar_units.py`, `test_error_handling.py`,
  `test_growth_chart.py`, `test_period_type.py`, `test_trend_chart.py`, `test_ttm_column.py`.
- **`TAG_COVERAGE_GUIDE.md`** (25,306 bytes) — a non-Tier guide documenting every tag-coverage
  gap found and fixed so far (Parts 1/1b/1c), plus the `coverage_check.py` tool itself (Part 2)
  and a shipping-process walkthrough for each round of fixes (Parts 4/4b/4c).
- **`requirements.txt`** — `streamlit>=1.38`, `pandas>=2.2`, `requests>=2.32`,
  `python-dotenv>=1.0`, `pytest>=8.0`, `finvizfinance>=1.5`, `openpyxl>=3.1` (v1.21), `xlrd>=2.0` (v1.22).
- **`.env.example`** / **`.env`** — SEC fair-access contact info (name + email, not a secret,
  not an API key). `.env` is gitignored.
- **`.gitignore`** — excludes virtualenvs, `__pycache__`, `.cache/` (the SEC response cache),
  `.env`, editor/OS clutter, `.pytest_cache/`.
- **`Launch Financial Terminal.bat`** — a double-click launcher (v1.5), not covered by tests.
  Since v1.19.1 it updates itself before starting: `git checkout main`, `git pull --ff-only`,
  `pip install -r requirements.txt`, then `streamlit run` via the `.venv` Python (each step
  falls back to the local copy if it fails). The whole script sits in one `( … )` block so a
  pull that rewrites the .bat mid-run can't break it; `.gitattributes` pins `*.bat` to CRLF.
  The owner's desktop icon should be a *shortcut* to this file, not a copy.
- **`README.md`** (3,324 bytes) — project overview, file map, how the data layer works, how to
  extend it. Points beginners to `SETUP_GUIDE.md` first.
- Teaching guides: `SETUP_GUIDE.md`, `TIER1_GUIDE.md` through `TIER5_GUIDE.md`, `TIER7_GUIDE.md`,
  `TIER8_GUIDE.md` (no `TIER6_GUIDE.md` — Tier 6 is planning-only). See Section 6 for a full
  catalog.
- Git: a public GitHub repo, with a working branch→PR→merge habit established since Tier 1.
  Under Working Agreement v2 (Section 5), Claude Code pushes feature branches and opens PRs;
  only the owner merges.

All of the above is confirmed current as of this session (file sizes/mtimes cross-checked
against the live repo on 2026-12-26).

---

## 3. What's Left: Remaining Roadmap

In priority order (re-confirmed by the owner 2026-12-27):

1. **Tier 9 — DCF & Street alignment** (order approved by the owner 2026-12-28; one PR each):
   - [x] **9a — Show your work (v1.21):** principle 5, EVA, live-formula Excel export.
   - [x] **9b — Damodaran industry data (v1.22):** industry comparison table, bottom-up beta
     (shown, selectable, not the default), Industry sheet in the Excel export.
   - [x] **9c — DCF tab (v1.23):** a replica of Damodaran's FCFF valuation model (his "Base year and
     comparison / growth / profitability / growth-efficiency / risk story" layout): base year
     from SEC TTM, 10-year revenue / margin / reinvestment (Δrevenue ÷ sales-to-capital) path,
     cost of capital from Tier 6 gliding to a mature rate in years 6–10, terminal value with
     reinvestment = g ÷ RONIC, probability of failure, debt / cash / minority interests /
     non-operating assets / options, value per share; every input prefilled and overridable,
     story text boxes, the full year-by-year table, Excel export with live formulas.
   - [x] **9d — Consensus layer (v1.24)** (note: Damodaran's `histgr` already carries analysts'
     expected revenue growth, 2y and 5y, at the *industry* level — shown since v1.22): analyst estimates of financial drivers (not buy/sell/hold):
     revenue growth, 5-year revenue CAGR = (Rev FY+5 ÷ Rev FY0)^(1/5) − 1, operating margin at
     t+5 = EBIT FY+5 ÷ Rev FY+5, each with source, date, analyst count and low/high range.
     Sources: **manual entry** (the owner keys in Koyfin's values — Koyfin can't export them),
     Financial Modeling Prep (owner OK'd a free API key, via the credential store — confirm the
     estimates endpoint is on the free tier), Yahoo (FY0/FY+1 only), Finviz's EPS next 5Y.
     Checks: Street EBIT/EPS are usually non-GAAP vs SEC's GAAP (show both), and fiscal-year
     alignment (MU's year ends in August). Dated snapshots to chart estimate revisions.
   Other candidates after Tier 9: the Tier 6 stretch items (per-tranche coupons, purchase
   commitments), or the items below.
2. **Frontend-stack decision (Section 1.11, open question 1)** — decide before item 4's
   multipage restructure. Not blocking Tier 6, which is mostly data layer.
3. **The shared Quarterly/TTM period-mode toggle** for Comparables Analysis (Section 1.5/Tier 3
   gap) — Comparables Analysis is currently TTM-only.
4. **Remaining Tier 5 stretch items**: multipage Streamlit restructure; JSON cache → SQLite.
5. **Long-Term Vision (Section 1.11)** — Phases A–D, plus an eventual agentic/MCP layer.
6. **Investing-activities tag gaps found in v1.16's live check** (Section 4) — small, bounded,
   good `coverage_check.py` targets.

---

## 4. Known Open Gaps / Technical Debt

Keep this section honest and current — it's the "don't assume, check here first" list.

- **Total debt — residual imperfections (v1.16):** (1) a company that folds finance leases into
  its plain `LongTermDebtNoncurrent` line gets them counted twice — IBM appears to (~$1B,
  ~2%); the tag alone can't reveal it. (2) Several companies (AAPL, META, IBM) tag finance
  leases only at fiscal year-end, so their Q1–Q3 Total debt excludes leases while Q4 includes
  them — a small (~1–2%) seasonal step, not fabricated over. (3) *Resolved v1.27:* KO's short-term
  borrowings now use its "Loans and notes payable" total (`NotesAndLoansPayable`).
  (4) Ford's (F) balance-sheet debt uses company-specific tags (no standard data after 2020).
  (5) Total debt incl. operating leases (v1.25) has the same kind of quarterly gaps: KO tags
  operating leases only at fiscal year-end (its quarterly row = Total debt alone), and T tags
  only the non-current part in quarters (~$3.6B of current missing). Shown as tagged, never
  carried forward. The balance-sheet liability also differs from the Valuation tab's
  capitalized-lease PV, which discounts the 10-K payment schedule at the Cost of Debt.
  (6) Since v1.26 the table flags these gaps (amber "⚠ missing") rather than hiding them; v1.27
  fixed the GOOGL / KO / META cases it first surfaced, v1.28 JNJ's. Still open: T's 2024
  quarters lack short-term borrowings; PG's and MCD's quarters show short-term / current-portion
  gaps (not investigated).
- **CVX quarterly debt (found v1.28; valuation fixed v1.29):** Chevron's 10-Q long-term debt is
  under company-specific extension tags SEC's companyfacts API doesn't carry, so its quarterly
  Total debt in the Single Company table is short-term borrowings alone (flagged amber).
  Valuation, WACC, DCF, Comparables and the industry comparison use its latest 10-K balance sheet
  instead (`valuation_balance_sheet()`), up to a year old. A fuller fix would read each 10-Q's own
  XBRL instance for extension tags. Also: CVX's "company-reported fair value of LT debt"
  cross-check reads $0.6B — its `LongTermDebtFairValue` tag covers only part of its debt.
- **Investing-activities gaps (found v1.16, not yet fixed):** META Maturities/sales of
  investments is blank (and its FY2025 Q4 Purchases can't be derived — the annual figure and
  the 9-month cumulative sit under different tags); NVDA and ORCL have blank quarters in
  Purchases/Maturities. GOOG Maturities/sales excludes its separate ~$1.9B "other investments"
  line by design (first-tag-wins).
- **Resolved in v1.16:** ORCL non-current debt (was ~$122B understated); GOOG
  Maturities/sales (was never actually blank — stale note); Total debt under-inclusiveness.
- **Cost of Debt (v1.18) limitations:** (1) AAPL stopped tagging interest expense after FY2023,
  so it gets no coverage ratio (rated AAA by default, coupon = Kd, debt at ~book) — flagged in
  the result's notes. (2) Ford (F) rates D2/D: its consolidated EBIT is negative over the TTM and
  its debt uses custom tags (blank book debt) — a captive-finance company needs the
  financial-firm table and Ford Credit separated; not attempted. (3) Maturity and lease
  schedules only come with the 10-K, so their PV/face ratio is applied to the current balance;
  a company that issued a lot since its last 10-K (GOOGL) gets a less precise MV, and TTM
  interest understates a newly raised coupon. (4) Damodaran's small-company coverage table
  isn't used (his page lists large non-financial and financial firms). (5) Plan B's assumed
  5-year maturity is a placeholder, not researched. (6) Operating lease adjustments to EBIT
  (adding back lease expense, Damodaran-style) aren't applied to coverage.
- **Cost of Equity / WACC (v1.19) limitations:** (1) Superseded by v1.20's own regression beta
  — but beta stays the least certain input: low-correlation names (KO, T) have R² well under
  0.10, so even the Blume-adjusted value is a judgement call (the tab says so). The regression
  uses Yahoo's unofficial price endpoint, has no thin-trading corrections (e.g. Dimson lags),
  and measures every company against the S&P 500, foreign listings included. (2) ERP is Damodaran's headline implied ERP only; his
  alternative estimates (cash yield, normalized earnings…) aren't offered. (3) Country risk is
  a single country of operations, not a revenue-weighted mix. (4) His `ctryprem.html` page
  showed "Last updated: January 5, 2026" even though his home page mentions a July 1, 2026
  update — the HTML table may lag his spreadsheet.
- **Damodaran industry data (v1.22) limitations:** (1) US industries only — a non-US company is
  still compared with US averages (his regional datasets exist; not wired). (2) His figures are
  yearly (January) aggregates; the company side is TTM, so timing differs by up to a year. (3)
  Company ROC uses book debt incl. finance leases but not operating lease debt, while his
  invested capital includes lease debt — the company's sales-to-capital / ROC read slightly
  high vs his. (4) No company reinvestment rate yet (needs working-capital changes) — 9c's DCF
  will build it. (5) Companies that don't tag a pre-tax income line (ORCL tags only domestic
  and foreign pieces) get no effective tax rate, so no ROC. (6) His classification can surprise
  (GOOGL and META are "Software (Entertainment)", AMZN "Retail (General)") — the picker
  overrides it. (7) The bottom-up beta relevers his cash-corrected unlevered beta without
  re-adding the company's own cash.
- **DCF (v1.23) simplifications:** (1) No R&D capitalization or operating-lease adjustment to
  EBIT (Damodaran's ginzu offers both) — the base EBIT is reported GAAP operating income, while
  the debt deducted includes capitalized operating leases when that toggle is on. (2) No NOL
  carry-forward input. (3) Options default to 0 — the owner enters a value (Damodaran values
  employee options with Black-Scholes; not built). (4) Non-operating assets default to 0
  (cross-holdings aren't tagged consistently). (5) Default growth is the trailing 5-year CAGR,
  which overstates for hyper-growth names (NVDA) — 9d's consensus should replace it. (6) Distress
  proceeds are a % of the going-concern value, not of book capital. (7) Story boxes aren't saved
  between sessions (they go into the Excel export only).
- **Consensus (v1.24) limitations:** (1) FMP's free plan covers large US companies only
  (MU, SMCI refused) — manual entry covers the rest. (2) FMP doesn't say which brokers are in
  the average or when each estimate was made; the outer years rest on fewer analysts (T's FY+5:
  6) and can jump oddly (MSFT FY+5 +32%). (3) The GAAP adjustment scales the target margin by the
  FY0 gap — one year's gap, assumed constant. (4) Growth is measured from FY0 (the last 10-K) but
  the DCF's base year is TTM, so for a company late in its fiscal year, year 1 slightly
  overstates (MSFT: TTM revenue is already 4% above FY0). (5) Manual entry has no low/high range
  or per-year analyst counts. (6) Snapshots live in `.cache/` (local, not in git) — revisions
  build up only on the machine that runs the app. (7) Yahoo's estimates need a login cookie;
  not used.
- **No free source for genuine single-name daily CDS exists.** (Answered as a direct factual
  question this session, not a code gap, but worth keeping here since it'll likely come up
  again if credit-risk features get built.) Proprietary vendors (S&P Global/former IHS Markit,
  LSEG/Refinitiv, ICE) dominate; DTCC publishes free but quarterly, notional-only aggregate
  reports; Markit data is reachable only via WRDS with university affiliation; FRED has free
  daily index/rating-bucket OAS spreads (not per-company). The realistic free per-company proxy:
  build a bond-implied credit spread from free FINRA TRACE bond trade data minus the free FRED
  Treasury par yield curve. Not built — flagged here in case it becomes a Long-Term Vision
  feature.
- **Sandbox/tooling note, not a code gap:** Claude Code cloud sessions for this repo run in a
  personal environment named `financial-terminal` whose network allowlist includes
  `data.sec.gov`, `www.sec.gov`, `fred.stlouisfed.org`, `api.stlouisfed.org` (unused so far),
  `pages.stern.nyu.edu` (Damodaran, v1.18), `query1.finance.yahoo.com` (prices for beta, v1.20)
  and `finviz.com`, plus a network secret for `financialmodelingprep.com` (the owner's free FMP
  key, v1.24 — saved through the credential form, injected as an `apikey` header, which also
  allows the host), so live SEC, FRED, Damodaran and Yahoo checks work there. Any other host must be added to that environment first. Cloud sessions must not send the owner's real name/email to SEC — use a
  generic contact string in the User-Agent for ad-hoc checks.

---

## 5. Working Agreement v2 (approved by the owner 2026-12-27)

Replaces Section 1.10 items 3 and 5 for Claude Code work; everything else in 1.10 still holds.

1. **Scope first.** The owner approves each tier's (or sub-tier's) scope before building starts.
   Scope changes get recorded in this file before code changes; Section 3 is the live roadmap.
2. **Autonomous within approved scope.** Claude Code builds, writes offline tests, validates
   against live SEC data where the environment allows, commits, pushes a feature branch, and
   opens a PR — without stopping for step-by-step approval.
3. **The owner merges every PR.** Claude never pushes to or merges into `main`. Each merged PR is
   the owner's checkpoint.
4. **Every new function gets an offline test before "done."** The suite only grows (321 at
   v1.29).
5. **PR summaries instead of teaching guides.** Each PR states what changed, why, the visible
   effect on numbers, and what live-data checks ran. A narrated `TIERx_GUIDE.md` only when the
   owner asks for one.
6. **This file is updated in the same PR** — version history (1.12), roadmap (3), known gaps (4).
7. **Privacy and secrets.** No personal name/email in tracked files (Section 8); `.env` never
   tracked; API keys (e.g. FRED) go through the environment's credential store, never the repo
   or chat.
8. **One branch per session, per the session's instructions;** PRs target `main`.

---

## 6. Teaching Guides Catalog (historical — superseded by this file going forward)

These were written during the "learning-first" phase of the project, each walking the owner through
one tier's changes line-by-line, plus the Python/Git concepts it introduced (Section 1.8).
**Going forward, if the project moves to a fast-buildout Claude Code workflow, new guides in
this style are probably not worth writing per-tier** — this `CLAUDE.md` file's Section 1.7 and
the version history already capture *what* shipped and *why*; the teaching guides additionally
captured *how*, narrated for a Python beginner. Whether to keep producing that narration is a
process question for the owner to decide (see Section 9) — these are preserved as-is either way,
since they're useful reference even if the pace of new ones changes or stops.

| File | Size | Covers |
|---|---|---|
| `README.md` | 3,324 B | Project overview, file map, how the data layer works, extension points |
| `SETUP_GUIDE.md` | 8,460 B | VS Code setup, running the app for the first time, Git/GitHub from zero (commits straight to `main`) |
| `TIER1_GUIDE.md` | 9,206 B | Full field taxonomy + derived metrics; first guide to introduce the branch→PR→merge GitHub workflow (vs. `SETUP_GUIDE.md`'s direct-to-`main` commits) |
| `TIER2_GUIDE.md` | 8,840 B | Field toggle & preset system; a specific Streamlit state-management gotcha worth understanding, not just working around |
| `TIER3_GUIDE.md` | 12,450 B | Comparables Analysis — the comp table matching the owner's real screenshot |
| `TIER4_GUIDE.md` | 11,102 B | Annual/Quarterly toggle, clearer error messages; notes the fiscal-alignment checklist item was already satisfied by Tier 3 |
| `TIER5_GUIDE.md` | 20,751 B | Trend chart, the `.bat` launcher, and concurrent peer fetching (both Tier 5 stretch goals, one guide) |
| *(none)* | — | **Tier 6 has no guide** — it's planning-only, nothing shipped |
| `TIER7_GUIDE.md` | 13,594 B | TTM column — including corrected sections documenting the two post-ship bugs (v1.12, v1.13) |
| `TIER8_GUIDE.md` | 9,168 B | Growth % chart toggle, built per the owner's "Azure is growing faster each quarter" screenshot request |
| `TAG_COVERAGE_GUIDE.md` | 25,306 B | Not a numbered Tier — documents every SEC tag-coverage gap found after real-world testing (META/TSLA initially, then MSFT/GOOG/ORCL), the `coverage_check.py` diagnostic tool, and a shipping-process walkthrough for each round |

All guides are written in the same voice: narrated, beginner-aimed, explaining *why* a piece of
syntax works the way it does, not just what to type. If the owner wants this style preserved for
future work even under Claude Code, say so explicitly in a new session — it won't happen by
default from this file alone.

---

## 7. Repo Map

```
Financial Terminal/
├── CLAUDE.md                  <- this file (new)
├── README.md
├── SETUP_GUIDE.md
├── TIER1_GUIDE.md … TIER5_GUIDE.md, TIER7_GUIDE.md, TIER8_GUIDE.md
├── TAG_COVERAGE_GUIDE.md
├── requirements.txt
├── .env.example                 <- template; .env itself is gitignored
├── .gitignore
├── Launch Financial Terminal.bat
├── config.py                    <- reads SEC contact info from .env
├── sec_edgar.py                  <- the data layer (no Streamlit imports)
├── fred_data.py                  <- FRED rates/spreads for the Valuation Engine (v1.17)
├── valuation.py                  <- Cost of Debt (v1.18), Cost of Equity + WACC (v1.19)
├── beta.py                       <- our own regression beta from Yahoo prices (v1.20)
├── excel_export.py               <- live-formula Excel export of the Valuation tab (v1.21)
├── damodaran_industry.py         <- Damodaran industry averages + bottom-up beta (v1.22)
├── dcf.py                        <- Damodaran FCFF valuation, the DCF tab's engine (v1.23)
├── consensus.py                  <- analyst consensus: FMP, manual entry, Finviz (v1.24)
├── damodaran_snapshot.py         <- fallback copies of Damodaran's ERP / country / industry tables
├── coverage_check.py             <- tag-coverage diagnostic tool
├── app.py                         <- the Streamlit GUI
└── tests/
    ├── test_sec_edgar.py
    ├── test_app.py
    ├── test_app_comparables.py
    ├── test_comparables.py
    ├── test_concurrent_comparables.py
    ├── test_coverage_check.py
    ├── test_dollar_units.py
    ├── test_error_handling.py
    ├── test_growth_chart.py
    ├── test_period_type.py
    ├── test_trend_chart.py
    ├── test_ttm_column.py
    ├── test_total_debt.py
    ├── test_fred_data.py
    ├── test_valuation.py
    ├── test_wacc.py
    ├── test_beta.py
    ├── test_excel_export.py
    ├── test_damodaran_industry.py
    ├── test_dcf.py
    └── test_consensus.py
```

(Also present, not part of the app itself: `Financial Terminal Project Charter & Framework
(v1.13).docx` — a Word export of the Claude Docs charter from before v1.14/v1.15 shipped;
`Screenshot GUI 1.0.png`; standard `.venv/`, `.cache/`, `.git/`, `.pytest_cache/`, `__pycache__/`
directories; a `.claude/` folder containing only a `skills` symlink, auto-managed by the Claude
desktop app's device link — not something to edit by hand.)

---

## 8. Privacy: Owner Identity

The repo is public, so it deliberately carries **no personal name or email** for the owner.
The owner is referred to as "the owner" everywhere (code comments, guides, this file).

- `.env` (gitignored, local only) holds the real SEC EDGAR contact name + email that SEC's
  fair-access policy requires. It is not a secret or an API key, but it is personal.
- `.env.example` (committed) carries placeholders only (`Your Name` / `you@example.com`).
  Never put a real name or email back into it, or into any other tracked file.
- Before any push, check `git status` that `.env` isn't tracked, and grep the diff for
  personal names/emails.
- Older git commits still carry the owner's name/email in their author metadata. Rewriting
  public history to remove that is a separate, explicit decision for the owner -- don't do it
  unilaterally. Future commits from the owner's machine should use GitHub's private
  `noreply` address (GitHub Settings -> Emails -> "Keep my email addresses private").

---

## 9. Recommendation: Claude Code vs. continuing in this environment

The owner asked directly: *"What do you think about switching to Claude Code? handing the project
over."* Direct answer: **yes, recommend switching**, for two concrete reasons specific to how
this project has actually been built so far, not a generic endorsement:

1. **The device-bridge overhead this session's workflow has required is real and sizable.**
   Every code change this session (and, per the version history, likely every prior session too)
   has gone through a stage → edit-in-cloud-workspace → `SendUserFile` → commit-back-to-device →
   verify cycle, because this Cowork-style session has no direct shell access on the owner's
   machine. Claude Code runs *in* the repo on the owner's machine directly — file edits and test runs
   happen in place, with no round-trip. For a project at this stage (117 tests, 8+ shipped
   tiers, active bug-fixing against real SEC data) that overhead compounds every session.
2. **Claude Code's own `CLAUDE.md` convention is a better-fitting home for exactly the "turnkey
   blueprint" the owner asked for than a Claude Doc is.** A Claude Doc is excellent for collaborative
   editing with suggestions/comments, but it's a side artifact Claude has to explicitly fetch
   section-by-section; `CLAUDE.md` loads automatically as context the moment Claude Code opens
   this repo. That's why this file exists and is named what it's named.

**What this means for the "learning-first" principle (Section 1.2, principle 3) and the
explicit working convention that "the owner drives the terminal... code gets written and explained,
not just handed over" (Section 1.10):** these were written for the old workflow and are in real
tension with "ramp up the speed of building out the app." They don't have to be abandoned —
Claude Code can still explain what it's doing and still default to proposing a tier's design
before building it (Section 1.10's working agreement can hold regardless of tool) — but the
"the owner types every command himself" habit specifically is probably not compatible with "faster."
**This is worth the owner explicitly deciding, not assuming.** A reasonable middle path: Claude Code
moves autonomously through implementation within an approved tier's scope, but still proposes
the tier's design first and still writes clear commit messages/explanations — faster on
mechanics, same on process discipline.

**What should happen to the live Claude Docs charter** (`520a4d43-dd8d-4fb6-a0fb-3c3b090418e4`):
recommend treating it as the frozen historical record as of v1.15, and making `CLAUDE.md` the
one actively-updated document going forward. Two reasonable options, the owner's call:
- **Freeze it** — leave it exactly as-is, a clean v1.0→v1.15 decision log, and never edit it
  again. `CLAUDE.md`'s Section 1.12 already carries the full version history forward.
- **Keep it as a secondary mirror** — occasionally re-sync it from `CLAUDE.md` if the owner wants a
  nicely-formatted, commentable, shareable version outside of GitHub (e.g. to show someone the
  project's history without giving them repo access). This is extra upkeep with no clear
  payoff unless that sharing need actually comes up.

Given the owner's own stated priority (speed), **freezing it is the simpler, lower-maintenance
choice** and is the default recommendation — but it's genuinely a judgment call with no wrong
answer, so worth a one-line confirmation from the owner rather than deciding it silently.

**Outcome (2026-12-27):** the owner moved to Claude Code and approved Working Agreement v2
(Section 5). The Claude Docs charter is treated as frozen at v1.15 unless the owner says
otherwise; this file carries v1.16 onward.
