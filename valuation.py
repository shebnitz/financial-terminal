"""
valuation.py
============

Tier 6c: Cost of Debt for the Valuation Engine -- data layer only (the
Valuation tab that shows all of this arrives with 6d). Like sec_edgar.py
and fred_data.py, nothing here imports Streamlit.

What it computes, for one company:

1. **Synthetic rating** -- interest coverage (TTM EBIT / TTM interest
   expense) looked up in Aswath Damodaran's coverage -> rating table
   (fetched live from his NYU site, which he refreshes each January;
   falls back to a built-in snapshot if the site can't be reached).
2. **Pre-tax Cost of Debt** -- the charter's Credit Spread Sensitivity
   build-up: risk-free (FRED 10Y) + Country Risk Premium + the rating's
   spread. Two spreads are reported side by side: the live ICE BofA OAS
   for the rating's bucket (FRED -- the default) and Damodaran's own
   default spread for the exact notch.
3. **Market Value of Debt** -- Plan A (the owner's preference): price the
   company's actual principal maturity schedule from its latest 10-K
   (SEC's LongTermDebtMaturitiesRepaymentsOfPrincipal* tags) as a bond
   paying the company's effective coupon, discounted at the Cost of
   Debt. Plan B, only when a company doesn't tag a schedule (NVDA, for
   one): Damodaran's level-coupon approximation with an assumed maturity.
4. **Operating leases, capitalized** -- the present value of the
   company's operating lease payment schedule (SEC's
   LesseeOperatingLeaseLiabilityPaymentsDue* tags) at the Cost of Debt,
   shown next to the lease liability the company itself reports.

Units: rates and spreads are decimals (0.0502 = 5.02%); dollar figures
are plain dollars, as SEC reports them.

Try it:  python valuation.py MSFT
"""

from __future__ import annotations

import html
import os
import re
import sys
import time
from dataclasses import dataclass, field

import pandas as pd
import requests

import config
import fred_data
import sec_edgar


class ValuationError(Exception):
    """A plain-English problem building a valuation input."""


# ---------------------------------------------------------------------------
# Damodaran's synthetic rating table
# ---------------------------------------------------------------------------

DAMODARAN_RATINGS_URL = "https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datafile/ratings.html"
# He updates once a year (each January), so a week-old copy is plenty fresh
# and keeps this to ~one request a week.
_DAMODARAN_CACHE_TTL_SECONDS = 7 * 24 * 60 * 60

# (coverage greater than, coverage up to and including, rating, default spread)
RatingRow = tuple[float, float, str, float]


@dataclass(frozen=True)
class RatingsTable:
    as_of: str  # Damodaran's own "data used is as of" label, e.g. "January 2026"
    source: str  # "live" (parsed from his site) or "snapshot" (built-in fallback)
    nonfinancial: list[RatingRow]  # his "large non-financial service firms" table
    financial: list[RatingRow]  # his financial-service-firms table


