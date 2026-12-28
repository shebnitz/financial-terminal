"""Analyst consensus on financial drivers (Tier 9d) -- not buy/sell/hold.

What the DCF needs from the Street, each with its source, date, analyst
count and low/high range:

    revenue growth, next year   = Rev FY+1 / Rev FY0 - 1
    5-year revenue CAGR         = (Rev FY+5 / Rev FY0)^(1/5) - 1
    operating margin at t+5     = EBIT FY+5 / Rev FY+5

FY0 is the company's last reported fiscal year, from SEC EDGAR (10-K), so
the growth is measured from the audited base, and the estimates are lined
up by fiscal year end (MSFT's year ends in June, NVDA's in January).

Sources:
  * Financial Modeling Prep (free plan; the API key is injected by the
    environment's network proxy, never stored here) -- annual estimates of
    revenue, EBIT, EBITDA, net income and EPS, with low / high / average and
    analyst counts. The free plan covers large US companies only.
  * Manual entry -- e.g. Koyfin's figures keyed in by the owner.
  * Finviz -- "EPS next 5Y" (expected EPS growth), shown for context.

Street EBIT is usually *adjusted* (non-GAAP); SEC operating income is GAAP.
`street_vs_gaap` compares the two for the last reported year so the gap is
visible, not hidden.

Every fetch is also written to a dated snapshot so estimate revisions can be
charted over time (`history`).

No Streamlit imports. `python consensus.py MSFT` prints the consensus.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
from dataclasses import dataclass, field

import pandas as pd
import requests

import config
import sec_edgar

FMP_URL = "https://financialmodelingprep.com/stable/analyst-estimates"
_CACHE_TTL_SECONDS = 24 * 3600
HISTORY_DIR = os.path.join(config.CACHE_DIR, "consensus_history")


class ConsensusError(Exception):
    pass


@dataclass
class Estimate:
    """One fiscal year's consensus, dollars in dollars."""

    fiscal_year_end: str  # YYYY-MM-DD
    revenue: float | None
    revenue_low: float | None = None
    revenue_high: float | None = None
    ebit: float | None = None
    ebit_low: float | None = None
    ebit_high: float | None = None
    eps: float | None = None
    analysts_revenue: int | None = None
    analysts_eps: int | None = None


