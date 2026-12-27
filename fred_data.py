"""
fred_data.py
============

Tier 6b: the FRED (Federal Reserve Bank of St. Louis) data layer for the
Valuation Engine -- the risk-free rate and corporate credit spreads that
Cost of Debt (6c) and Cost of Equity / WACC (6d) are built on.

Like sec_edgar.py, this file knows nothing about Streamlit: it fetches,
caches, and parses, and is testable offline on its own.

**No API key needed.** FRED's official API (api.stlouisfed.org) requires a
key passed as a URL parameter; FRED's public CSV download -- the same link
behind the "Download CSV" button on every FRED series page -- serves the
same daily data with no key and no signup:

    https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10

That keeps the project's "free tools, no paid or signup keys" principle
(CLAUDE.md 1.2) intact. If that download link ever changes, the official
API is a drop-in replacement for _get_csv_text() below.

Units: FRED publishes both Treasury yields and ICE BofA option-adjusted
spreads (OAS) in PERCENT (5.02 means 5.02%; an OAS of 1.21 means 121
basis points). This module's helpers return DECIMALS (0.0502, 0.0121),
ready for WACC math, and always alongside the "as of" date of the
observation they came from.

Licensing note: ICE BofA index data on FRED is limited to roughly the last
three years of history (FRED's licence with ICE). Plenty for a CURRENT
spread, which is all the Valuation Engine needs.

Try it:  python fred_data.py
"""

from __future__ import annotations

import io
import os
import time
from dataclasses import dataclass

import pandas as pd
import requests

import config


class FredError(Exception):
    """A plain-English problem fetching or reading FRED data."""


FRED_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
# FRED doesn't require identification the way SEC does -- and its download
# endpoint's firewall silently drops unfamiliar User-Agent strings (verified
# 2026-12-27: "financial-terminal/1.0" was refused, while the standard
# python-requests and curl agents got HTTP 200). So send requests' own
# default User-Agent: honest about what's calling, and no personal details.
_HEADERS: dict[str, str] = {}

# Same 12-hour cache as the SEC data. FRED's daily series update once a
# business day, so a fresher cache wouldn't buy anything.
_CACHE_TTL_SECONDS = config.CACHE_TTL_SECONDS

_MAX_HTTP_ATTEMPTS = 3
_BACKOFF_BASE_SECONDS = 2.0


# ---------------------------------------------------------------------------
# Series catalogue
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FredSeries:
    series_id: str
    label: str


# 10-year US Treasury constant-maturity yield: the risk-free rate CAPM and
# the Credit Spread Sensitivity matrix both start from (charter Tier 6).
RISK_FREE_10Y = FredSeries("DGS10", "10-Year Treasury yield")

# ICE BofA US corporate option-adjusted spreads, one series per rating
# bucket -- the "rating-tier OAS spread" in the charter's
# Credit Spread Sensitivity matrix (risk-free + Country Risk Premium +
# rating-tier OAS). Ordered from safest to riskiest on purpose: 6c's
# synthetic-rating lookup walks this list in order.
OAS_BY_RATING: list[tuple[str, FredSeries]] = [
    ("AAA", FredSeries("BAMLC0A1CAAA", "ICE BofA AAA US Corporate OAS")),
    ("AA", FredSeries("BAMLC0A2CAA", "ICE BofA AA US Corporate OAS")),
    ("A", FredSeries("BAMLC0A3CA", "ICE BofA Single-A US Corporate OAS")),
    ("BBB", FredSeries("BAMLC0A4CBBB", "ICE BofA BBB US Corporate OAS")),
    ("BB", FredSeries("BAMLH0A1HYBB", "ICE BofA BB US High Yield OAS")),
    ("B", FredSeries("BAMLH0A2HYB", "ICE BofA Single-B US High Yield OAS")),
    ("CCC & lower", FredSeries("BAMLH0A3HYC", "ICE BofA CCC & Lower US High Yield OAS")),
]

# Blended investment-grade and high-yield spreads -- a quick read on the
# overall credit market, not used in any per-company calculation.
OAS_BLENDED: list[tuple[str, FredSeries]] = [
    ("Investment grade", FredSeries("BAMLC0A0CM", "ICE BofA US Corporate Index OAS")),
    ("High yield", FredSeries("BAMLH0A0HYM2", "ICE BofA US High Yield Index OAS")),
]


# ---------------------------------------------------------------------------
# Fetch + cache
# ---------------------------------------------------------------------------

def _cache_path(series_id: str) -> str:
    os.makedirs(config.CACHE_DIR, exist_ok=True)
    return os.path.join(config.CACHE_DIR, f"fred_{series_id}.csv")