# Built-in fallback: his table as published with "Data used is as of January
# 2026" (copied 2026-12-27). Only used when the live page can't be fetched or
# parsed -- the result's `source` says which one you got.
_SNAPSHOT_AS_OF = "January 2026"
_SNAPSHOT_NONFINANCIAL: list[RatingRow] = [
    (-100000, 0.199999, "D2/D", 0.1900),
    (0.2, 0.649999, "C2/C", 0.1600),
    (0.65, 0.799999, "Ca2/CC", 0.1261),
    (0.8, 1.249999, "Caa/CCC", 0.0885),
    (1.25, 1.499999, "B3/B-", 0.0509),
    (1.5, 1.749999, "B2/B", 0.0321),
    (1.75, 1.999999, "B1/B+", 0.0275),
    (2.0, 2.2499999, "Ba2/BB", 0.0184),
    (2.25, 2.49999, "Ba1/BB+", 0.0138),
    (2.5, 2.999999, "Baa2/BBB", 0.0111),
    (3.0, 4.249999, "A3/A-", 0.0089),
    (4.25, 5.499999, "A2/A", 0.0078),
    (5.5, 6.499999, "A1/A+", 0.0070),
    (6.5, 8.499999, "Aa2/AA", 0.0055),
    (8.5, 100000, "Aaa/AAA", 0.0040),
]
_SNAPSHOT_FINANCIAL: list[RatingRow] = [
    (-100000, 0.049999, "D2/D", 0.1900),
    (0.05, 0.099999, "C2/C", 0.1600),
    (0.1, 0.199999, "Ca2/CC", 0.1261),
    (0.2, 0.299999, "Caa/CCC", 0.0885),
    (0.3, 0.399999, "B3/B-", 0.0509),
    (0.4, 0.499999, "B2/B", 0.0321),
    (0.5, 0.599999, "B1/B+", 0.0275),
    (0.6, 0.749999, "Ba2/BB", 0.0184),
    (0.75, 0.899999, "Ba1/BB+", 0.0138),
    (0.9, 1.199999, "Baa2/BBB", 0.0111),
    (1.2, 1.49999, "A3/A-", 0.0089),
    (1.5, 1.99999, "A2/A", 0.0078),
    (2.0, 2.49999, "A1/A+", 0.0070),
    (2.5, 2.99999, "Aa2/AA", 0.0055),
    (3.0, 100000, "Aaa/AAA", 0.0040),
]

SNAPSHOT_RATINGS = RatingsTable(_SNAPSHOT_AS_OF, "snapshot", _SNAPSHOT_NONFINANCIAL, _SNAPSHOT_FINANCIAL)

_NUM = r"(-?\d+(?:\.\d+)?)"
_RATING = r"([A-Za-z0-9]+/[A-Za-z+\-]+)"
_PCT = r"(\d+(?:\.\d+)?)%"
# His page lays the two tables side by side, so each HTML row reads:
# low, high, rating, spread (non-financial) then low, high, rating, spread (financial).
_ROW_RE = re.compile(r"\s+".join([_NUM, _NUM, _RATING, _PCT, _NUM, _NUM, _RATING, _PCT]))


def parse_damodaran_ratings(page_html: str) -> RatingsTable:
    """Parse his ratings.html page into a RatingsTable (source "live").
    Raises ValuationError if the layout has changed enough that the
    table can't be read -- better to fall back to the snapshot than to
    guess."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", page_html))
    text = re.sub(r"\s+", " ", text)
    as_of_match = re.search(r"as of\s+([A-Z][a-z]+ \d{4})", text)
    nonfin: list[RatingRow] = []
    fin: list[RatingRow] = []
    for m in _ROW_RE.finditer(text):
        g = m.groups()
        nonfin.append((float(g[0]), float(g[1]), g[2], round(float(g[3]) / 100, 6)))
        fin.append((float(g[4]), float(g[5]), g[6], round(float(g[7]) / 100, 6)))
    if len(nonfin) < 10 or not as_of_match:
        raise ValuationError("Couldn't read Damodaran's ratings table -- the page layout may have changed.")
    return RatingsTable(as_of_match.group(1), "live", nonfin, fin)


def get_damodaran_ratings() -> RatingsTable:
    """His current coverage -> rating -> spread table: live from his site
    (cached on disk for a week), or the built-in snapshot if the site is
    unreachable or unreadable. Never raises."""
    os.makedirs(config.CACHE_DIR, exist_ok=True)
    path = os.path.join(config.CACHE_DIR, "damodaran_ratings.html")
    try:
        if os.path.exists(path) and (time.time() - os.path.getmtime(path)) < _DAMODARAN_CACHE_TTL_SECONDS:
            with open(path, "r", encoding="latin-1") as f:
                return parse_damodaran_ratings(f.read())
        resp = requests.get(DAMODARAN_RATINGS_URL, timeout=30)
        resp.raise_for_status()
        table = parse_damodaran_ratings(resp.text)  # parse BEFORE caching: never cache junk
        with open(path, "w", encoding="latin-1") as f:
            f.write(resp.text)
        return table
    except (requests.exceptions.RequestException, ValuationError, OSError, UnicodeError):
        return SNAPSHOT_RATINGS


def synthetic_rating(
    coverage: float | None, table: RatingsTable, firm_type: str = "nonfinancial"
) -> tuple[str, float]:
    """(rating, Damodaran default spread) for an interest coverage ratio.
    `coverage` None means the company has no interest expense to cover --
    rated at the top of the table, the same answer infinite coverage gets."""
    rows = table.financial if firm_type == "financial" else table.nonfinancial
    if coverage is None:
        return rows[-1][2], rows[-1][3]
    for low, high, rating, spread in rows:
        if low <= coverage <= high:
            return rating, spread
    # Off either end of his table (or in one of its hairline gaps, e.g.
    # between 0.199999 and 0.2): clamp to the nearest row.
    if coverage < rows[0][0]:
        return rows[0][2], rows[0][3]
    if coverage > rows[-1][1]:
        return rows[-1][2], rows[-1][3]
    nearest = min(rows, key=lambda r: abs(r[0] - coverage))
    return nearest[2], nearest[3]


def rating_to_oas_bucket(rating: str) -> str:
    """Map a Damodaran notch ("A3/A-", "Ba1/BB+", "Caa/CCC" ...) to the
    FRED / ICE BofA bucket it falls in ("A", "BB", "CCC & lower" ...).
    ICE publishes broad buckets only, so every notch inside a bucket gets
    the same OAS -- Damodaran's own spread keeps the notch detail."""
    sp = rating.split("/")[-1].rstrip("+-")
    if sp in ("AAA", "AA", "A", "BBB", "BB", "B"):
        return sp
    return "CCC & lower"  # CCC, CC, C, D