@dataclass
class Consensus:
    ticker: str
    source: str
    as_of: str
    fy0_end: str  # last reported fiscal year (SEC)
    fy0_revenue: float
    fy0_ebit: float | None  # SEC operating income (GAAP)
    estimates: list[Estimate]  # FY+1, FY+2, ... in order
    street_fy0: Estimate | None = None  # the Street's estimate for FY0, if given
    finviz_eps_next_5y: float | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def years(self) -> int:
        return len(self.estimates)

    def revenue_growth_next_year(self) -> float | None:
        if not self.estimates or not self.estimates[0].revenue:
            return None
        return self.estimates[0].revenue / self.fy0_revenue - 1

    def revenue_cagr(self) -> tuple[float | None, int]:
        """(CAGR to the furthest year with revenue, number of years)."""
        for k in range(len(self.estimates), 0, -1):
            r = self.estimates[k - 1].revenue
            if r and r > 0 and self.fy0_revenue > 0:
                return (r / self.fy0_revenue) ** (1 / k) - 1, k
        return None, 0

    def operating_margin_final(self) -> tuple[float | None, int]:
        """(EBIT / revenue in the furthest year with both, which year)."""
        for k in range(len(self.estimates), 0, -1):
            e = self.estimates[k - 1]
            if e.revenue and e.ebit is not None:
                return e.ebit / e.revenue, k
        return None, 0

    def street_vs_gaap(self) -> float | None:
        """Street EBIT for FY0 / SEC GAAP operating income for FY0, minus 1."""
        if self.street_fy0 is None or self.street_fy0.ebit is None or not self.fy0_ebit:
            return None
        return self.street_fy0.ebit / self.fy0_ebit - 1

    def dcf_drivers(self) -> dict:
        """What the DCF uses: growth next year, CAGR for years 2-5 implied
        by the 5-year CAGR, and the target margin with its year."""
        g1 = self.revenue_growth_next_year()
        cagr, n = self.revenue_cagr()
        out = {"revenue_growth_next_year": g1, "revenue_cagr": cagr, "cagr_years": n}
        if g1 is not None and cagr is not None and n >= 2:
            out["revenue_cagr_2_5"] = ((1 + cagr) ** n / (1 + g1)) ** (1 / (n - 1)) - 1
        else:
            out["revenue_cagr_2_5"] = None
        m, year = self.operating_margin_final()
        out["target_operating_margin"], out["margin_year"] = m, year
        return out

    def frame(self) -> pd.DataFrame:
        """Year-by-year table: FY0 (SEC actual) then the Street's FY+k."""
        rows = [{
            "Year": "FY0 (actual, SEC)", "Fiscal year end": self.fy0_end,
            "Revenue": self.fy0_revenue, "Revenue low": None, "Revenue high": None,
            "Growth": None, "EBIT": self.fy0_ebit,
            "Operating margin": (self.fy0_ebit / self.fy0_revenue) if self.fy0_ebit is not None else None,
            "EPS": None, "Analysts (revenue)": None,
        }]
        prev = self.fy0_revenue
        for k, e in enumerate(self.estimates, start=1):
            rows.append({
                "Year": f"FY+{k}", "Fiscal year end": e.fiscal_year_end,
                "Revenue": e.revenue, "Revenue low": e.revenue_low, "Revenue high": e.revenue_high,
                "Growth": (e.revenue / prev - 1) if (e.revenue and prev) else None,
                "EBIT": e.ebit,
                "Operating margin": (e.ebit / e.revenue) if (e.revenue and e.ebit is not None) else None,
                "EPS": e.eps, "Analysts (revenue)": e.analysts_revenue,
            })
            prev = e.revenue
        return pd.DataFrame(rows)

    def summary(self) -> pd.DataFrame:
        d = self.dcf_drivers()
        cagr, n = d["revenue_cagr"], d["cagr_years"]
        m, year = d["target_operating_margin"], d["margin_year"]
        first = self.estimates[0] if self.estimates else None
        rows = [
            ("Revenue growth, next year", d["revenue_growth_next_year"], "Rev FY+1 / Rev FY0 - 1",
             first.analysts_revenue if first else None),
            (f"Revenue CAGR, {n} years", cagr, f"(Rev FY+{n} / Rev FY0)^(1/{n}) - 1",
             self.estimates[n - 1].analysts_revenue if n else None),
            ("Implied revenue CAGR, years 2-5", d["revenue_cagr_2_5"],
             f"((1 + CAGR)^{n} / (1 + g1))^(1/{n - 1}) - 1" if n >= 2 else "", None),
            (f"Operating margin, FY+{year}", m, f"EBIT FY+{year} / Rev FY+{year}",
             self.estimates[year - 1].analysts_revenue if year else None),
            ("Street EBIT vs GAAP operating income (FY0)", self.street_vs_gaap(),
             "Street FY0 EBIT / SEC FY0 operating income - 1", None),
            ("Finviz EPS growth, next 5 years", self.finviz_eps_next_5y, "Finviz 'EPS next 5Y'", None),
        ]
        return pd.DataFrame(rows, columns=["Driver", "Value", "Formula", "Analysts"])


# ---------------------------------------------------------------------------
# SEC base year
# ---------------------------------------------------------------------------

def sec_base_year(ticker: str) -> tuple[str, float, float | None]:
    """(fiscal year end, revenue, operating income) of the last 10-K."""
    df = sec_edgar.build_statement(sec_edgar.get_cik_for_ticker(ticker), "Income Statement", 3,
                                   period_type="annual")
    for col in df.columns:  # newest first
        rev = df.at["Total revenue", col] if "Total revenue" in df.index else None
        if rev is not None and not pd.isna(rev):
            ebit = df.at["Operating income", col] if "Operating income" in df.index else None
            return str(col), float(rev), (None if ebit is None or pd.isna(ebit) else float(ebit))
    raise ConsensusError(f"{ticker}: no annual revenue in SEC data, so there's no base year for the consensus.")


# ---------------------------------------------------------------------------
# Financial Modeling Prep
# ---------------------------------------------------------------------------

def _num(v):
    return None if v is None else float(v)


def parse_fmp(rows: list[dict]) -> list[Estimate]:
    out = []
    for r in rows:
        out.append(Estimate(
            fiscal_year_end=str(r["date"])[:10],
            revenue=_num(r.get("revenueAvg")), revenue_low=_num(r.get("revenueLow")),
            revenue_high=_num(r.get("revenueHigh")),
            ebit=_num(r.get("ebitAvg")), ebit_low=_num(r.get("ebitLow")), ebit_high=_num(r.get("ebitHigh")),
            eps=_num(r.get("epsAvg")),
            analysts_revenue=r.get("numAnalystsRevenue"), analysts_eps=r.get("numAnalystsEps"),
        ))
    return sorted(out, key=lambda e: e.fiscal_year_end)


