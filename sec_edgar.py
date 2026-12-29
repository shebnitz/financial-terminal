"""
sec_edgar.py
============
This module knows how to talk to SEC EDGAR and turn its raw XBRL data
into clean pandas tables (a "DataFrame") for a balance sheet, income
statement, or cash flow statement.

It has no GUI code in it at all -- app.py (the Streamlit app) is the
only file that imports this one and displays anything. Keeping "get the
data" separate from "show the data" is a habit worth building early:
it means you can test this file on its own (see the bottom of this
file), and swap the GUI for something else later without touching any
of the data logic.

SEC EDGAR basics, in case you're new to it (most people are):
- Every public company has a CIK (Central Index Key), a stable ID number
  SEC assigns them -- separate from its stock ticker.
- The "company facts" API returns, for one company, every number it has
  ever reported to SEC, tagged with a standardized accounting concept
  name (e.g. "Assets", "NetIncomeLoss") from a taxonomy called US-GAAP.
- We don't have to guess these tag names: they come from the official
  XBRL taxonomy that every US public company's filings use, which is
  exactly why this works the same way for META, AAPL, or any other
  ticker.
- None of this needs an API key. It's free and open. The only rule is
  that we identify ourselves via a User-Agent header (see config.py).

One thing SEC EDGAR does NOT have: live market data. A company's filed
financial statements say nothing about what its stock is trading at
right now, so the Comparables Analysis section near the bottom of this
file (see build_comparables_table()) pulls Price / Market Cap / Beta /
P-B / P-S from Finviz instead, via the free `finvizfinance` package --
an unofficial library that reads finviz.com's own quote pages, not a
documented API. That's a real trade-off worth knowing: unlike SEC's
API, Finviz doesn't publish a stable contract, so a page redesign on
their end can break this at any time with no warning. Charter Section 5
covers this decision.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import threading
import time
from dataclasses import dataclass
from typing import Callable

import pandas as pd
import requests
import finvizfinance.quote as _finviz_quote_module
from finvizfinance.quote import finvizfinance as _FinvizQuote
from finvizfinance.util import number_convert as _finviz_number_convert

import config

# --- Patch a real bug in finvizfinance 1.5.0's own number_convert() ---
# As of late Sept 2026, finviz.com started returning some fundament
# fields as whitespace-only text (e.g. a non-breaking space) instead
# of an actual value or a "-" placeholder. finvizfinance's own
# number_convert() only special-cases a TRULY empty string or a literal
# "-" (checked BEFORE it strips whitespace), so a whitespace-only value
# slips past that check, gets stripped down to "", and then a bare
# `num[-1]` blows up with "IndexError: string index out of range" --
# an error that isn't even caught by finvizfinance's own `except
# ValueError`, so it propagates all the way up and (via our own broad
# except in get_market_data() below) shows up as "Couldn't get Finviz
# market data for '<TICKER>': string index out of range" for every
# single ticker, every time -- exactly the kind of "Finviz redesigned
# their page and broke this overnight" failure the module docstring
# above warns about.
#
# There's no reasonable upstream fix to wait on, so we patch it
# ourselves: a safe wrapper that treats a whitespace-only (or "-")
# value as "no data" (None) instead of crashing, then defers to
# finvizfinance's real logic for everything else. quote.py did
# `from finvizfinance.util import number_convert`, which copies the
# NAME into quote.py's own module namespace -- so patching
# finvizfinance.util.number_convert alone wouldn't affect the copy
# quote.py already looked up. We have to reassign the name where
# quote.py actually reads it from: finvizfinance.quote.number_convert.


def _safe_finviz_number_convert(num: str) -> float | None:
    if num is None:
        return None
    stripped = num.strip()
    if not stripped or stripped == "-":
        return None
    return _finviz_number_convert(stripped)


_finviz_quote_module.number_convert = _safe_finviz_number_convert

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL_TMPL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:0>10}.json"

HEADERS = {"User-Agent": config.USER_AGENT}

MAX_COMPARABLES_TICKERS = 10

# Tier 5: how many tickers' worth of _fetch_comparable_row() calls
# build_comparables_table() lets run at once on their own worker
# threads. Kept modest on purpose -- _throttle_http_request() above
# already enforces the real SEC-wide rate limit no matter how many
# workers there are, so this cap isn't about SEC's rules so much as
# about not spinning up more idle threads (each one just waiting its
# turn on that shared lock) than a 10-ticker run could ever use.
MAX_COMPARABLES_WORKERS = 4


class SecEdgarError(Exception):
    """Raised when we can't get a clean answer back from SEC EDGAR."""


class MarketDataError(Exception):
    """Raised when we can't get a clean answer back from Finviz -- kept
    as its own exception type (rather than reusing SecEdgarError) so
    build_comparables_table() can tell "SEC has no data for this
    ticker" apart from "Finviz has no market data for this ticker,"
    which are different problems with different likely fixes."""


# ---------------------------------------------------------------------------
# Low-level plumbing: cached HTTP GETs
# ---------------------------------------------------------------------------

def _cache_path(key: str) -> str:
    os.makedirs(config.CACHE_DIR, exist_ok=True)
    safe_key = key.replace("/", "_").replace(":", "_")
    return os.path.join(config.CACHE_DIR, f"{safe_key}.json")


# Tier 4 (Polish & Robustness): retry a transient failure -- a network
# hiccup, SEC's own servers briefly struggling (5xx), or SEC asking us
# to slow down (429) -- instead of either crashing the whole app with a
# raw requests exception, or giving up on the very first blip. Three
# tries total, waiting longer between each (2s, then 4s): enough to
# ride out a momentary problem without making a real outage feel like
# the app hung.
_MAX_HTTP_ATTEMPTS = 3
_BACKOFF_BASE_SECONDS = 2.0

# Tier 5: build_comparables_table() now fires off several tickers'
# worth of SEC/Finviz calls at once on their own worker threads (see
# MAX_COMPARABLES_WORKERS and _fetch_comparable_row below), instead of
# one ticker at a time. That's great for speed, but SEC's fair-access
# guidance still asks for no more than ~10 requests/second *total* --
# a rule about the actual request rate hitting their servers, not
# about how many of OUR threads are involved. So every actual outbound
# request (never a cache hit -- see _get_json) passes through this one
# shared gate first. A single lock shared by every thread enforces one
# minimum gap between requests regardless of which thread is making
# them; a per-thread limiter would only cap each thread's own rate and
# let the combined total climb right past SEC's guidance the moment a
# second worker joined in.
_HTTP_RATE_LOCK = threading.Lock()
_last_http_request_at = 0.0  # time.monotonic() of the most recent real request
_MIN_SECONDS_BETWEEN_HTTP_REQUESTS = 0.15  # ~6-7 req/sec -- comfortable headroom under SEC's ~10 req/sec


def _throttle_http_request() -> None:
    """Block the calling thread just long enough to keep this module's
    TOTAL outbound request rate (across every worker thread) under
    SEC's fair-access guidance. Called right before every real
    requests.get() in _get_json -- never on a cache hit, since a cache
    hit makes no request at all and costs SEC nothing."""
    global _last_http_request_at
    with _HTTP_RATE_LOCK:
        wait = _MIN_SECONDS_BETWEEN_HTTP_REQUESTS - (time.monotonic() - _last_http_request_at)
        if wait > 0:
            time.sleep(wait)
        _last_http_request_at = time.monotonic()


def _get_json(url: str, cache_key: str) -> dict:
    """GET a URL as JSON, using an on-disk cache so repeated Streamlit
    reruns don't hammer SEC's servers (and so the app feels instant on
    the second load). Retries a transient failure (network error, SEC
    5xx, SEC 429 rate-limiting) with backoff before giving up -- see
    _MAX_HTTP_ATTEMPTS above -- and every failure that reaches the
    caller is a plain-English SecEdgarError, never a raw requests
    exception."""
    path = _cache_path(cache_key)

    if os.path.exists(path) and (time.time() - os.path.getmtime(path)) < config.CACHE_TTL_SECONDS:
        with open(path, "r") as f:
            return json.load(f)

    if config.EDGAR_CONTACT_EMAIL == "you@example.com":
        raise SecEdgarError(
            "You still have the placeholder contact info in config.py (or .env). "
            "SEC requires a real name and email in the User-Agent header -- "
            "open config.py (or your .env file) and fill in your own details."
        )

    last_error: str = ""
    for attempt in range(_MAX_HTTP_ATTEMPTS):
        is_last_attempt = attempt == _MAX_HTTP_ATTEMPTS - 1

        try:
            _throttle_http_request()
            resp = requests.get(url, headers=HEADERS, timeout=15)
        except requests.exceptions.RequestException as e:
            # No connection, DNS failure, timeout, ... -- not something
            # a different ticker or a code fix can help with, and not
            # something a different status code check below can catch
            # either (there was no response at all). Retry like any
            # other transient failure.
            last_error = str(e)
            if not is_last_attempt:
                time.sleep(_BACKOFF_BASE_SECONDS * (2**attempt))
                continue
            raise SecEdgarError(
                f"Couldn't reach SEC EDGAR after {_MAX_HTTP_ATTEMPTS} attempts -- this usually "
                f"means a network problem on this machine, or SEC's own site being down. "
                f"Last error: {last_error}. Try again in a moment."
            ) from e

        if resp.status_code == 404:
            raise SecEdgarError(f"SEC EDGAR returned 404 for {url}. Double check the ticker/CIK.")
        if resp.status_code == 403:
            raise SecEdgarError(
                "SEC EDGAR returned 403 (forbidden). This almost always means the "
                "User-Agent header was rejected -- check EDGAR_CONTACT_EMAIL in "
                "config.py / .env."
            )
        if resp.status_code == 429:
            # SEC's fair-access guidance asks for no more than ~10
            # requests/second; the disk cache normally keeps this app
            # well under that, but a burst of brand-new lookups (e.g. a
            # fresh 10-ticker Comparables Analysis run) could still trip
            # it. Respect a Retry-After header if SEC sends one, since
            # that's SEC telling us exactly how long to wait.
            if not is_last_attempt:
                retry_after = resp.headers.get("Retry-After")
                delay = float(retry_after) if retry_after else _BACKOFF_BASE_SECONDS * (2**attempt)
                time.sleep(delay)
                continue
            raise SecEdgarError(
                f"SEC EDGAR is rate-limiting this app (HTTP 429), even after "
                f"{_MAX_HTTP_ATTEMPTS} attempts with backoff. SEC asks for no more than "
                f"~10 requests/second -- wait a minute and try again."
            )
        if resp.status_code >= 500:
            # A server-side problem at SEC, not something a retry of
            # THIS app's own logic would fix -- but a genuinely
            # transient 5xx (SEC deploying, briefly overloaded) often
            # clears up within a few seconds.
            last_error = f"HTTP {resp.status_code}"
            if not is_last_attempt:
                time.sleep(_BACKOFF_BASE_SECONDS * (2**attempt))
                continue
            raise SecEdgarError(
                f"SEC EDGAR returned a server error (HTTP {resp.status_code}) after "
                f"{_MAX_HTTP_ATTEMPTS} attempts -- this means SEC's own systems are having "
                f"trouble, not a bug in this app. Try again shortly."
            )
        resp.raise_for_status()  # anything else unexpected -- surfaces as a normal requests error

        data = resp.json()
        with open(path, "w") as f:
            json.dump(data, f)
        return data

    # Unreachable in practice (every branch above either returns or
    # raises), but keeps this function's return type honest.
    raise SecEdgarError(f"Couldn't reach SEC EDGAR: {last_error}")


# ---------------------------------------------------------------------------
# Ticker -> CIK lookup
# ---------------------------------------------------------------------------