def credit_spread_matrix(
    risk_free: float, oas: pd.DataFrame, table: RatingsTable, country_risk_premium: float = 0.0
) -> pd.DataFrame:
    """The Credit Spread Sensitivity matrix: for every notch in his table,
    pre-tax Cost of Debt = risk-free + CRP + spread, using both the live
    OAS for its bucket and his own spread. `oas` is fred_data.credit_spreads()."""
    rows = []
    for low, high, rating, dam_spread in reversed(table.nonfinancial):  # AAA first
        bucket = rating_to_oas_bucket(rating)
        bucket_oas = oas.loc[bucket, "OAS"] if bucket in oas.index else None
        bucket_oas = None if bucket_oas is None or pd.isna(bucket_oas) else float(bucket_oas)
        rows.append(
            {
                "Rating": rating,
                "Coverage from": low,
                "Coverage to": high,
                "OAS bucket": bucket,
                "OAS": bucket_oas,
                "Cost of Debt (OAS)": None if bucket_oas is None else risk_free + country_risk_premium + bucket_oas,
                "Damodaran spread": dam_spread,
                "Cost of Debt (Damodaran)": risk_free + country_risk_premium + dam_spread,
            }
        )
    return pd.DataFrame(rows).set_index("Rating")


# ---------------------------------------------------------------------------
# Payment schedules from SEC (debt maturities, lease payments)
# ---------------------------------------------------------------------------

DEBT_MATURITY_TAGS = [
    "LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths",
    "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearTwo",
    "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearThree",
    "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFour",
    "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFive",
]
DEBT_MATURITY_AFTER_TAG = "LongTermDebtMaturitiesRepaymentsOfPrincipalAfterYearFive"
DEBT_MATURITY_TOTAL_TAG = "LongTermDebt"  # face value total, used to back out a missing "after year five"