def _get_csv_text(series_id: str) -> str:
    """Download one FRED series as CSV text, via the same kind of on-disk
    cache sec_edgar._get_json uses. Retries a network error or FRED 5xx/429
    with backoff; every failure that reaches the caller is a FredError."""
    path = _cache_path(series_id)
    if os.path.exists(path) and (time.time() - os.path.getmtime(path)) < _CACHE_TTL_SECONDS:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()

    url = FRED_CSV_URL.format(series_id=series_id)
    last_error = ""
    for attempt in range(_MAX_HTTP_ATTEMPTS):
        is_last_attempt = attempt == _MAX_HTTP_ATTEMPTS - 1
        try:
            resp = requests.get(url, headers=_HEADERS, timeout=30)
        except requests.exceptions.RequestException as e:
            last_error = str(e)
            if not is_last_attempt:
                time.sleep(_BACKOFF_BASE_SECONDS * (2**attempt))
                continue
            raise FredError(
                f"Couldn't reach FRED after {_MAX_HTTP_ATTEMPTS} attempts -- a network problem "
                f"on this machine, or FRED itself being down. Last error: {last_error}."
            ) from e

        if resp.status_code == 404:
            raise FredError(f"FRED has no series '{series_id}' (HTTP 404).")
        if resp.status_code == 429 or resp.status_code >= 500:
            last_error = f"HTTP {resp.status_code}"
            if not is_last_attempt:
                time.sleep(_BACKOFF_BASE_SECONDS * (2**attempt))
                continue
            raise FredError(
                f"FRED returned {last_error} for '{series_id}' after {_MAX_HTTP_ATTEMPTS} "
                f"attempts -- FRED's own systems are busy or down, not a bug here. Try again shortly."
            )
        if resp.status_code != 200:
            raise FredError(f"FRED returned unexpected HTTP {resp.status_code} for '{series_id}'.")

        text = resp.text
        # A bad series ID sometimes comes back as an HTML error page with
        # status 200 rather than a 404 -- don't cache or parse that.
        if not text.lstrip().lower().startswith("observation_date"):
            raise FredError(f"FRED didn't return CSV data for '{series_id}' -- check the series ID.")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return text

    raise FredError(f"Couldn't fetch '{series_id}' from FRED: {last_error}")  # unreachable


def parse_fred_csv(text: str, series_id: str) -> pd.Series:
    """Parse FRED's CSV download into a float Series indexed by date
    (oldest first), dropping the blank rows FRED leaves on market holidays.
    Values stay in FRED's own units (percent)."""
    try:
        df = pd.read_csv(io.StringIO(text), na_values=["", "."])
    except Exception as e:  # malformed text -- report it plainly
        raise FredError(f"Couldn't read FRED's CSV for '{series_id}': {e}") from e
    if df.shape[1] < 2:
        raise FredError(f"FRED's CSV for '{series_id}' has no value column.")
    date_col, value_col = df.columns[0], df.columns[1]
    series = pd.Series(
        pd.to_numeric(df[value_col], errors="coerce").values,
        index=pd.to_datetime(df[date_col]),
        name=series_id,
    )
    return series.dropna().sort_index()


def get_series(series_id: str) -> pd.Series:
    """One FRED series, in percent, indexed by date (oldest first)."""
    return parse_fred_csv(_get_csv_text(series_id), series_id)


# ---------------------------------------------------------------------------
# Valuation-ready helpers (decimals, with as-of dates)
# ---------------------------------------------------------------------------

def latest_value(series_id: str) -> tuple[str, float]:
    """(as-of date 'YYYY-MM-DD', value as a DECIMAL) for the most recent
    real observation -- e.g. ('2026-12-22', 0.0502) for DGS10 at 5.02%."""
    series = get_series(series_id)
    if series.empty:
        raise FredError(f"FRED series '{series_id}' has no observations.")
    as_of = series.index[-1].strftime("%Y-%m-%d")
    return as_of, float(series.iloc[-1]) / 100.0


def risk_free_rate() -> tuple[str, float]:
    """The current 10-year Treasury yield, as (as-of date, decimal)."""
    return latest_value(RISK_FREE_10Y.series_id)


def credit_spreads() -> pd.DataFrame:
    """Current ICE BofA OAS for every rating bucket, safest first.

    Columns: 'Series' (FRED ID), 'OAS' (decimal), 'As of' (date).
    One rating's fetch failing doesn't sink the whole table -- that row
    just comes back blank, mirroring the per-ticker error
    isolation in Comparables Analysis. (pandas stores that blank as NaN --
    check it with pd.isna(), not `is None`.)"""
    rows = []
    for rating, series in OAS_BY_RATING:
        try:
            as_of, oas = latest_value(series.series_id)
        except FredError:
            as_of, oas = None, None
        rows.append({"Rating": rating, "Series": series.series_id, "OAS": oas, "As of": as_of})
    return pd.DataFrame(rows).set_index("Rating")


if __name__ == "__main__":
    as_of, rf = risk_free_rate()
    print(f"{RISK_FREE_10Y.label}: {rf:.2%} (as of {as_of})\n")
    print("ICE BofA US corporate option-adjusted spreads:")
    table = credit_spreads()
    for rating, row in table.iterrows():
        oas = "n/a" if pd.isna(row["OAS"]) else f"{row['OAS'] * 10_000:,.0f} bps"
        print(f"  {rating:<12} {oas:>10}   ({row['Series']}, as of {row['As of']})")