def get_cik_for_ticker(ticker: str) -> str:
    """Look up a company's 10-digit, zero-padded CIK from its ticker
    symbol, e.g. 'META' -> '0001326801'."""
    ticker = ticker.strip().upper()
    data = _get_json(TICKERS_URL, cache_key="company_tickers")

    for row in data.values():
        if row["ticker"] == ticker:
            return f"{row['cik_str']:010d}"

    raise SecEdgarError(f"Couldn't find ticker '{ticker}' in SEC's company list. Check the spelling.")


# ---------------------------------------------------------------------------
# Company facts (all XBRL data SEC has for one company)
# ---------------------------------------------------------------------------

def get_company_facts(cik: str) -> dict:
    """Download (or load from cache) the full XBRL 'company facts' blob
    for one company. This can be a few MB for a large company -- it's
    every number they've ever reported, for every tag."""
    url = FACTS_URL_TMPL.format(cik=int(cik))
    return _get_json(url, cache_key=f"facts_{cik}")


# ---------------------------------------------------------------------------
# Statement line-item definitions
# ---------------------------------------------------------------------------
# Companies don't all use the exact same XBRL tag for the same line item
# -- and the SAME company can even switch tags partway through its
# filing history (Meta tagged revenue as "Revenues" through 2018, then
# switched to "RevenueFromContractWithCustomerExcludingAssessedTax").
# For each line item we list candidate tags in priority order; for any
# given period end, the highest-priority tag that actually reported
# that period wins, and a lower-priority tag only fills in period ends
# no earlier tag covered. See the merge loop in build_statement().
#
# "instant" tags are balance-sheet-style: a snapshot at one date.
# "duration" tags are income/cash-flow-style: a total over a period
# (e.g. the quarter from 2026-04-01 to 2026-06-30).
#
# `category` groups fields under a subheading in the app's sidebar
# (Tier 2) -- it doesn't affect the data at all, purely display
# organization, e.g. so the Balance Sheet's checkboxes are grouped into
# Assets / Liabilities / Equity instead of one long flat list.

@dataclass
class LineItem:
    label: str
    tags: list[str]
    kind: str  # "instant" or "duration"
    unit: str = "USD"  # most tags report in USD, but EPS is "USD/shares"
    # and share counts are "shares" -- SEC files each fact under a unit
    # key matching what it actually measures.
    fallback: Callable[[dict[str, float | None]], float | None] | None = None
    # Some companies just don't report every line item as its own XBRL
    # tag (some don't break out Gross profit at all). When every
    # candidate tag comes up empty for a period, `fallback` -- if set --
    # gets a chance to compute the value from OTHER line items already
    # known for that same period (e.g. Total revenue - Cost of revenue),
    # the same way a DerivedMetric formula works below. Unlike a
    # DerivedMetric, a fallback fills gaps in a REAL line item -- it
    # only runs where the tags found nothing, never overriding an
    # actually-reported value.
    category: str = "Other"
    sign: float = 1.0
    # A handful of cash-flow "IncreaseDecreaseInX" tags for ASSET
    # accounts (receivables, prepaid expenses, other assets) are filed
    # under GAAP's XBRL rules as "the asset balance increased by $Y"
    # (positive Y) -- which is the OPPOSITE sign from how it's printed
    # in the actual cash flow statement, where an asset increase is a
    # USE of cash shown as a negative. Verified directly against Meta's
    # own filed data: "IncreaseDecreaseInPrepaidDeferredExpenseAndOtherAssets"
    # reports +3,230M for H1 2026, but the printed statement shows
    # (3,230). Liability-side tags (AP, accrued liabilities) don't have
    # this quirk -- their raw value already matches what's printed.
    # `sign=-1` flips an asset-side tag's value so what this app shows
    # matches what's actually on the filing.
    additive: bool = True
    # True for almost every "duration" line item: a dollar flow (revenue,
    # expenses, cash flows) genuinely ADDS UP across sub-periods -- four
    # quarters sum to a fiscal year, and a missing discrete quarter can
    # be recovered by subtracting one cumulative total from the next.
    # A weighted-average SHARE COUNT does not work this way: MSFT's own
    # weighted average basic shares for Q1/Q2/Q3/FY are all roughly
    # 7.43 BILLION regardless of period length (it's an average, not a
    # running total), so "FY minus 9-month cumulative" doesn't recover
    # a real Q4 figure -- it recovers garbage (verified against MSFT's
    # real FY2026 data: -1,000,000 "shares"). `additive=False` tells
    # both _quarterly_points() (skip the cumulative-chain derivation
    # entirely for this item -- leave an undisclosed Q4 blank rather
    # than subtract) and build_statement()'s TTM pass (skip summing
    # four quarters into a "TTM share count", which isn't a real
    # concept the way TTM revenue is) to treat this line item
    # differently. EPS stays additive=True on purpose: summing four
    # quarters' EPS into a TTM figure, and deriving an undisclosed
    # quarter's EPS by subtracting cumulative EPS totals, are both
    # standard, widely-used approximations in real financial data (the
    # same ones Bloomberg/FactSet-style TTM EPS and "implied Q4 EPS"
    # use) -- not the same hazard as a raw share count.