OPERATING_LEASE_PAYMENT_TAGS = [
    "LesseeOperatingLeaseLiabilityPaymentsDueNextTwelveMonths",
    "LesseeOperatingLeaseLiabilityPaymentsDueYearTwo",
    "LesseeOperatingLeaseLiabilityPaymentsDueYearThree",
    "LesseeOperatingLeaseLiabilityPaymentsDueYearFour",
    "LesseeOperatingLeaseLiabilityPaymentsDueYearFive",
]
OPERATING_LEASE_AFTER_TAG = "LesseeOperatingLeaseLiabilityPaymentsDueAfterYearFive"
OPERATING_LEASE_TOTAL_TAG = "LesseeOperatingLeaseLiabilityPaymentsDue"
OPERATING_LEASE_LIABILITY_TAG = "OperatingLeaseLiability"

# Longest a "thereafter" lump is spread over; keeps a tiny year-1-to-5
# average from stretching a big thereafter figure over a century.
MAX_THEREAFTER_YEARS = 30


@dataclass
class PaymentSchedule:
    """Annual amounts due, year 1 first, as of `as_of` (a 10-K balance
    sheet date). `years_one_to_five` holds the five reported buckets
    (None where a company left one untagged); `thereafter` is the
    reported "after year five" lump, `thereafter_derived` True when it
    had to be backed out of a reported total instead."""

    as_of: str
    years_one_to_five: list[float | None]
    thereafter: float | None
    thereafter_derived: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def face_total(self) -> float:
        return sum(v or 0.0 for v in self.years_one_to_five) + (self.thereafter or 0.0)

    def annual_amounts(self) -> list[float]:
        """Every year's amount, year 1 first: the five buckets, then the
        thereafter lump spread evenly over as many years as it would take
        at the average year-1-to-5 pace (Damodaran's convention for
        converting operating lease commitments), at least 1 and at most
        MAX_THEREAFTER_YEARS years."""
        first_five = [v or 0.0 for v in self.years_one_to_five]
        rest = self.thereafter or 0.0
        if rest <= 0:
            return first_five
        positive = [v for v in first_five if v > 0]
        avg = sum(positive) / len(positive) if positive else 0.0
        n_years = MAX_THEREAFTER_YEARS if avg <= 0 else round(rest / avg)
        n_years = max(1, min(MAX_THEREAFTER_YEARS, n_years))
        return first_five + [rest / n_years] * n_years

    def weighted_average_maturity(self) -> float | None:
        amounts = self.annual_amounts()
        total = sum(amounts)
        if total <= 0:
            return None
        return sum((t + 1) * a for t, a in enumerate(amounts)) / total


def _annual_value_at(company_facts: dict, tag: str, end: str) -> float | None:
    """A tag's value at one balance sheet date from a 10-K, preferring
    the most recently filed copy (a restatement beats the original)."""
    entries = [
        e for e in sec_edgar._facts_for_tag(company_facts, tag)
        if e.get("end") == end and e.get("form", "").startswith("10-K")
    ]
    if not entries:
        return None
    return float(max(entries, key=lambda e: e.get("filed", ""))["val"])


def _value_at(company_facts: dict, tag: str, end: str) -> float | None:
    """A tag's value at one balance sheet date from any 10-Q or 10-K,
    preferring the most recently filed copy."""
    entries = [
        e for e in sec_edgar._facts_for_tag(company_facts, tag)
        if e.get("end") == end and e.get("form", "").startswith(("10-K", "10-Q"))
    ]
    if not entries:
        return None
    return float(max(entries, key=lambda e: e.get("filed", ""))["val"])


def payment_schedule(
    company_facts: dict, year_tags: list[str], after_tag: str, total_tag: str | None = None
) -> PaymentSchedule | None:
    """The latest 10-K payment schedule for one family of tags, or None if
    the company never tagged one. Uses the most recent 10-K balance sheet
    date where the year-one bucket was reported. If "after year five" is
    missing but a total is reported, backs it out as total − years 1-5
    (KO tags no thereafter bucket, for one)."""
    dates = {
        e["end"] for e in sec_edgar._facts_for_tag(company_facts, year_tags[0])
        if e.get("form", "").startswith("10-K") and "end" in e
    }
    if not dates:
        return None
    as_of = max(dates)
    buckets = [_annual_value_at(company_facts, tag, as_of) for tag in year_tags]
    thereafter = _annual_value_at(company_facts, after_tag, as_of)
    schedule = PaymentSchedule(as_of, buckets, thereafter)
    if any(v is None for v in buckets):
        missing = [i + 1 for i, v in enumerate(buckets) if v is None]
        schedule.notes.append(f"Year(s) {missing} not tagged; treated as zero.")
    if thereafter is None and total_tag:
        total = _annual_value_at(company_facts, total_tag, as_of)
        known = sum(v or 0.0 for v in buckets)
        if total is not None and total > known:
            schedule.thereafter = total - known
            schedule.thereafter_derived = True
            schedule.notes.append("'After year five' not tagged; backed out as total minus years 1-5.")
    return schedule