def fetch_fmp_estimates(ticker: str) -> tuple[list[Estimate], str]:
    """Annual estimates from FMP, cached a day. Returns (estimates, as-of
    date). The key is added by the network proxy; FMP_API_KEY, if set
    locally, is sent as the same header."""
    os.makedirs(config.CACHE_DIR, exist_ok=True)
    path = os.path.join(config.CACHE_DIR, f"fmp_estimates_{ticker.upper()}.json")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < _CACHE_TTL_SECONDS:
        with open(path) as f:
            rows = json.load(f)
        as_of = dt.date.fromtimestamp(os.path.getmtime(path)).isoformat()
        return parse_fmp(rows), as_of
    headers = {}
    if os.environ.get("FMP_API_KEY"):
        headers["apikey"] = os.environ["FMP_API_KEY"]
    try:
        resp = requests.get(FMP_URL, params={"symbol": ticker.upper(), "period": "annual", "limit": 10},
                            headers=headers, timeout=30)
    except requests.exceptions.RequestException as e:
        raise ConsensusError(f"Couldn't reach Financial Modeling Prep: {e}") from e
    if resp.status_code == 402:
        raise ConsensusError(f"{ticker}: not covered by Financial Modeling Prep's free plan -- "
                             "enter the consensus by hand instead.")
    if resp.status_code in (401, 403):
        raise ConsensusError("Financial Modeling Prep refused the request -- the API key is missing or invalid. "
                             "Running locally? Put FMP_API_KEY=<your key> in .env.")
    if resp.status_code != 200:
        raise ConsensusError(f"Financial Modeling Prep returned HTTP {resp.status_code}.")
    try:
        rows = resp.json()
    except ValueError as e:
        raise ConsensusError("Financial Modeling Prep returned something that isn't JSON.") from e
    if not isinstance(rows, list) or not rows:
        raise ConsensusError(f"{ticker}: Financial Modeling Prep has no estimates.")
    with open(path, "w") as f:
        json.dump(rows, f)
    return parse_fmp(rows), dt.date.today().isoformat()


def finviz_eps_next_5y(ticker: str) -> float | None:
    try:
        from finvizfinance.quote import finvizfinance
        v = finvizfinance(ticker).ticker_fundament().get("EPS next 5Y")
        return float(str(v).rstrip("%")) / 100 if v not in (None, "-", "") else None
    except Exception:  # noqa: BLE001 -- context only; never block the consensus
        return None


def align(estimates: list[Estimate], fy0_end: str) -> tuple[list[Estimate], Estimate | None, list[str]]:
    """Split into (FY+1.., the estimate for FY0 itself, notes), matching
    fiscal years by date. Estimates within ~4 months of an expected year end
    count as that year (FMP sometimes dates a year by its last month)."""
    notes = []
    fy0 = dt.date.fromisoformat(fy0_end)
    future, street_fy0 = [], None
    for e in estimates:
        d = dt.date.fromisoformat(e.fiscal_year_end)
        years = round((d - fy0).days / 365.25)
        off = abs((d - fy0).days - years * 365.25)
        if off > 120:
            notes.append(f"Estimate dated {e.fiscal_year_end} doesn't line up with the fiscal year ending "
                         f"{fy0_end}; skipped.")
            continue
        if years == 0:
            street_fy0 = e
        elif years > 0:
            future.append((years, e))
    future.sort(key=lambda t: t[0])
    out, expected = [], 1
    for years, e in future:
        if years != expected:
            notes.append(f"No estimate for FY+{expected}; the series stops at FY+{expected - 1}.")
            break
        out.append(e)
        expected += 1
    return out[:5], street_fy0, notes