STATEMENTS: dict[str, list[LineItem]] = {
    "Balance Sheet": [
        LineItem(
            "Cash and cash equivalents",
            # v1.29: last resort, cash INCLUDING restricted cash (the figure the
            # cash flow statement ends on) -- CVX stopped tagging plain cash
            # after mid-2024 ($7,285M at FY2025 under this tag). Slightly
            # overstates cash by any restricted amount.
            ["CashAndCashEquivalentsAtCarryingValue", "Cash", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
            "instant",
            category="Assets",
        ),
        LineItem(
            "Short-term investments",
            ["ShortTermInvestments", "MarketableSecuritiesCurrent"],
            "instant",
            category="Assets",
        ),
        LineItem("Accounts receivable, net", ["AccountsReceivableNetCurrent"], "instant", category="Assets"),
        LineItem("Inventory", ["InventoryNet"], "instant", category="Assets"),
        LineItem(
            "Prepaid expenses & other current assets",
            ["PrepaidExpenseAndOtherAssetsCurrent"],
            "instant",
            category="Assets",
        ),
        LineItem("Total current assets", ["AssetsCurrent"], "instant", category="Assets"),
        LineItem(
            "Property and equipment, net",
            [
                "PropertyPlantAndEquipmentNet",
                # Meta stopped using the plain tag after Q3 2020 in
                # favor of this longer one (which folds in finance
                # lease right-of-use assets) -- verified against Meta's
                # own filed data, where this second tag's value exactly
                # matches the "Property and equipment, net" line for
                # every period from 2021 through Q1 2026. Tesla, by
                # contrast, reports its CURRENT quarter under this same
                # longer tag, so this fixes both companies, even though
                # neither uses the plain tag anymore for recent periods.
                "PropertyPlantAndEquipmentAndFinanceLeaseRightOfUseAssetAfterAccumulatedDepreciationAndAmortization",
            ],
            "instant",
            category="Assets",
        ),
        LineItem(
            "Operating lease right-of-use assets",
            ["OperatingLeaseRightOfUseAsset"],
            "instant",
            category="Assets",
        ),
        LineItem("Goodwill", ["Goodwill"], "instant", category="Assets"),
        LineItem(
            "Intangible assets, net", ["FiniteLivedIntangibleAssetsNet"], "instant", category="Assets"
        ),
        LineItem("Long-term investments", ["LongTermInvestments"], "instant", category="Assets"),
        LineItem(
            "Deferred tax assets", ["DeferredTaxAssetsNetNoncurrent"], "instant", category="Assets"
        ),
        LineItem("Other non-current assets", ["OtherAssetsNoncurrent"], "instant", category="Assets"),
        LineItem("Total assets", ["Assets"], "instant", category="Assets"),
        LineItem("Accounts payable", ["AccountsPayableCurrent"], "instant", category="Liabilities"),
        LineItem(
            "Accrued and other current liabilities",
            ["AccruedLiabilitiesCurrent"],
            "instant",
            category="Liabilities",
        ),
        LineItem(
            "Operating lease liabilities, current",
            ["OperatingLeaseLiabilityCurrent"],
            "instant",
            category="Liabilities",
        ),
        LineItem(
            # Tier 6a (v1.16): commercial paper, revolver draws and other
            # short-term notes -- debt that was NEVER long-term, so it isn't
            # in "Long-term debt, current portion" either. GOOGL and AAPL
            # report it as CommercialPaper, AMZN/IBM as ShortTermBorrowings.
            # Folded into Total debt (see _total_debt below).
            "Short-term borrowings",
            # NotesAndLoansPayable (v1.27): KO's balance-sheet caption "Loans and
            # notes payable" -- commercial paper plus other short-term loans
            # ($1,495M + $56M = $1,551M at FY2025), tagged every period, while
            # CommercialPaper stopped after Q1 2026. Of 20 large companies
            # checked, only KO uses it.
            ["ShortTermBorrowings", "NotesAndLoansPayable", "CommercialPaper", "OtherShortTermBorrowings"],
            "instant",
            category="Liabilities",
        ),
        LineItem(
            "Long-term debt, current portion",
            [
                "LongTermDebtCurrent",
                # Fallback for companies that don't use the LongTermDebtCurrent
                # tag at all -- ORCL is the confirmed case: its real balance-sheet
                # line is "Notes payable and other borrowings, current" ($7,199M
                # FY2026, $7,271M FY2025), tagged NotesPayableCurrent, not
                # LongTermDebtCurrent. Listed second on purpose, so a company that
                # already reports LongTermDebtCurrent is completely unaffected --
                # this only fills in a quarter/year LongTermDebtCurrent leaves
                # blank, exactly like every other fallback tag in this file.
                "NotesPayableCurrent",
                # Tier 6a (v1.16): KO tags its current debt only as
                # LongTermDebtAndCapitalLeaseObligationsCurrent ($4,923M,
                # Q3 2026), and T/TSLA only as DebtCurrent. Both are
                # "lease-inclusive" and DebtCurrent also includes short-term
                # borrowings -- see LEASE_INCLUSIVE_DEBT_TAGS / _total_debt.
                "LongTermDebtAndCapitalLeaseObligationsCurrent",
                "DebtCurrent",
            ],
            "instant",
            category="Liabilities",
        ),
        LineItem(
            # v1.28: ALL current debt in one figure (short-term borrowings +
            # current maturities), when a company tags it. Shown for
            # reference; Total debt uses it only to spot a short-term line
            # that already contains the current maturities (JNJ).
            "Current debt, total",
            ["DebtCurrent"],
            "instant",
            category="Liabilities",
        ),
        LineItem("Total current liabilities", ["LiabilitiesCurrent"], "instant", category="Liabilities"),
        LineItem(
            "Long-term debt",
            [
                "LongTermDebtNoncurrent",
                # Tier 6a (v1.16): KO and T report non-current debt ONLY as
                # this combined debt-plus-finance-leases tag (KO $36,623M,
                # T $150,144M, Q3 2026) -- before this, both showed a blank
                # Long-term debt row. Listed ahead of LongTermDebt on purpose:
                # T's annual LongTermDebt fact is the TOTAL incl. the current
                # portion, which would double-count the current slice.
                "LongTermDebtAndCapitalLeaseObligations",
                # ORCL's real non-current debt tags (closes the v1.15 open
                # gap): LongTermNotesAndLoans has every quarter ($124,927M at
                # 2026-11-30); LongTermNotesPayable only fiscal year-ends
                # ($122,342M FY2026 -- the exact figure v1.15 said was missing).
                "LongTermNotesAndLoans",
                "LongTermNotesPayable",
                # Last resort. Semantically this US-GAAP concept is total
                # long-term debt INCLUDING the current portion, but some
                # companies (TSLA: $7,956M) use it for just the non-current line.
                "LongTermDebt",
            ],
            "instant",
            category="Liabilities",
        ),
        LineItem(
            "Operating lease liabilities, non-current",
            ["OperatingLeaseLiabilityNoncurrent"],
            "instant",
            category="Liabilities",
        ),
        LineItem(
            # v1.25: the balance-sheet operating lease liability, for "Total
            # debt incl. operating leases". The total tag comes first: MSFT
            # tags it ($27,5xxM at 2026-09-30) but files its current portion
            # inside other current liabilities, so current + non-current
            # alone ($21.7B) would understate it.
            "Operating lease liabilities, total",
            ["OperatingLeaseLiability"],
            "instant",
            fallback=lambda r: _safe_add(
                r.get("Operating lease liabilities, current"), r.get("Operating lease liabilities, non-current")
            ),
            category="Liabilities",
        ),
        # Tier 6a (v1.16): finance leases are already interest-bearing,
        # on-balance-sheet debt under their own accounting treatment, so they
        # belong in Total debt (charter v1.9). Most companies put them inside
        # "accrued" / "other long-term liabilities" rather than the debt line
        # (MSFT: $70,973M at 2026-09-30, versus $35,481M of notes).
        LineItem(
            "Finance lease liabilities, current",
            ["FinanceLeaseLiabilityCurrent"],
            "instant",
            category="Liabilities",
        ),
        LineItem(
            "Finance lease liabilities, non-current",
            ["FinanceLeaseLiabilityNoncurrent"],
            "instant",
            category="Liabilities",
        ),
        LineItem(
            # MSFT reports only this total, never the current/non-current
            # split, so the split rows above can't be the only source.
            "Finance lease liabilities, total",
            ["FinanceLeaseLiability"],
            "instant",
            fallback=lambda r: _safe_add(
                r.get("Finance lease liabilities, current"), r.get("Finance lease liabilities, non-current")
            ),
            category="Liabilities",
        ),
        LineItem(
            "Deferred tax liabilities",
            ["DeferredTaxLiabilitiesNoncurrent"],
            "instant",
            category="Liabilities",
        ),
        LineItem(
            "Other long-term liabilities",
            ["OtherLiabilitiesNoncurrent"],
            "instant",
            category="Liabilities",
        ),
        LineItem("Total liabilities", ["Liabilities"], "instant", category="Liabilities"),
        LineItem(
            "Common stock & additional paid-in capital",
            ["AdditionalPaidInCapital"],
            "instant",
            category="Equity",
        ),
        LineItem(
            "Accumulated other comprehensive income (loss)",
            ["AccumulatedOtherComprehensiveIncomeLossNetOfTax"],
            "instant",
            category="Equity",
        ),
        LineItem(
            "Retained earnings", ["RetainedEarningsAccumulatedDeficit"], "instant", category="Equity"
        ),
        # Fallback (v1.21): some companies (T) tag only equity INCLUDING
        # noncontrolling interests, never plain StockholdersEquity -- without
        # it their equity row (and Debt/equity, EVA) was blank.
        LineItem(
            "Total stockholders' equity",
            ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
            "instant",
            category="Equity",
        ),
        LineItem(
            "Total liabilities and equity",
            ["LiabilitiesAndStockholdersEquity"],
            "instant",
            category="Equity",
        ),
    ],
    "Income Statement": [
        LineItem(
            "Total revenue",
            ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"],
            "duration",
            category="Revenue & gross profit",
        ),
        LineItem(
            "Cost of revenue", ["CostOfRevenue"], "duration", category="Revenue & gross profit"
        ),
        LineItem(
            "Gross profit",
            ["GrossProfit"],
            "duration",
            fallback=lambda r: _safe_sub(r.get("Total revenue"), r.get("Cost of revenue")),
            category="Revenue & gross profit",
        ),
        LineItem(
            "Research and development",
            ["ResearchAndDevelopmentExpense"],
            "duration",
            category="Operating expenses",
        ),
        LineItem(
            "Sales and marketing",
            ["SellingAndMarketingExpense"],
            "duration",
            category="Operating expenses",
        ),
        LineItem(
            "General and administrative",
            ["GeneralAndAdministrativeExpense"],
            "duration",
            category="Operating expenses",
        ),
        LineItem(
            "Selling, general and administrative",
            ["SellingGeneralAndAdministrativeExpense"],
            "duration",
            category="Operating expenses",
        ),
        LineItem(
            "Total operating expenses", ["CostsAndExpenses"], "duration", category="Operating expenses"
        ),
        LineItem(
            "Operating income", ["OperatingIncomeLoss"], "duration", category="Operating expenses"
        ),
        LineItem(
            "Interest income",
            ["InvestmentIncomeInterest"],
            "duration",
            category="Non-operating & taxes",
        ),
        LineItem(
            "Interest expense",
            [
                "InterestExpense",
                # The 2024 US-GAAP XBRL taxonomy update split the old
                # single "InterestExpense" concept into two more
                # specific ones -- InterestExpenseOperating and
                # InterestExpenseNonoperating -- and MSFT and GOOG
                # both adopted the split (confirmed live: MSFT's old
                # InterestExpense tag has nothing after FY2024 Q3;
                # GOOG's has nothing after Q1 2024). Most companies
                # carrying ordinary interest-on-debt expense -- the
                # cost-of-debt-relevant figure -- land in the
                # Nonoperating variant once they switch (MSFT FY2026:
                # $3.05B; GOOG FY2026 Q2: $1.28B, both confirmed live).
                # InterestExpenseOperating is listed too in case some
                # company tags it there instead -- unconfirmed, but a
                # same-era companion concept worth trying before
                # leaving the field blank.
                "InterestExpenseNonoperating",
                "InterestExpenseOperating",
                # v1.18: META tags its interest on debt as
                # InterestExpenseDebt in recent quarters (its
                # Nonoperating tag stops at FY2025).
                "InterestExpenseDebt",
            ],
            "duration",
            category="Non-operating & taxes",
        ),
        LineItem(
            "Other income (expense), net",
            ["NonoperatingIncomeExpense"],
            "duration",
            category="Non-operating & taxes",
        ),
        LineItem(
            "Income before taxes",
            # v1.29: CVX (and others) tag pre-tax income under the equity-method
            # variant -- CVX Q3 2026 $13,625M = net income $9,924M + tax $3,577M
            # + minority interests. Fallback only, so it never replaces the
            # primary tag where a company reports both.
            [
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
            ],
            "duration",
            category="Non-operating & taxes",
        ),
        LineItem(
            "Provision for income taxes",
            ["IncomeTaxExpenseBenefit"],
            "duration",
            category="Non-operating & taxes",
        ),
        LineItem("Net income", ["NetIncomeLoss"], "duration", category="Non-operating & taxes"),
        LineItem(
            "EPS, basic",
            ["EarningsPerShareBasic"],
            "duration",
            unit="USD/shares",
            category="Per share",
        ),
        LineItem(
            "EPS, diluted",
            ["EarningsPerShareDiluted"],
            "duration",
            unit="USD/shares",
            category="Per share",
        ),
        LineItem(
            "Weighted avg. shares, basic",
            ["WeightedAverageNumberOfSharesOutstandingBasic"],
            "duration",
            unit="shares",
            category="Per share",
            additive=False,  # an average, not a flow -- see the field's own docstring
        ),
        LineItem(
            "Weighted avg. shares, diluted",
            ["WeightedAverageNumberOfDilutedSharesOutstanding"],
            "duration",
            unit="shares",
            category="Per share",
            additive=False,  # an average, not a flow -- see the field's own docstring
        ),
    ],
    "Cash Flow Statement": [
        LineItem(
            "Depreciation and amortization",
            [
                "DepreciationDepletionAndAmortization",
                # Neither MSFT nor GOOG uses the combined
                # "DepreciationDepletionAndAmortization" tag at all --
                # verified directly against both companies' real SEC
                # data, confirmed empty for every period. Both instead
                # tag their cash-flow-statement add-back under the
                # plain "Depreciation" concept (MSFT: $34.3B FY2026;
                # GOOG: $21.1B FY2025, both confirmed live from
                # data.sec.gov). Listed second so it only fills a gap
                # the first tag leaves, never overriding a company
                # that's already working under the combined tag.
                "Depreciation",
            ],
            "duration",
            category="Operating activities",
        ),
        LineItem(
            "Stock-based compensation",
            ["ShareBasedCompensation"],
            "duration",
            category="Operating activities",
        ),
        LineItem(
            "Deferred income taxes",
            ["DeferredIncomeTaxExpenseBenefit"],
            "duration",
            category="Operating activities",
        ),
        # Working-capital changes -- the "Changes in assets and
        # liabilities" section of the cash flow statement. Each of
        # these tags is verified against Meta's own filed H1-2026 data.
        # ASSET-side tags (receivable, prepaid, other assets) need
        # sign=-1 -- see the note on LineItem.sign above for why.
        # LIABILITY-side tags (payable, accrued, other liabilities)
        # don't need flipping; their raw value already matches what's
        # printed on the statement.
        LineItem(
            "Change in accounts receivable",
            ["IncreaseDecreaseInAccountsReceivable", "IncreaseDecreaseInAccountsReceivableTrade"],
            "duration",
            category="Working capital changes",
            sign=-1,
        ),
        LineItem(
            "Change in prepaid expenses & other current assets",
            ["IncreaseDecreaseInPrepaidDeferredExpenseAndOtherAssets", "IncreaseDecreaseInPrepaidExpense"],
            "duration",
            category="Working capital changes",
            sign=-1,
        ),
        LineItem(
            "Change in other assets",
            ["IncreaseDecreaseInOtherOperatingAssets", "IncreaseDecreaseInOtherAssets"],
            "duration",
            category="Working capital changes",
            sign=-1,
        ),
        LineItem(
            "Change in accounts payable",
            ["IncreaseDecreaseInAccountsPayableTrade", "IncreaseDecreaseInAccountsPayable"],
            "duration",
            category="Working capital changes",
        ),
        LineItem(
            "Change in accrued expenses & other current liabilities",
            ["IncreaseDecreaseInAccruedLiabilities", "IncreaseDecreaseInAccruedLiabilitiesCurrent"],
            "duration",
            category="Working capital changes",
        ),
        LineItem(
            "Change in other liabilities",
            ["IncreaseDecreaseInOtherOperatingLiabilities", "IncreaseDecreaseInOtherLiabilities"],
            "duration",
            category="Working capital changes",
        ),
        LineItem(
            "Net cash from operating activities",
            ["NetCashProvidedByUsedInOperatingActivities"],
            "duration",
            category="Operating activities",
        ),
        LineItem(
            "Capital expenditures",
            # v1.22: NVDA (since 2020) and T (since 2018) tag capex as
            # PaymentsToAcquireProductiveAssets ("purchases of property and
            # equipment and intangible assets"); their capex and Free cash
            # flow rows were blank before this fallback.
            ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
            "duration",
            category="Investing activities",
        ),
        LineItem(
            "Purchases of investments",
            [
                "PaymentsToAcquireInvestments",
                # Tier 6a (v1.16): GOOGL's and AMZN's real cash-flow line
                # ($116,467M GOOGL 9M-2026; $54,770M AMZN FY2025). Listed
                # AHEAD of the AFS tag below on purpose: AMZN also files a
                # small note-level AFS figure ($1,400M FY2025) that was
                # winning before and understating its purchases ~40x.
                # Mirrors the proceeds-side tag order in the next item.
                "PaymentsToAcquireMarketableSecurities",
                # Meta switched to this tag some time after 2022 (the
                # plain tag above has no data for them past that point)
                # -- verified against Meta's own filed Q1-2026 data,
                # where this tag reports exactly $32,978M.
                "PaymentsToAcquireAvailableForSaleSecuritiesDebt",
            ],
            "duration",
            category="Investing activities",
        ),
        LineItem(
            "Maturities/sales of investments",
            [
                "ProceedsFromSaleMaturityAndCollectionsOfInvestments",
                "ProceedsFromSaleAndMaturityOfMarketableSecurities",
                # MSFT uses neither of the above at all (verified
                # empty against its real SEC data) -- its actual tag
                # is this one, confirmed live: $90.0B for FY2026 Q3's
                # trailing-9-month cumulative alone.
                "ProceedsFromMaturitiesPrepaymentsAndCallsOfAvailableForSaleSecurities",
                # Corrected v1.16: GOOG is NOT an open gap. Its main figure
                # comes through the SECOND tag above,
                # ProceedsFromSaleAndMaturityOfMarketableSecurities
                # ($88,516M 9M-2026, re-checked live 2026-12-27). This
                # fourth tag is GOOG's separate, much smaller "other
                # investments" line ($1,875M 9M-2026), which first-tag-wins
                # leaves out -- a ~2% understatement for GOOG, by design.
                "ProceedsFromSaleAndMaturityOfOtherInvestments",
            ],
            "duration",
            category="Investing activities",
        ),
        LineItem(
            "Acquisitions, net of cash acquired",
            ["PaymentsToAcquireBusinessesNetOfCashAcquired"],
            "duration",
            category="Investing activities",
        ),
        LineItem(
            "Net cash from investing activities",
            ["NetCashProvidedByUsedInInvestingActivities"],
            "duration",
            category="Investing activities",
        ),
        LineItem(
            "Repurchases of common stock",
            ["PaymentsForRepurchaseOfCommonStock"],
            "duration",
            category="Financing activities",
        ),
        LineItem(
            "Proceeds from debt issuance",
            ["ProceedsFromIssuanceOfLongTermDebt"],
            "duration",
            category="Financing activities",
        ),
        LineItem(
            "Repayments of debt",
            ["RepaymentsOfLongTermDebt"],
            "duration",
            category="Financing activities",
        ),
        LineItem(
            "Net cash from financing activities",
            ["NetCashProvidedByUsedInFinancingActivities"],
            "duration",
            category="Financing activities",
        ),
        LineItem(
            "Effect of exchange rate changes",
            ["EffectOfExchangeRateOnCashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
            "duration",
            category="Other",
        ),
        LineItem(
            "Net change in cash",
            [
                "CashAndCashEquivalentsPeriodIncreaseDecrease",
                "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect",
            ],
            "duration",
            category="Other",
        ),
    ],
}


# ---------------------------------------------------------------------------
# Derived metrics -- computed from two or more of the raw fields above,
# rather than pulled directly from a single XBRL tag.
# ---------------------------------------------------------------------------
# Each formula receives one dict, `row_values`, mapping every OTHER
# label already known for that same period (raw fields above it, plus
# any derived metric earlier in this same statement's list) to its
# number -- or None if that field had no data for this period. Formulas
# use `row_values.get(...)`, never `row_values[...]`, so a missing
# input quietly produces a missing result (None) instead of crashing
# the whole page.


def _safe_div(numerator: float | None, denominator: float | None) -> float | None:
    """a / b, but None (not a crash, not a fake 0) whenever either side
    is missing or the denominator is zero."""
    if numerator is None or denominator in (None, 0):
        return None
    return numerator / denominator


def _safe_add(*values: float | None) -> float | None:
    """Sum of the given values, or None if every single one is missing."""
    present = [v for v in values if v is not None]
    return sum(present) if present else None


def _safe_sub(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    return a - b


# Tier 6a (v1.16): which XBRL tags already bundle extra debt INTO the value
# they report, so _total_debt() doesn't count it twice. Verified against live
# SEC data: T's LongTermDebtAndCapitalLeaseObligations + DebtCurrent equals
# its LongTermDebt total plus its finance lease total to the dollar ($1,416M
# at FY2024), and TSLA's balance-sheet captions are literally "Current
# portion of debt and finance leases".
LEASE_INCLUSIVE_DEBT_TAGS = frozenset(
    {
        "LongTermDebtAndCapitalLeaseObligations",
        "LongTermDebtAndCapitalLeaseObligationsCurrent",
        "DebtCurrent",
    }
)
# DebtCurrent is ALL current debt: short-term borrowings plus the current
# slice of long-term debt (and leases), so Short-term borrowings must not be
# added on top of it.
INCLUDES_SHORT_TERM_DEBT_TAGS = frozenset({"DebtCurrent"})

# build_statement() hands each derived-metric formula this extra key: a
# {line item label: XBRL tag that supplied this period's value} dict. Only
# _total_debt() reads it; every other formula ignores it.
SOURCES_KEY = "_sources"


def _same_figure(a: float | None, b: float | None, tolerance: float = 0.02) -> bool:
    """True when two reported values are (nearly) the same number -- the
    sign one balance was tagged under two different concepts."""
    if a is None or b is None or max(abs(a), abs(b)) == 0:
        return False
    return abs(a - b) / max(abs(a), abs(b)) <= tolerance


# v1.26: Total debt's parts, as their own rows under it (the owner's ask:
# see what's missing in a given period, e.g. finance leases tagged only at
# fiscal year-end). Each part shows what it CONTRIBUTES to the total, so
# the parts always add up to it exactly -- a part that's already inside
# another line contributes nothing and says so (see debt_components()).
DEBT_PART_SHORT_TERM = "Total debt: short-term borrowings"
DEBT_PART_CURRENT = "Total debt: current portion of long-term debt"
DEBT_PART_NONCURRENT = "Total debt: long-term debt, non-current"
DEBT_PART_FINANCE_LEASES = "Total debt: finance lease liabilities"
DEBT_PART_OPERATING_LEASES = "Total debt incl. operating leases: operating lease liabilities"
DEBT_PARTS = (DEBT_PART_SHORT_TERM, DEBT_PART_CURRENT, DEBT_PART_NONCURRENT, DEBT_PART_FINANCE_LEASES)

# build_statement() stores, per part and period, why a part contributes
# nothing even though the company reported it: {label: {end: note}}.
DEBT_NOTES_KEY = "_debt_notes"


def debt_components(r: dict) -> dict[str, tuple[float | None, str | None]]:
    """Total debt's parts for one period: {part label: (contribution,
    note)}. Contribution is None when the part adds nothing to the total;
    note then says why, when it was reported but is already inside another
    line (None = simply not reported this period).

    Total debt = Short-term borrowings + Long-term debt (current +
    non-current) + Finance lease liabilities -- minus whatever a
    lease-inclusive or all-in tag (see the sets above) already rolled into
    a debt line.

    Known imperfection: a company that folds finance leases into its
    plain LongTermDebtNoncurrent line (IBM looks like one, ~$1B) gets
    its leases counted twice -- the tag alone can't reveal that."""
    sources = r.get(SOURCES_KEY) or {}
    current_src = sources.get("Long-term debt, current portion")
    noncurrent_src = sources.get("Long-term debt")
    current_has_leases = current_src in LEASE_INCLUSIVE_DEBT_TAGS
    noncurrent_has_leases = noncurrent_src in LEASE_INCLUSIVE_DEBT_TAGS

    current = r.get("Long-term debt, current portion")
    short_term = r.get("Short-term borrowings")
    parts: dict[str, tuple[float | None, str | None]] = {
        DEBT_PART_SHORT_TERM: (short_term, None),
        DEBT_PART_CURRENT: (current, None),
        DEBT_PART_NONCURRENT: (r.get("Long-term debt"), None),
    }
    if short_term is not None:
        if current_src in INCLUDES_SHORT_TERM_DEBT_TAGS:
            # DebtCurrent is ALL current debt (TSLA), short-term included.
            parts[DEBT_PART_SHORT_TERM] = (None, "included in current portion (DebtCurrent)")
        elif sources.get("Short-term borrowings") == "ShortTermBorrowings" and _same_figure(short_term, current):
            # IBM tags its one "Short-term debt" balance-sheet line
            # (commercial paper + current maturities) under BOTH
            # ShortTermBorrowings ($5,089M) and
            # LongTermDebtAndCapitalLeaseObligationsCurrent ($5,059M) at
            # FY2024 -- one number reported twice, not two debts. Two
            # genuinely separate balances matching within 2% would be a
            # coincidence; KO's commercial paper ($1,495M) vs. its current
            # maturities ($1,822M) is the normal, distinct case. Only the broad
            # ShortTermBorrowings caption can hide current maturities (v1.27):
            # GOOGL's $1,000M of commercial paper and $999M of current
            # maturities at 2024-09-30 are two debts, not one.
            parts[DEBT_PART_SHORT_TERM] = (None, "same balance as current portion (tagged twice)")

    # v1.28: JNJ's "Loans and notes payable" (ShortTermBorrowings, $8,495M
    # at FY2025) is ALL its current debt -- its DebtCurrent is $8,500M -- so
    # the $2,000M of current maturities it also tags at year-end is already
    # inside it. Counting both overstated FY Total debt by $2B.
    current_total = r.get("Current debt, total")
    if (
        current is not None
        and parts[DEBT_PART_SHORT_TERM][0] is not None
        and sources.get("Short-term borrowings") == "ShortTermBorrowings"
        and current_src != "DebtCurrent"
        and _same_figure(short_term, current_total)
    ):
        parts[DEBT_PART_CURRENT] = (None, "included in short-term borrowings (= total current debt)")

    lease_current = r.get("Finance lease liabilities, current")
    lease_noncurrent = r.get("Finance lease liabilities, non-current")
    lease_total = r.get("Finance lease liabilities, total")
    if lease_current is None and lease_noncurrent is None:
        # Only a total is known (MSFT) -- add it only if neither debt
        # line already carries leases.
        if lease_total is not None and (current_has_leases or noncurrent_has_leases):
            parts[DEBT_PART_FINANCE_LEASES] = (None, "included in the debt lines (lease-inclusive tag)")
        else:
            parts[DEBT_PART_FINANCE_LEASES] = (lease_total, None)
    else:
        counted = []
        if not current_has_leases:
            counted.append(lease_current)
        if not noncurrent_has_leases:
            counted.append(lease_noncurrent)
        value = _safe_add(*counted)
        note = None
        if value is None:
            note = "included in the debt lines (lease-inclusive tag)"
        parts[DEBT_PART_FINANCE_LEASES] = (value, note)
    return parts


def _total_debt(r: dict) -> float | None:
    """Total interest-bearing debt for one period: the sum of
    debt_components(). Blank when no actual debt line (short-term,
    current or non-current) is reported -- never a "Total debt" made of
    nothing but leases."""
    parts = debt_components(r)
    if all(parts[label][0] is None for label in (DEBT_PART_SHORT_TERM, DEBT_PART_CURRENT, DEBT_PART_NONCURRENT)):
        return None
    return _safe_add(*(value for value, _ in parts.values()))


def _debt_part(label: str) -> Callable[[dict], float | None]:
    """A derived-metric formula for one of Total debt's parts -- blank in
    any period where Total debt itself is blank, so the parts always add
    up to the total shown above them."""
    def formula(r: dict) -> float | None:
        if _total_debt(r) is None:
            return None
        return debt_components(r)[label][0]
    return formula


@dataclass
class DerivedMetric:
    label: str
    formula: Callable[[dict[str, float | None]], float | None]
    fmt: str = "dollar"  # "dollar" | "pct" | "ratio" -- how app.py should display it
    category: str = "Other"
    # v1.26: a part of another row (Total debt's breakdown). It has no
    # sidebar checkbox of its own: it's shown, indented, whenever its
    # parent row is.
    parent: str | None = None
    display: str | None = None  # the label shown, indented, under the parent


DERIVED_METRICS: dict[str, list[DerivedMetric]] = {
    "Income Statement": [
        DerivedMetric(
            "Gross margin %",
            lambda r: _safe_div(r.get("Gross profit"), r.get("Total revenue")),
            fmt="pct",
            category="Revenue & gross profit",
        ),
        DerivedMetric(
            "Operating margin %",
            lambda r: _safe_div(r.get("Operating income"), r.get("Total revenue")),
            fmt="pct",
            category="Operating expenses",
        ),
        DerivedMetric(
            "Net margin %",
            lambda r: _safe_div(r.get("Net income"), r.get("Total revenue")),
            fmt="pct",
            category="Non-operating & taxes",
        ),
    ],
    "Cash Flow Statement": [
        DerivedMetric(
            "Free cash flow",
            lambda r: _safe_sub(r.get("Net cash from operating activities"), r.get("Capital expenditures")),
            category="Operating activities",
        ),
        DerivedMetric(
            "Change in working capital",
            lambda r: _safe_add(
                r.get("Change in accounts receivable"),
                r.get("Change in prepaid expenses & other current assets"),
                r.get("Change in other assets"),
                r.get("Change in accounts payable"),
                r.get("Change in accrued expenses & other current liabilities"),
                r.get("Change in other liabilities"),
            ),
            category="Working capital changes",
        ),
    ],
    "Balance Sheet": [
        DerivedMetric(
            "Total debt",
            _total_debt,
            category="Leverage & liquidity",
        ),
        DerivedMetric(DEBT_PART_SHORT_TERM, _debt_part(DEBT_PART_SHORT_TERM), category="Leverage & liquidity",
                      parent="Total debt", display="Short-term borrowings"),
        DerivedMetric(DEBT_PART_CURRENT, _debt_part(DEBT_PART_CURRENT), category="Leverage & liquidity",
                      parent="Total debt", display="Current portion of long-term debt"),
        DerivedMetric(DEBT_PART_NONCURRENT, _debt_part(DEBT_PART_NONCURRENT), category="Leverage & liquidity",
                      parent="Total debt", display="Long-term debt, non-current"),
        DerivedMetric(DEBT_PART_FINANCE_LEASES, _debt_part(DEBT_PART_FINANCE_LEASES),
                      category="Leverage & liquidity", parent="Total debt", display="Finance lease liabilities"),
        DerivedMetric(
            # v1.25: Total debt + the balance-sheet operating lease liability
            # (ASC 842) -- the lease-adjusted debt valuations use. Blank when
            # Total debt is blank. The Valuation tab capitalizes operating
            # leases separately, as the PV of the payment schedule at Kd.
            "Total debt incl. operating leases",
            lambda r: (None if r.get("Total debt") is None
                       else _safe_add(r.get("Total debt"), r.get("Operating lease liabilities, total"))),
            category="Leverage & liquidity",
        ),
        DerivedMetric(
            DEBT_PART_OPERATING_LEASES,
            lambda r: None if r.get("Total debt") is None else r.get("Operating lease liabilities, total"),
            category="Leverage & liquidity",
            parent="Total debt incl. operating leases",
            display="Operating lease liabilities",
        ),
        DerivedMetric(
            "LT (non-current) liabilities",
            lambda r: _safe_sub(r.get("Total liabilities"), r.get("Total current liabilities")),
            category="Leverage & liquidity",
        ),
        DerivedMetric(
            # Depends on "Total debt" above -- see the note in
            # build_statement() about why list ORDER matters here.
            "Debt / equity",
            lambda r: _safe_div(r.get("Total debt"), r.get("Total stockholders' equity")),
            fmt="ratio",
            category="Leverage & liquidity",
        ),
        DerivedMetric(
            "Current ratio",
            lambda r: _safe_div(r.get("Total current assets"), r.get("Total current liabilities")),
            fmt="ratio",
            category="Leverage & liquidity",
        ),
    ],
}


# ---------------------------------------------------------------------------
# Field toggle & preset system (Tier 2)
# ---------------------------------------------------------------------------
# A "preset" is just a named set of field labels, drawn from ANY
# statement -- e.g. "Concise" mixes in Total revenue (Income Statement),
# Total assets (Balance Sheet), and Free cash flow (Cash Flow
# Statement) all in one preset. app.py intersects a preset's fields
# with whichever single statement is on screen (see
# preset_default_fields()) to decide that statement's default
# checkboxes; the preset itself doesn't know or care which statement
# each field belongs to.

@dataclass
class Preset:
    label: str
    fields: set[str]


def statement_field_labels(statement: str) -> list[str]:
    """Every label (raw line items, then derived metrics) that
    build_statement(statement, ...) can produce, in the same order
    build_statement uses. Doesn't touch the network -- these come
    straight from STATEMENTS/DERIVED_METRICS, so the sidebar can show
    toggles before any data has been fetched."""
    items = STATEMENTS.get(statement, [])
    metrics = DERIVED_METRICS.get(statement, [])
    # Sub-rows (Total debt's parts) have no checkbox: they follow their
    # parent -- see rows_to_show().
    return [item.label for item in items] + [m.label for m in metrics if m.parent is None]


def child_rows(statement: str) -> dict[str, str]:
    """{sub-row label: parent row label} for a statement (v1.26: Total
    debt's breakdown)."""
    return {m.label: m.parent for m in DERIVED_METRICS.get(statement, []) if m.parent}


def display_labels(statement: str) -> dict[str, str]:
    """{sub-row label: its short label} -- what the table shows, indented
    under the parent, in place of the full "Total debt: ..." label."""
    return {m.label: m.display or m.label for m in DERIVED_METRICS.get(statement, []) if m.parent}


def rows_to_show(statement: str, labels, toggles: dict[str, bool]) -> list[str]:
    """Which of `labels` (a statement table's index, in order) to show:
    a field whose checkbox is on (fields default to on), and a sub-row
    exactly when its parent is shown."""
    children = child_rows(statement)
    shown: list[str] = []
    shown_set: set[str] = set()
    for label in labels:
        if label in children:
            visible = children[label] in shown_set
        else:
            visible = toggles.get(label, True)
        if visible:
            shown.append(label)
            shown_set.add(label)
    return shown


def missing_parts(statement: str, df: pd.DataFrame) -> set[tuple[str, str]]:
    """(sub-row, column) cells where a part of a total is blank in that
    period but reported in another period of the same table -- the cells
    that make a total look smaller only because of missing data (e.g.
    finance leases tagged only at fiscal year-end). Totals left blank
    entirely aren't flagged; neither is a part the company never
    reports (or only ever reports as zero), one already inside another
    line (see DEBT_NOTES_KEY), or a gap whose nearest reported values on
    both sides are zero."""
    notes = df.attrs.get(DEBT_NOTES_KEY, {})
    flagged: set[tuple[str, str]] = set()
    for child, parent in child_rows(statement).items():
        if child not in df.index or parent not in df.index:
            continue
        row = df.loc[child]
        if not (row.notna() & (row != 0)).any():
            continue  # never reported, or only ever as zero (T's short-term borrowings)
        cols = list(df.columns)
        for i, col in enumerate(cols):
            if not pd.isnull(row[col]) or pd.isnull(df.loc[parent, col]) or col in notes.get(child, {}):
                continue
            # The nearest reported values on either side: a gap between
            # zeros (or a zero and the table's edge) is presumed to be
            # nothing to report -- companies drop a balance-sheet line when
            # it's zero (META's current debt before 2026, GOOGL's commercial
            # paper in Q1 2026) -- so only a gap next to a non-zero value is
            # flagged.
            neighbours = []
            for step in (-1, 1):
                j = i + step
                while 0 <= j < len(cols) and pd.isnull(row[cols[j]]):
                    j += step
                if 0 <= j < len(cols):
                    neighbours.append(row[cols[j]])
            if any(v != 0 for v in neighbours):
                flagged.add((child, col))
    return flagged


def statement_categories(statement: str) -> dict[str, list[str]]:
    """Groups a statement's field labels by their `category`, preserving
    each category's first-appearance order (so 'Assets' comes before
    'Liabilities' for the Balance Sheet, etc.) -- what the sidebar loops
    over to draw one subheading per category."""
    groups: dict[str, list[str]] = {}
    for item in STATEMENTS.get(statement, []):
        groups.setdefault(item.category, []).append(item.label)
    for metric in DERIVED_METRICS.get(statement, []):
        if metric.parent is None:  # sub-rows follow their parent, no checkbox
            groups.setdefault(metric.category, []).append(metric.label)
    return groups


def _all_field_labels() -> set[str]:
    """Every label build_statement() can produce, across every
    statement -- what the "Full" preset means."""
    labels: set[str] = set()
    for statement in STATEMENTS:
        labels.update(statement_field_labels(statement))
    return labels


PRESETS: list[Preset] = [
    Preset(
        "Concise",
        {
            "Total revenue",
            "Net income",
            "Total assets",
            "Total debt",
            "Total stockholders' equity",
            "Net cash from operating activities",
            "Free cash flow",
            "Cash and cash equivalents",
            "Capital expenditures",
            "Depreciation and amortization",
            "Interest expense",
            "Operating income",
            "Total operating expenses",
        },
    ),
    Preset("Full", _all_field_labels()),
    Preset(
        "Free Cash Flow Mode",
        {
            "Total revenue",
            "Net income",
            "Net cash from operating activities",
            "Capital expenditures",
            "Free cash flow",
        },
    ),
    Preset(
        "Profitability Mode",
        {
            "Total revenue",
            "Gross profit",
            "Gross margin %",
            "Operating income",
            "Operating margin %",
            "Net income",
            "Net margin %",
            "EPS, diluted",
        },
    ),
    Preset(
        "Leverage Mode",
        {
            "Total assets",
            "Total liabilities",
            "Total debt",
            "Total debt incl. operating leases",
            "Total stockholders' equity",
            "Debt / equity",
            "Cash and cash equivalents",
        },
    ),
]

PRESETS_BY_LABEL: dict[str, Preset] = {p.label: p for p in PRESETS}


def preset_default_fields(preset_label: str, statement: str) -> set[str]:
    """Which of `statement`'s own fields the given preset turns on by
    default -- the preset's full field set (which spans every
    statement) intersected with what this one statement can actually
    show. An unknown preset label falls back to "everything on" rather
    than "everything off", so a typo never silently hides the whole
    statement."""
    preset = PRESETS_BY_LABEL.get(preset_label)
    all_fields = set(statement_field_labels(statement))
    if preset is None:
        return all_fields
    return preset.fields & all_fields


# ---------------------------------------------------------------------------
# Building a statement DataFrame
# ---------------------------------------------------------------------------

def _facts_for_tag(company_facts: dict, tag: str, unit: str = "USD") -> list[dict]:
    """Pull the raw list of reported values for one us-gaap tag out of a
    company-facts blob, under the given unit (most line items are
    "USD"; EPS is "USD/shares", share counts are "shares"). Returns []
    if the company never used this tag, or never reported it in that
    unit."""
    try:
        return company_facts["facts"]["us-gaap"][tag]["units"][unit]
    except KeyError:
        return []


def _quarterly_points(
    entries: list[dict], kind: str, period_type: str = "quarterly", additive: bool = True
) -> dict[str, dict]:
    """Reduce raw fact entries down to one value per fiscal PERIOD, keyed
    by period end date, keeping only 10-Q / 10-K filed values (skips
    restated/duplicate values from other filings when possible by
    preferring the most-recently-filed one).

    `period_type` (Tier 4): "quarterly" (the default -- one value per
    fiscal quarter, ~90 days) or "annual" (one value per fiscal YEAR,
    ~365 days, from 10-K filings only). Quarterly is everything this
    function originally did; annual is a separate, simpler pass -- see
    below.

    Some cash-flow-statement line items are only ever tagged
    cumulatively -- six months, nine months, a full year -- and NEVER
    as a standalone quarter. This is legitimate under SEC rules (a
    10-Q's cash flow statement is allowed to be presented
    year-to-date only, unlike the income statement, which usually also
    breaks out the discrete quarter), and it's common for line items
    that aren't a routine, every-quarter event -- verified directly
    against Meta's own filed data for "proceeds from issuance of
    long-term debt," which only ever appears as a 6-month, 9-month, or
    full-year cumulative total, never a standalone quarter. Below,
    after collecting genuine standalone-quarter entries the normal
    way, a second pass derives a standalone quarter for any period end
    that ONLY has a cumulative entry, the same way an analyst reading
    the filing by hand would: this period's cumulative total minus the
    previous period's cumulative total, walked forward one fiscal year
    at a time. A period end that never gets an earlier cumulative
    point to subtract from (e.g. no Q1 was ever reported) is left
    unfilled rather than guessed at. This derivation is a QUARTERLY
    concept only -- in annual mode the full-year total is already
    exactly what we want, directly reported, so there's nothing to
    derive.

    `additive=False` (LineItem's own flag -- see its docstring) skips
    that second pass entirely, even in quarterly mode. Subtracting one
    cumulative total from the next only recovers a real quarter value
    when the underlying quantity genuinely ACCUMULATES over the fiscal
    year (revenue, expenses, cash flows). A weighted-average share
    count doesn't -- MSFT's FY and 9-month weighted average basic
    shares are both ~7.43 BILLION (an average stays roughly the same
    size no matter the window), so "FY minus 9-month" doesn't recover
    Q4's share count, it recovers noise (verified against MSFT's real
    FY2026 data: -1,000,000). For a non-additive item, an undisclosed
    quarter is left unfilled here too -- same honest gap, just for a
    different reason than "no earlier baseline exists"."""
    annual = period_type == "annual"
    # Annual totals are what a 10-K itself reports -- a 10-Q would only
    # carry one in an unusual restated/trailing disclosure, so annual
    # mode requires form=="10-K" specifically rather than accepting
    # either filing type the way quarterly mode does.
    allowed_forms = ("10-K",) if annual else ("10-Q", "10-K")

    by_end: dict[str, dict] = {}
    # For "duration" facts, every entry sharing the same `start` date
    # belongs to the same fiscal-year cumulative chain (regardless of
    # what that start date's actual month/day is, so this works for
    # non-calendar fiscal years too) -- collected here so the second
    # pass below can walk each chain from earliest to latest. Only
    # needed in quarterly mode (see the docstring above).
    by_start: dict[str, dict[str, dict]] = {}

    for e in entries:
        if e.get("form") not in allowed_forms:
            continue
        if kind == "duration":
            start = e.get("start")
            end = e.get("end")
            if not start or not end:
                continue
            days = (pd.Timestamp(end) - pd.Timestamp(start)).days

            if annual:
                if not (350 <= days <= 380):
                    # Not a full fiscal year -- annual mode has no use
                    # for a shorter window, and (unlike quarterly mode)
                    # there's no cumulative-chain derivation to feed.
                    continue
            else:
                chain = by_start.setdefault(start, {})
                existing_chain_entry = chain.get(end)
                if existing_chain_entry is None or e["filed"] > existing_chain_entry["filed"]:
                    chain[end] = e

                if not (75 <= days <= 100):
                    # Not a standalone quarter -- it may still be useful
                    # as a cumulative point in the second pass below,
                    # but it doesn't go directly into by_end.
                    continue

        end = e["end"]
        existing = by_end.get(end)
        if existing is None or e["filed"] > existing["filed"]:
            by_end[end] = e

    if kind == "duration" and not annual and additive:
        for start, chain in by_start.items():
            ordered_ends = sorted(chain, key=lambda end: pd.Timestamp(end))
            prev_cumulative_val = None
            for end in ordered_ends:
                entry = chain[end]
                if end not in by_end and prev_cumulative_val is not None:
                    by_end[end] = {
                        **entry,
                        "val": entry["val"] - prev_cumulative_val,
                        "derived": True,
                    }
                # Advance the baseline using THIS CHAIN's own cumulative
                # value -- never whatever happens to already be sitting
                # in the shared by_end dict at this end date. The two
                # usually agree (Q1's ~90-day entry IS the
                # cumulative-so-far total, since it's the first quarter
                # in the fiscal year, and it lives in both places).
                # They DISAGREE for a company that also tags a genuine
                # DISCRETE quarter, under a DIFFERENT start date, for
                # the same end as this chain's cumulative entry -- MSFT
                # does exactly this for Q2 and Q3, filing both a
                # 6-month/9-month year-to-date cumulative fact (chained
                # here, start = fiscal-year start) AND a separate
                # ~90-day standalone-quarter fact (start = that
                # quarter's own start) for the same end date. Pulling
                # the baseline from by_end there would silently swap in
                # that single quarter's value where a year-to-date
                # cumulative total belongs, corrupting every
                # subtraction after it -- verified against MSFT's own
                # real FY2026 Q4 derivation, which came out roughly
                # 2.8x too high (summing in a bogus ~$249B instead of
                # the real ~$90B) before this fix. by_end still never
                # gets overwritten by a less-trustworthy derived value
                # (the `end not in by_end` guard above is unchanged);
                # this chain just has to track its OWN running total
                # independently of whatever a different chain wrote
                # there.
                prev_cumulative_val = entry["val"]

    return by_end


# Tags whose reporting periods (quarter, half year, nine months, full year)
# mark the company's real fiscal period ends.
PERIOD_END_TAGS = ("NetIncomeLoss", "NetCashProvidedByUsedInOperatingActivities")
# Point-in-time totals every balance sheet carries.
BALANCE_SHEET_DATE_TAGS = (
    "Assets",
    "StockholdersEquity",
    "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
)


def _balance_sheet_dates(company_facts: dict) -> set[str]:
    """The dates a company files a balance sheet for (v1.28): wherever it
    reports total assets or total equity, plus the end of any of its
    reporting periods (XOM tags total assets at only a few recent dates). A point-in-time
    fact on any other date -- JNJ's commercial paper issued 2024-05-15, or
    an opening balance on 2019-01-01 when a new accounting standard took
    effect -- is not a period. Empty when nothing qualifies, which turns
    the filter off."""
    forms = ("10-Q", "10-K")
    dates = {
        e["end"]
        for tag in BALANCE_SHEET_DATE_TAGS
        for e in _facts_for_tag(company_facts, tag)
        if e.get("form") in forms
    }
    for tag in PERIOD_END_TAGS:
        for e in _facts_for_tag(company_facts, tag):
            if e.get("form") in forms and e.get("start"):
                days = (pd.Timestamp(e["end"]) - pd.Timestamp(e["start"])).days
                if 75 <= days <= 380:
                    dates.add(e["end"])
    return dates


def build_statement(
    cik: str, statement: str, n_periods: int = 4, period_type: str = "quarterly"
) -> pd.DataFrame:
    """Build a statement as a DataFrame: rows are line items (raw fields
    from STATEMENTS, followed by that statement's DERIVED_METRICS),
    columns are the most recent `n_periods` fiscal period-end dates,
    most recent first.

    `period_type` (Tier 4): "quarterly" (the default) builds from 10-Q
    filings (plus 10-K quarters), the same as always. "annual" builds
    from 10-K filings only -- each column is a fiscal YEAR, not a
    quarter, e.g. for a company with 6 years of history and
    n_periods=4, you get its 4 most recent fiscal years. See
    _quarterly_points() for how the two differ under the hood."""
    if statement not in STATEMENTS:
        raise SecEdgarError(f"Unknown statement '{statement}'. Choose one of {list(STATEMENTS)}.")
    if period_type not in ("quarterly", "annual"):
        raise SecEdgarError(f"Unknown period_type '{period_type}'. Choose 'quarterly' or 'annual'.")

    company_facts = get_company_facts(cik)
    line_items = STATEMENTS[statement]
    derived_metrics = DERIVED_METRICS.get(statement, [])

    # v1.28: the dates a company actually files a balance sheet for --
    # wherever it reports total assets (every 10-Q / 10-K balance sheet
    # does). A point-in-time fact on any other date is an event inside a
    # quarter, not a period: JNJ tags the $3,600M of commercial paper it
    # issued on 2024-05-15, which used to appear as its own column.
    balance_sheet_dates = _balance_sheet_dates(company_facts)

    all_period_ends: set[str] = set()
    row_data: dict[str, dict[str, float]] = {}
    row_sources: dict[str, dict[str, str]] = {}

    for item in line_items:
        # Merge points from every candidate tag, in priority order --
        # NOT "first tag with any data wins". A company can retire a tag
        # partway through its filing history (Meta reported revenue as
        # "Revenues" only through 2018, then switched to
        # "RevenueFromContractWithCustomerExcludingAssessedTax"), so
        # "Revenues" alone still has SOME data, just none recent. If we
        # stopped at the first tag with any data at all, recent quarters
        # would come back blank even though a later-listed tag has them.
        # Merging means: for a given period end, the highest-priority
        # tag that actually reported it wins; a lower-priority tag only
        # fills in a period end no earlier tag covered.
        points: dict[str, dict] = {}
        for tag in item.tags:
            entries = _facts_for_tag(company_facts, tag, unit=item.unit)
            tag_points = _quarterly_points(entries, item.kind, period_type=period_type, additive=item.additive)
            if item.kind == "instant" and balance_sheet_dates:
                tag_points = {end: p for end, p in tag_points.items() if end in balance_sheet_dates}
            for end, point in tag_points.items():
                if end not in points:
                    points[end] = point
                    # Remember which tag won this period (Tier 6a) -- Total
                    # debt needs it to avoid double-counting; see _total_debt.
                    row_sources.setdefault(item.label, {})[end] = tag
        row_data[item.label] = {end: point["val"] * item.sign for end, point in points.items()}
        all_period_ends.update(row_data[item.label].keys())

    period_ends = sorted(all_period_ends, reverse=True)[:n_periods]

    # Fill gaps in raw line items that went un-reported for a period,
    # using each item's `fallback` (if it has one) -- e.g. a company
    # that doesn't break out "Gross profit" as its own XBRL tag still
    # lets us show Total revenue - Cost of revenue. This only fills a
    # period that came back completely empty; a real reported value is
    # never overwritten.
    for item in line_items:
        if item.fallback is None:
            continue
        values = row_data[item.label]
        for end in period_ends:
            if values.get(end) is not None:
                continue
            period_values = {label: vals.get(end) for label, vals in row_data.items() if label != item.label}
            computed = item.fallback(period_values)
            if computed is not None:
                values[end] = computed

    # Derived metrics run AFTER every raw field is known, one metric at
    # a time, one period at a time -- a formula like "gross margin"
    # needs that period's Gross profit and Total revenue to already be
    # sitting in row_data. Metrics run in DERIVED_METRICS list order,
    # so a metric that depends on an earlier metric (Debt/equity needs
    # Total debt, both under "Balance Sheet" above) works correctly
    # because Total debt is fully computed, for every period, before
    # Debt/equity's turn starts.
    for metric in derived_metrics:
        row_data[metric.label] = {}
        for end in period_ends:
            period_values = {label: values.get(end) for label, values in row_data.items() if label != metric.label}
            period_values[SOURCES_KEY] = {label: srcs[end] for label, srcs in row_sources.items() if end in srcs}
            row_data[metric.label][end] = metric.formula(period_values)

    all_labels = [item.label for item in line_items] + [m.label for m in derived_metrics]

    # Why a part of Total debt contributes nothing in a period although the
    # company reported it ("included in ..."), for the table to show.
    debt_notes: dict[str, dict[str, str]] = {}
    if any(m.label == DEBT_PART_SHORT_TERM for m in derived_metrics):
        for end in period_ends:
            if row_data["Total debt"].get(end) is None:
                continue
            period_values = {label: values.get(end) for label, values in row_data.items()}
            period_values[SOURCES_KEY] = {label: srcs[end] for label, srcs in row_sources.items() if end in srcs}
            for label, (_, note) in debt_components(period_values).items():
                if note:
                    debt_notes.setdefault(label, {})[end] = note

    df = pd.DataFrame(
        {end: [row_data[label].get(end) for label in all_labels] for end in period_ends},
        index=all_labels,
    )
    df = df[sorted(df.columns, reverse=True)]  # most recent period first
    # Which XBRL tag supplied each value, per period ({end: {label: tag}}) --
    # the same provenance Total debt uses, kept for callers (valuation.py)
    # that need to rerun a tag-aware formula on the finished table.
    df.attrs[SOURCES_KEY] = {
        end: {label: srcs[end] for label, srcs in row_sources.items() if end in srcs} for end in period_ends
    }
    df.attrs[DEBT_NOTES_KEY] = debt_notes

    # A TTM (trailing-twelve-months) column, built directly from this
    # same row_data rather than a second SEC lookup. It only means
    # something for a duration/flow statement -- Balance Sheet is a
    # point-in-time snapshot, so there's no more "TTM Total assets"
    # than there's a TTM bank balance -- and only in quarterly mode,
    # since a column in annual mode is already a full fiscal year.
    # Unlike period_ends above (capped at n_periods, whatever the
    # "how many periods to show" slider asked for), the TTM window
    # always means the four most recent quarters SEC has actually
    # reported, pulled from the full all_period_ends set -- a user
    # viewing only the latest single quarter still gets a real
    # trailing-four-quarter TTM, not a degenerate one-quarter "sum".
    # Like _ttm_sum() in the Comparables Analysis section below, a
    # company with fewer than four quarters of history (a recent IPO,
    # or a tag-coverage gap) sums whatever it has rather than padding
    # the rest with a guess -- an honest partial TTM, not a wrong full
    # one. Corrected 2026-11-01: this comment used to claim a company
    # whose latest filing is annual-only (no 10-Q filed yet for that
    # fiscal year -- see _company_period_is_annual_only, used for
    # Comparables Analysis' star-marking) would get summed into TTM as
    # a bogus 15-month figure. Checked directly against the actual
    # code (_quarterly_points): that scenario has no earlier cumulative
    # baseline to derive a quarter from, so it produces no entry at
    # all for that period, not an inflated one -- it just drops out of
    # this sum like any other missing quarter, honestly.
    if statement in ("Income Statement", "Cash Flow Statement") and period_type == "quarterly":
        ttm_ends = sorted(all_period_ends, reverse=True)[:4]
        if ttm_ends:
            for item in line_items:
                if not item.additive:
                    # A weighted-average share count isn't a flow --
                    # summing four quarters of it doesn't produce a
                    # meaningful "TTM share count" the way it does for
                    # TTM revenue (see LineItem.additive's docstring),
                    # so this row simply gets no TTM value at all.
                    continue
                values = [v for v in (row_data[item.label].get(end) for end in ttm_ends) if v is not None]
                row_data[item.label]["TTM"] = sum(values) if values else None
            # Derived metrics are recomputed from the TTM-SUMMED raw
            # inputs, never summed themselves -- a margin is a ratio,
            # so "TTM Operating margin %" has to be TTM Operating
            # income / TTM Total revenue, not an average of four
            # quarterly margins (a subtly different, less meaningful
            # number). Same metric-formula, same DERIVED_METRICS
            # order as the per-period loop above, just fed TTM sums
            # instead of one period's raw values.
            for metric in derived_metrics:
                period_values = {
                    label: values.get("TTM") for label, values in row_data.items() if label != metric.label
                }
                row_data[metric.label]["TTM"] = metric.formula(period_values)
            df.insert(0, "TTM", [row_data[label].get("TTM") for label in all_labels])

    return df


def field_formats(statement: str) -> dict[str, str]:
    """Maps every row label build_statement(statement, ...) can produce
    to a display-format hint ('dollar', 'pct', or 'ratio'). app.py uses
    this so a margin doesn't get rounded down to '0' like a dollar
    figure would."""
    formats = {item.label: "dollar" for item in STATEMENTS.get(statement, [])}
    formats.update({metric.label: metric.fmt for metric in DERIVED_METRICS.get(statement, [])})
    return formats


def field_units(statement: str) -> dict[str, str]:
    """Maps every row label build_statement(statement, ...) can produce
    to its underlying unit -- 'USD', 'USD/shares', or 'shares' (see
    LineItem.unit above). app.py uses this alongside field_formats() so
    a $mm/$bn display toggle (Tier 5) only rescales genuine dollar
    AMOUNTS: field_formats() tags EPS and share counts 'dollar' too
    (it only distinguishes dollar/pct/ratio, nothing about what's
    actually being counted), and dividing EPS or a share count by a
    million would be meaningless -- EPS is dollars PER SHARE, and a
    share count isn't a dollar figure at all."""
    units = {item.label: item.unit for item in STATEMENTS.get(statement, [])}
    # DerivedMetric has no `unit` field -- every derived metric in this
    # codebase is either a plain USD amount (Free cash flow, Total
    # debt, ...) or already tagged fmt="pct"/"ratio" in field_formats(),
    # which app.py skips scaling for regardless of what this function
    # says -- so "USD" is a safe default for the rest.
    for metric in DERIVED_METRICS.get(statement, []):
        units.setdefault(metric.label, "USD")
    return units


def company_name(cik: str) -> str:
    return get_company_facts(cik).get("entityName", "")


# ---------------------------------------------------------------------------
# Comparables Analysis (Tier 3) -- Price / Market Cap / EV / Sales /
# EBITDA / EBIT / Earnings / Beta / valuation multiples across up to 10
# companies at once, matching the standard sell-side comps table
# format. See the module docstring for why market data comes from
# Finviz rather than SEC, and Charter Section 5 for the full design
# writeup (period alignment, TTM math, the star-marking rule).
#
# Note on naming: "TEV" (Total Enterprise Value) and "EV" (Enterprise
# Value) mean the same thing -- the owner asked for the shorter "EV" label
# to match how he labels it on his own comps sheets, so that's what
# this column (and the EV/Sales, EV/EBITDA, EV/EBIT multiples that
# divide by it) is called everywhere below.
# ---------------------------------------------------------------------------

COMPARABLES_COLUMNS = [
    "Price",
    "Market Cap",
    "EV",
    "Sales",
    "EBITDA",
    "EBIT",
    "Earnings",
    "Beta",
    "EV/Sales",
    "EV/EBITDA",
    "EV/EBIT",
    "P/E",
]

# Average/Median only ever get computed over these four -- a company's
# raw dollar figures (Sales, Market Cap, ...) aren't meaningfully
# "averaged" across a comp set the way a valuation multiple is; that's
# exactly what the real comps table screenshot this was built from
# shows too (blank Market Data / Financial Data cells on those rows).
_COMPARABLES_MULTIPLE_COLUMNS = ["EV/Sales", "EV/EBITDA", "EV/EBIT", "P/E"]

# Beta gets an Average too (a plain arithmetic mean, same as the four
# multiples above), but no Median -- the owner only asked for the average,
# and it isn't part of the original screenshot's Valuation block, so it
# gets its own small list rather than joining _COMPARABLES_MULTIPLE_COLUMNS
# (which drives BOTH Average and Median).
_COMPARABLES_AVERAGE_ONLY_COLUMNS = ["Beta"]


def get_market_data(ticker: str) -> dict[str, float | None]:
    """Live market data for one ticker, from Finviz: current share
    price, market capitalization, beta, and Finviz's own P/E, P/B, P/S.
    finvizfinance's raw=False option converts Finviz's formatted page
    text ("168.04B", "4.02%") into plain floats for us, so every value
    here is already a number (or None if Finviz didn't have it).

    Finviz isn't a documented API -- finvizfinance works by reading
    finviz.com's own quote page, so ANY failure here (bad ticker,
    finviz.com being briefly unreachable, finviz changing their page
    layout) gets caught broadly and turned into one clear
    MarketDataError, rather than leaking a scraping-library-specific
    exception type up into app.py."""
    try:
        quote = _FinvizQuote(ticker)
        fundament = quote.ticker_fundament(raw=False)
    except Exception as e:  # noqa: BLE001 -- deliberately broad, see docstring above
        raise MarketDataError(f"Couldn't get Finviz market data for '{ticker}': {e}") from e

    return {
        "Price": fundament.get("Price"),
        "Market Cap": fundament.get("Market Cap"),
        "Beta": fundament.get("Beta"),
        "P/E": fundament.get("P/E"),
        "P/B": fundament.get("P/B"),
        "P/S": fundament.get("P/S"),
    }


def _company_period_is_annual_only(cik: str) -> bool:
    """True when this company's most recently available quarter is
    really a full fiscal year total -- either because their latest
    filing is a 10-K with no 10-Q having followed it yet, or because
    that period only exists as a DERIVED value (see _quarterly_points'
    year-to-date subtraction) rather than a directly reported discrete
    quarter. Either way, a "quarter" built from it actually spans more
    than three months. build_comparables_table() star-marks a
    company's name when this is true (Charter Section 5)."""
    company_facts = get_company_facts(cik)
    revenue_item = next(item for item in STATEMENTS["Income Statement"] if item.label == "Total revenue")

    points: dict[str, dict] = {}
    for tag in revenue_item.tags:
        entries = _facts_for_tag(company_facts, tag, unit=revenue_item.unit)
        for end, point in _quarterly_points(entries, revenue_item.kind).items():
            points.setdefault(end, point)

    if not points:
        return False

    latest_end = max(points, key=lambda end: pd.Timestamp(end))
    latest_point = points[latest_end]
    return bool(latest_point.get("derived")) or latest_point.get("form") == "10-K"


def _ttm_sum(df: pd.DataFrame, label: str) -> float | None:
    """Sum of a duration-type row's available quarters in `df`, which
    is expected to already be a build_statement(..., n_periods=4)
    result -- so this sums up to the trailing four reported quarters.
    A company with fewer than four quarters of data (a recent IPO, or
    a gap our tag coverage hasn't caught yet -- see
    TAG_COVERAGE_GUIDE.md) sums whatever it has rather than padding the
    rest with a guess, which understates a true trailing-twelve-months
    figure; that's a known, honest limitation, not a bug."""
    if label not in df.index:
        return None
    # Fixed v1.18: since Tier 7 (v1.10), a quarterly Income/Cash Flow
    # build_statement() result carries its own "TTM" column. Summing
    # every column then counted each quarter twice (MSFT revenue came
    # out $692.9B instead of $346.4B), doubling Comparables' Sales /
    # EBIT / EBITDA / Earnings and halving every multiple. Use that
    # column when it's there -- it's the same trailing-four-quarter sum.
    if "TTM" in df.columns:
        ttm = df.loc[label, "TTM"]
        return None if pd.isna(ttm) else float(ttm)
    values = df.loc[label].dropna()
    if values.empty:
        return None
    return float(values.sum())


def comparables_field_formats() -> dict[str, str]:
    """Maps each build_comparables_table() column to a display-format
    hint: 'price' ($/share, 2 decimals), 'dollar_m' (a dollar figure
    shown in millions -- the standard way a comps table is presented;
    nobody prints a market cap out to the individual dollar), 'beta'
    (a plain two-decimal number, e.g. "0.98" -- betas are already a
    small unitless ratio, so unlike 'multiple' there's no 'x' suffix),
    or 'multiple' (one decimal place plus an 'x' suffix, e.g. "14.1x")."""
    formats = {"Price": "price", "Beta": "beta"}
    for col in ["Market Cap", "EV", "Sales", "EBITDA", "EBIT", "Earnings"]:
        formats[col] = "dollar_m"
    for col in _COMPARABLES_MULTIPLE_COLUMNS:
        formats[col] = "multiple"
    return formats


# v1.29: how far back (in quarters) valuation callers may look for a
# balance sheet that reports long-term debt.
DEBT_LOOKBACK_PERIODS = 5


def valuation_balance_sheet(cik: str) -> tuple[pd.DataFrame, str | None]:
    """The balance sheet valuation should use: a one-column table (tag
    provenance in .attrs kept) plus a note when it isn't the newest one.

    Normally that's the latest quarter. But some companies tag long-term
    debt in their 10-Qs only under company-specific extension tags, which
    SEC's companyfacts API doesn't carry -- CVX's latest quarter shows just
    $0.7B of short-term borrowings against $43.9B of debt at its 10-K. When
    the newest balance sheet reports no long-term debt at all while one
    within the last year does, the latest complete balance sheet is used
    instead -- one date for debt, cash and equity alike -- and the note
    says so."""
    df = build_statement(cik, "Balance Sheet", n_periods=DEBT_LOOKBACK_PERIODS)
    if not len(df.columns):
        return df, None
    newest = df.columns[0]
    col, note = newest, None
    if "Long-term debt" in df.index and pd.isnull(df.loc["Long-term debt", newest]):
        reported = [c for c in df.columns if not pd.isnull(df.loc["Long-term debt", c])]
        if reported:
            col = reported[0]
            note = (
                f"Balance sheet (debt, cash, equity) as of {col}: the latest one ({newest}) reports no "
                "long-term debt under a standard XBRL tag -- likely a company-specific tag SEC's free "
                "data doesn't carry -- so the latest complete balance sheet is used."
            )
    out = df[[col]].copy()
    out.attrs = {
        SOURCES_KEY: {col: df.attrs.get(SOURCES_KEY, {}).get(col, {})},
        DEBT_NOTES_KEY: {k: {c: n for c, n in v.items() if c == col} for k, v in df.attrs.get(DEBT_NOTES_KEY, {}).items()},
        "valuation_note": note,
    }
    return out, note


def _fetch_comparable_row(ticker: str) -> tuple[str, dict[str, float | None]]:
    """One ticker's worth of build_comparables_table() work, boiled
    down to the (display name, row dict) pair that goes straight into
    its `rows` dict -- every SEC EDGAR lookup plus the one Finviz call
    for a single company. Split out into its own function (Tier 5) so
    build_comparables_table() can run one of these per ticker on its
    own worker thread instead of one ticker at a time: ticker #2's
    network round trips don't have to wait for ticker #1's to finish
    before even starting. Raises the exact same SecEdgarError /
    MarketDataError / generic Exception it always did when something
    goes wrong for this one ticker -- build_comparables_table() is
    what catches that and turns it into one more entry in its `errors`
    dict, same as before this was split out."""
    cik = get_cik_for_ticker(ticker)
    name = company_name(cik) or ticker
    if _company_period_is_annual_only(cik):
        name = f"{name} *"

    income_df = build_statement(cik, "Income Statement", n_periods=4)
    cash_flow_df = build_statement(cik, "Cash Flow Statement", n_periods=4)
    balance_df, debt_note = valuation_balance_sheet(cik)
    if debt_note:
        name = f"{name} †"  # balance sheet from an earlier period -- see the tab's footnote

    sales = _ttm_sum(income_df, "Total revenue")
    ebit = _ttm_sum(income_df, "Operating income")
    if ebit is None:
        # v1.29: same rebuild the Valuation tab uses -- companies that never
        # tag an operating income line (CVX, XOM, IBM) get EBIT = pre-tax
        # income + interest expense.
        pretax = _ttm_sum(income_df, "Income before taxes")
        interest = _ttm_sum(income_df, "Interest expense")
        if pretax is not None:
            ebit = pretax + (interest or 0.0)
    earnings = _ttm_sum(income_df, "Net income")
    d_and_a = _ttm_sum(cash_flow_df, "Depreciation and amortization")
    ebitda = ebit + d_and_a if ebit is not None and d_and_a is not None else None

    latest_bs_col = balance_df.columns[0] if len(balance_df.columns) else None
    total_debt = balance_df.loc["Total debt", latest_bs_col] if latest_bs_col is not None else None
    cash = (
        balance_df.loc["Cash and cash equivalents", latest_bs_col]
        if latest_bs_col is not None
        else None
    )
    if pd.isnull(total_debt):
        total_debt = None
    if pd.isnull(cash):
        cash = None

    market = get_market_data(ticker)
    price = market.get("Price")
    market_cap = market.get("Market Cap")
    beta = market.get("Beta")

    ev = market_cap + (total_debt or 0.0) - (cash or 0.0) if market_cap is not None else None

    row = {
        "Price": price,
        "Market Cap": market_cap,
        "EV": ev,
        "Sales": sales,
        "EBITDA": ebitda,
        "EBIT": ebit,
        "Earnings": earnings,
        "Beta": beta,
        "EV/Sales": _safe_div(ev, sales),
        "EV/EBITDA": _safe_div(ev, ebitda),
        "EV/EBIT": _safe_div(ev, ebit),
        "P/E": _safe_div(market_cap, earnings),
    }
    return name, row


def build_comparables_table(tickers: list[str]) -> tuple[pd.DataFrame, dict[str, str]]:
    """The Comparables Analysis table: Price / Market Cap / EV / Sales /
    EBITDA / EBIT / Earnings / Beta / EV-Sales / EV-EBITDA / EV-EBIT /
    P-E for up to MAX_COMPARABLES_TICKERS tickers, plus Average and
    Median summary rows over the four valuation-multiple columns (and
    an Average-only row for Beta) -- built to match a standard
    sell-side comps table exactly.

    Definitions (Charter Section 5 has the full writeup):
    - Sales / EBITDA / EBIT / Earnings are trailing-twelve-months (TTM)
      -- the sum of each company's own most recently reported four
      quarters, NOT a calendar-aligned year, so two companies with
      different fiscal year ends still compare fairly. EBITDA =
      Operating income + Depreciation and amortization; EBIT is
      treated as Operating income directly, the standard shorthand
      every comps table uses.
    - Price, Market Cap, and Beta come from Finviz (see the module
      docstring). EV (Enterprise Value -- some call it TEV, Total
      Enterprise Value, same thing) = Market Cap + Total debt - Cash
      and cash equivalents, with a missing debt or cash figure treated
      as $0 rather than leaving EV blank -- a company with no reported
      debt tag usually means it has none, not that the number is
      unknown.
    - P/E here is Market Cap / Earnings (TTM), computed from OUR OWN
      EDGAR-sourced earnings figure -- not Finviz's own P/E -- so it's
      built the same consistent way as the other three multiples. This
      can differ slightly from what Finviz's own quote page shows,
      which may use adjusted or forward EPS.
    - A company name gets a trailing " *" when its most recent period
      is really a full fiscal year (see _company_period_is_annual_only)
      -- its TTM figures still sum four real quarters, but the
      balance-sheet snapshot (Total debt, Cash) is as of that fiscal
      year-end, possibly a quarter or two stale.

    Tier 5: each ticker's lookups (_fetch_comparable_row) now run
    concurrently on their own worker thread (up to
    MAX_COMPARABLES_WORKERS at once) via concurrent.futures, rather
    than one ticker at a time -- a 10-ticker run no longer takes
    roughly ten times as long as a 1-ticker one. _throttle_http_request
    (see the HTTP plumbing near the top of this file) keeps the actual
    request rate to SEC under their fair-access guidance no matter how
    many workers are running at once.

    Returns (dataframe, errors) -- errors maps any ticker that failed
    (bad symbol, no SEC data, a Finviz lookup failure, ...) to a plain
    -English reason, with that ticker simply left out of the table
    rather than failing the whole request. One bad ticker in a list of
    ten should never cost you the other nine -- and that's still true
    now that they're all running at once: each worker thread's
    exception is caught and isolated on its own, same as the old
    sequential loop did one ticker at a time.
    """
    tickers = [t.strip().upper() for t in tickers if t.strip()]
    if len(tickers) > MAX_COMPARABLES_TICKERS:
        raise SecEdgarError(
            f"Comparables Analysis supports at most {MAX_COMPARABLES_TICKERS} tickers at a time "
            f"(got {len(tickers)})."
        )

    rows: dict[str, dict[str, float | None]] = {}
    errors: dict[str, str] = {}

    if tickers:
        successes: dict[str, tuple[str, dict[str, float | None]]] = {}
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=min(MAX_COMPARABLES_WORKERS, len(tickers))
        ) as executor:
            future_to_ticker = {executor.submit(_fetch_comparable_row, t): t for t in tickers}
            for future in concurrent.futures.as_completed(future_to_ticker):
                ticker = future_to_ticker[future]
                try:
                    successes[ticker] = future.result()
                except (SecEdgarError, MarketDataError) as e:
                    errors[ticker] = str(e)
                except Exception as e:  # noqa: BLE001 -- last-resort isolation, see docstring above
                    errors[ticker] = f"Unexpected error: {e}"

        # Rebuild in the order tickers were typed in, not completion
        # order -- which company's SEC/Finviz calls happen to finish
        # first on a given run has nothing to do with what order the
        # user wants to see them in, and the old sequential loop
        # always produced input order.
        for ticker in tickers:
            if ticker in successes:
                name, row = successes[ticker]
                rows[name] = row

    df = pd.DataFrame.from_dict(rows, orient="index", columns=COMPARABLES_COLUMNS)

    if not df.empty:
        summary: dict[str, dict[str, float | None]] = {"Average": {}, "Median": {}}
        for col in _COMPARABLES_MULTIPLE_COLUMNS:
            values = df[col].dropna()
            summary["Average"][col] = float(values.mean()) if not values.empty else None
            summary["Median"][col] = float(values.median()) if not values.empty else None
        for col in _COMPARABLES_AVERAGE_ONLY_COLUMNS:  # Beta: Average only, no Median
            values = df[col].dropna()
            summary["Average"][col] = float(values.mean()) if not values.empty else None
        for label in ("Average", "Median"):
            df.loc[label] = {col: summary[label].get(col) for col in COMPARABLES_COLUMNS}

    return df, errors


if __name__ == "__main__":
    # A quick manual smoke test you can run directly:
    #   python sec_edgar.py META
    import sys

    ticker = sys.argv[1] if len(sys.argv) > 1 else "META"
    cik = get_cik_for_ticker(ticker)
    print(f"{ticker} -> CIK {cik} ({company_name(cik)})")
    for stmt in STATEMENTS:
        print(f"\n=== {stmt} ===")
        print(build_statement(cik, stmt))

    # Comparables Analysis smoke test -- pass a few tickers to try it,
    # e.g.: python sec_edgar.py META GOOG AMZN MSFT ORCL NVDA
    if len(sys.argv) > 2:
        print("\n=== Comparables Analysis ===")
        comps_df, comps_errors = build_comparables_table(sys.argv[1:])
        print(comps_df)
        if comps_errors:
            print("\nSkipped tickers:")
            for bad_ticker, reason in comps_errors.items():
                print(f"  {bad_ticker}: {reason}")