def debt_maturity_schedule(company_facts: dict) -> PaymentSchedule | None:
    return payment_schedule(company_facts, DEBT_MATURITY_TAGS, DEBT_MATURITY_AFTER_TAG, DEBT_MATURITY_TOTAL_TAG)


def operating_lease_schedule(company_facts: dict) -> PaymentSchedule | None:
    return payment_schedule(
        company_facts, OPERATING_LEASE_PAYMENT_TAGS, OPERATING_LEASE_AFTER_TAG, OPERATING_LEASE_TOTAL_TAG
    )


def present_value(amounts: list[float], rate: float) -> float:
    """PV of year-end amounts (year 1 first) at an annual rate."""
    return sum(a / (1 + rate) ** (t + 1) for t, a in enumerate(amounts))


# ---------------------------------------------------------------------------
# Market value of debt
# ---------------------------------------------------------------------------

# Plan B only (no tagged maturity schedule). A placeholder the owner can
# change -- not a researched figure.
DEFAULT_ASSUMED_MATURITY_YEARS = 5.0


def market_value_ratio_from_schedule(schedule: PaymentSchedule, coupon_rate: float, discount_rate: float) -> float | None:
    """Price the schedule as one amortizing bond: each year pays coupon on
    the balance still outstanding plus that year's principal, discounted at
    the Cost of Debt. Returns PV / face value -- the ratio is applied to
    today's book debt, since the schedule dates from the last 10-K."""
    amounts = schedule.annual_amounts()
    face = sum(amounts)
    if face <= 0:
        return None
    outstanding = face
    cash_flows = []
    for principal in amounts:
        cash_flows.append(coupon_rate * outstanding + principal)
        outstanding -= principal
    return present_value(cash_flows, discount_rate) / face


def level_coupon_market_value(book_debt: float, interest: float, rate: float, years: float) -> float:
    """Damodaran's approximation: book debt treated as one bond paying the
    year's interest expense as its coupon and maturing in `years`."""
    if rate == 0:
        return interest * years + book_debt
    annuity = (1 - (1 + rate) ** -years) / rate
    return interest * annuity + book_debt / (1 + rate) ** years


# ---------------------------------------------------------------------------
# One company, end to end
# ---------------------------------------------------------------------------

FINANCE_LEASE_LABELS = (
    "Finance lease liabilities, current",
    "Finance lease liabilities, non-current",
    "Finance lease liabilities, total",
)


def _value(df: pd.DataFrame, label: str, col) -> float | None:
    if col is None or label not in df.index:
        return None
    v = df.loc[label, col]
    return None if pd.isna(v) else float(v)


def _balance_sheet_debt(balance_df: pd.DataFrame) -> tuple[str | None, float | None, float | None]:
    """(as-of date, Total debt, debt excluding finance leases) from the
    latest balance sheet column. Debt ex-leases reruns the same tag-aware
    Total debt formula with the lease rows blanked, so a lease-inclusive
    debt tag still carries its leases (they can't be separated)."""
    if not len(balance_df.columns):
        return None, None, None
    col = balance_df.columns[0]
    total = _value(balance_df, "Total debt", col)
    row = {label: _value(balance_df, label, col) for label in balance_df.index}
    # build_statement() keeps per-period tag provenance in df.attrs.
    sources = balance_df.attrs.get(sec_edgar.SOURCES_KEY, {}).get(col, {})
    row[sec_edgar.SOURCES_KEY] = sources
    for label in FINANCE_LEASE_LABELS:
        row[label] = None
    ex_leases = sec_edgar._total_debt(row)
    return str(col), total, ex_leases