def fmp_consensus(ticker: str, base=None) -> Consensus:
    fy0_end, rev0, ebit0 = base or sec_base_year(ticker)
    estimates, as_of = fetch_fmp_estimates(ticker)
    future, street_fy0, notes = align(estimates, fy0_end)
    if not future:
        raise ConsensusError(f"{ticker}: Financial Modeling Prep has no estimates beyond FY0 ({fy0_end}).")
    c = Consensus(ticker.upper(), "Financial Modeling Prep (analyst estimates)", as_of, fy0_end, rev0, ebit0,
                  future, street_fy0, finviz_eps_next_5y(ticker), notes)
    if c.years < 5:
        c.notes.append(f"Estimates reach FY+{c.years} only; the CAGR and margin use that year.")
    gap = c.street_vs_gaap()
    if gap is not None and abs(gap) > 0.05:
        c.notes.append(f"The Street's FY0 EBIT is {gap:+.0%} vs SEC GAAP operating income -- Street EBIT is likely "
                       "adjusted (non-GAAP), so the target margin reads high against a GAAP base year.")
    save_snapshot(c)
    return c


def manual_consensus(ticker: str, revenues: list[float | None], ebit_final: float | None = None,
                     analysts: int | None = None, source: str = "Manual entry", base=None,
                     as_of: str | None = None) -> Consensus:
    """Consensus keyed in by hand (e.g. from Koyfin): revenue FY+1..FY+n in
    dollars (None to skip a year), EBIT for the last year given."""
    fy0_end, rev0, ebit0 = base or sec_base_year(ticker)
    fy0 = dt.date.fromisoformat(fy0_end)
    est = []
    for k, r in enumerate(revenues, start=1):
        if r is None:
            break
        est.append(Estimate(fy0.replace(year=fy0.year + k).isoformat(), float(r), analysts_revenue=analysts))
    if not est:
        raise ConsensusError("Enter at least next year's revenue.")
    if ebit_final is not None:
        est[-1].ebit = float(ebit_final)
    c = Consensus(ticker.upper(), source, as_of or dt.date.today().isoformat(), fy0_end, rev0, ebit0, est)
    save_snapshot(c)
    return c


# ---------------------------------------------------------------------------
# Dated snapshots, for estimate revisions
# ---------------------------------------------------------------------------

def save_snapshot(c: Consensus) -> None:
    os.makedirs(HISTORY_DIR, exist_ok=True)
    path = os.path.join(HISTORY_DIR, f"{c.ticker}.json")
    try:
        with open(path) as f:
            hist = json.load(f)
    except (OSError, ValueError):
        hist = []
    d = c.dcf_drivers()
    entry = {"date": c.as_of, "source": c.source, "fy0_end": c.fy0_end,
             "revenue_growth_next_year": d["revenue_growth_next_year"], "revenue_cagr": d["revenue_cagr"],
             "cagr_years": d["cagr_years"], "target_operating_margin": d["target_operating_margin"],
             "revenues": [e.revenue for e in c.estimates]}
    hist = [h for h in hist if not (h["date"] == entry["date"] and h["source"] == entry["source"])] + [entry]
    with open(path, "w") as f:
        json.dump(sorted(hist, key=lambda h: h["date"]), f, indent=1)


def history(ticker: str) -> pd.DataFrame:
    """Every saved snapshot for a ticker, oldest first."""
    try:
        with open(os.path.join(HISTORY_DIR, f"{ticker.upper()}.json")) as f:
            hist = json.load(f)
    except (OSError, ValueError):
        hist = []
    cols = ["date", "source", "fy0_end", "revenue_growth_next_year", "revenue_cagr", "cagr_years",
            "target_operating_margin"]
    return pd.DataFrame(hist, columns=cols + ["revenues"])[cols] if hist else pd.DataFrame(columns=cols)


if __name__ == "__main__":
    import sys

    for tk in sys.argv[1:] or ["MSFT"]:
        try:
            c = fmp_consensus(tk)
        except ConsensusError as e:
            print(f"{tk}: {e}")
            continue
        print(f"\n{tk} -- {c.source}, as of {c.as_of}; FY0 ends {c.fy0_end}")
        f = c.frame()
        for col in ("Revenue", "Revenue low", "Revenue high", "EBIT"):
            f[col] = f[col].map(lambda v: "" if v is None or pd.isna(v) else f"{v / 1e9:,.1f}B")
        for col in ("Growth", "Operating margin"):
            f[col] = f[col].map(lambda v: "" if v is None or pd.isna(v) else f"{v:.1%}")
        print(f.to_string(index=False))
        s = c.summary()
        s["Value"] = s["Value"].map(lambda v: "" if v is None or pd.isna(v) else f"{v:.2%}")
        print(s.to_string(index=False))
        for n in c.notes:
            print("  note:", n)