def _reported_operating_lease_liability(company_facts: dict, end: str) -> float | None:
    """The company's own operating lease liability at a date: the total tag
    if reported, else current + non-current when BOTH are (one alone is
    only part of it -- MSFT and T tag only the non-current part in
    some quarters)."""
    total = _value_at(company_facts, OPERATING_LEASE_LIABILITY_TAG, end)
    if total is not None:
        return total
    current = _value_at(company_facts, "OperatingLeaseLiabilityCurrent", end)
    noncurrent = _value_at(company_facts, "OperatingLeaseLiabilityNoncurrent", end)
    if current is not None and noncurrent is not None:
        return current + noncurrent
    return None


@dataclass
class CostOfDebt:
    ticker: str
    # Coverage and rating
    ebit_ttm: float | None
    interest_expense_ttm: float | None
    interest_coverage: float | None
    rating: str
    oas_bucket: str
    ratings_as_of: str
    ratings_source: str
    # Rate build-up
    risk_free: float
    risk_free_as_of: str
    country_risk_premium: float
    oas_spread: float | None
    oas_as_of: str | None
    damodaran_spread: float
    spread_source: str
    pre_tax_cost_of_debt: float
    # Debt
    balance_sheet_date: str | None
    book_total_debt: float | None
    book_debt_ex_leases: float | None
    finance_leases: float | None
    effective_coupon: float | None
    market_value_method: str
    weighted_average_maturity: float | None
    market_value_debt_ex_leases: float | None
    market_value_of_debt: float | None
    debt_schedule: PaymentSchedule | None
    reported_fair_value_of_debt: float | None  # company's own disclosure, for comparison
    # Operating leases
    operating_lease_liability_reported: float | None
    operating_lease_pv: float | None
    operating_lease_schedule: PaymentSchedule | None
    notes: list[str] = field(default_factory=list)

    @property
    def market_value_of_debt_with_operating_leases(self) -> float | None:
        if self.market_value_of_debt is None:
            return None
        return self.market_value_of_debt + (self.operating_lease_pv or 0.0)


def build_cost_of_debt(
    ticker: str,
    country_risk_premium: float = 0.0,
    firm_type: str = "nonfinancial",
    spread_source: str = "oas",
    assumed_maturity_years: float = DEFAULT_ASSUMED_MATURITY_YEARS,
) -> CostOfDebt:
    """Cost of Debt, Market Value of Debt and capitalized operating leases
    for one ticker. `country_risk_premium` defaults to 0 (US companies);
    6d brings Damodaran's CRP table. `spread_source` "oas" (the live ICE
    BofA bucket spread from FRED, the default) or "damodaran" (his
    notch-level default spread)."""
    if spread_source not in ("oas", "damodaran"):
        raise ValuationError("spread_source must be 'oas' or 'damodaran'.")
    if firm_type not in ("nonfinancial", "financial"):
        raise ValuationError("firm_type must be 'nonfinancial' or 'financial'.")

    ticker = ticker.strip().upper()
    cik = sec_edgar.get_cik_for_ticker(ticker)
    facts = sec_edgar.get_company_facts(cik)
    income_df = sec_edgar.build_statement(cik, "Income Statement", n_periods=4)
    balance_df = sec_edgar.build_statement(cik, "Balance Sheet", n_periods=1)
    notes: list[str] = []

    # 1. Coverage -> synthetic rating
    ebit = sec_edgar._ttm_sum(income_df, "Operating income")
    interest = sec_edgar._ttm_sum(income_df, "Interest expense")
    if interest is not None and interest <= 0:
        interest = None
    if ebit is None:
        # Some companies (IBM) never tag an operating income line; rebuild
        # EBIT as pre-tax income plus interest expense added back.
        pretax = sec_edgar._ttm_sum(income_df, "Income before taxes")
        if pretax is not None:
            ebit = pretax + (interest or 0.0)
            notes.append("No operating income tagged; EBIT = income before taxes + interest expense.")
    if interest is None:
        coverage = None
        notes.append(
            "No interest expense tagged in the trailing four quarters; rated at the top of the table "
            "and the coupon set equal to the Cost of Debt (market value ≈ book)."
        )
    elif ebit is None:
        raise ValuationError(f"{ticker}: no operating income (EBIT) found, so interest coverage can't be computed.")
    else:
        coverage = ebit / interest
    table = get_damodaran_ratings()
    if table.source == "snapshot":
        notes.append(f"Damodaran's site was unreachable; used the built-in {table.as_of} table.")
    rating, dam_spread = synthetic_rating(coverage, table, firm_type)
    bucket = rating_to_oas_bucket(rating)

    # 2. Rate build-up
    rf_as_of, rf = fred_data.risk_free_rate()
    oas_spread, oas_as_of = None, None
    try:
        oas_as_of, oas_spread = fred_data.latest_value(dict(fred_data.OAS_BY_RATING)[bucket].series_id)
    except fred_data.FredError as e:
        notes.append(f"Couldn't fetch the {bucket} OAS from FRED ({e}); used Damodaran's spread.")
    if spread_source == "oas" and oas_spread is not None:
        spread, used = oas_spread, "oas"
    else:
        spread, used = dam_spread, "damodaran"
    kd = rf + country_risk_premium + spread

    # 3. Market value of debt
    bs_date, total_debt, debt_ex_leases = _balance_sheet_debt(balance_df)
    col = balance_df.columns[0] if len(balance_df.columns) else None
    finance_leases = None
    if total_debt is not None and debt_ex_leases is not None and total_debt > debt_ex_leases:
        finance_leases = total_debt - debt_ex_leases
    # Interest expense covers finance-lease interest too, so the coupon is
    # measured against all debt including finance leases.
    coupon = interest / total_debt if interest and total_debt else None

    schedule = debt_maturity_schedule(facts)
    mv_ex, wam, method = None, None, "none"
    if debt_ex_leases:
        if schedule is not None and schedule.face_total > 0:
            ratio = market_value_ratio_from_schedule(schedule, kd if coupon is None else coupon, kd)
            if ratio is not None:
                mv_ex = ratio * debt_ex_leases
                wam = schedule.weighted_average_maturity()
                method = "maturity schedule"
                notes.extend(f"Debt schedule: {n}" for n in schedule.notes)
        if mv_ex is None:
            plan_b_interest = interest if interest else kd * debt_ex_leases
            mv_ex = level_coupon_market_value(debt_ex_leases, plan_b_interest, kd, assumed_maturity_years)
            wam = assumed_maturity_years
            method = "assumed maturity"
            notes.append(
                f"No debt maturity schedule tagged; assumed {assumed_maturity_years:g}-year maturity (Plan B)."
            )
    # Finance leases are already carried at a discounted value under ASC 842,
    # so they're added at book.
    mv_debt = None if mv_ex is None else mv_ex + (finance_leases or 0.0)

    # Cross-check: the fair value of long-term debt the company itself
    # discloses (ASC 820), when it tags one at the latest balance sheet date.
    reported_fv = _value_at(facts, "LongTermDebtFairValue", bs_date) if bs_date else None

    # 4. Operating leases, capitalized at the Cost of Debt
    # The payment schedule comes from the last 10-K, so (like debt) the
    # PV / reported-liability ratio at that date is applied to today's
    # reported liability -- leases can grow a lot within a year (NVDA's
    # went from $2.9B to $6.3B).
    lease_schedule = operating_lease_schedule(facts)
    lease_reported = _reported_operating_lease_liability(facts, bs_date) if bs_date else None
    lease_pv = None
    if lease_schedule:
        pv_then = present_value(lease_schedule.annual_amounts(), kd)
        liability_then = _reported_operating_lease_liability(facts, lease_schedule.as_of)
        if lease_reported and liability_then:
            lease_pv = pv_then / liability_then * lease_reported
        else:
            lease_pv = pv_then
            if liability_then:
                lease_reported = liability_then
            notes.append(
                f"Operating leases as of the {lease_schedule.as_of} 10-K (no current lease liability tagged)."
            )

    return CostOfDebt(
        ticker=ticker,
        ebit_ttm=ebit,
        interest_expense_ttm=interest,
        interest_coverage=coverage,
        rating=rating,
        oas_bucket=bucket,
        ratings_as_of=table.as_of,
        ratings_source=table.source,
        risk_free=rf,
        risk_free_as_of=rf_as_of,
        country_risk_premium=country_risk_premium,
        oas_spread=oas_spread,
        oas_as_of=oas_as_of,
        damodaran_spread=dam_spread,
        spread_source=used,
        pre_tax_cost_of_debt=kd,
        balance_sheet_date=bs_date,
        book_total_debt=total_debt,
        book_debt_ex_leases=debt_ex_leases,
        finance_leases=finance_leases,
        effective_coupon=coupon,
        market_value_method=method,
        weighted_average_maturity=wam,
        market_value_debt_ex_leases=mv_ex,
        market_value_of_debt=mv_debt,
        debt_schedule=schedule,
        reported_fair_value_of_debt=reported_fv,
        operating_lease_liability_reported=lease_reported,
        operating_lease_pv=lease_pv,
        operating_lease_schedule=lease_schedule,
        notes=notes,
    )


def _fmt_b(v: float | None) -> str:
    return "n/a" if v is None else f"${v / 1e9:,.1f}B"


if __name__ == "__main__":
    for tk in sys.argv[1:] or ["MSFT"]:
        try:
            r = build_cost_of_debt(tk)
        except (ValuationError, sec_edgar.SecEdgarError, fred_data.FredError) as e:
            print(f"\n{tk}: {e}")
            continue
        cov = "n/a (no interest)" if r.interest_coverage is None else f"{r.interest_coverage:.1f}x"
        print(f"\n{r.ticker}  coverage {cov} -> {r.rating} ({r.oas_bucket} bucket; table {r.ratings_as_of}, {r.ratings_source})")
        oas = "n/a" if r.oas_spread is None else f"{r.oas_spread:.2%}"
        print(f"  Kd = rf {r.risk_free:.2%} + CRP {r.country_risk_premium:.2%} + spread "
              f"[{r.spread_source}] -> {r.pre_tax_cost_of_debt:.2%}   (OAS {oas}, Damodaran {r.damodaran_spread:.2%})")
        print(f"  Book debt {_fmt_b(r.book_total_debt)} (ex-leases {_fmt_b(r.book_debt_ex_leases)}, "
              f"finance leases {_fmt_b(r.finance_leases)}) at {r.balance_sheet_date}")
        wam = "n/a" if r.weighted_average_maturity is None else f"{r.weighted_average_maturity:.1f}y"
        coupon = "n/a" if r.effective_coupon is None else f"{r.effective_coupon:.2%}"
        print(f"  MV of debt {_fmt_b(r.market_value_of_debt)} via {r.market_value_method} "
              f"(WAM {wam}, coupon {coupon})")
        if r.reported_fair_value_of_debt is not None:
            mine = None if r.market_value_debt_ex_leases is None else _fmt_b(r.market_value_debt_ex_leases)
            print(f"  Cross-check: company-reported fair value of LT debt {_fmt_b(r.reported_fair_value_of_debt)}"
                  f" vs this MV ex-leases {mine}")
        print(f"  Operating leases: reported {_fmt_b(r.operating_lease_liability_reported)}, "
              f"PV at Kd {_fmt_b(r.operating_lease_pv)}")
        for n in r.notes:
            print(f"  note: {n}")
