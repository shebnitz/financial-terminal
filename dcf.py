"""Discounted cash flow valuation (Tier 9c): a replica of Aswath Damodaran's
FCFF model ("fcffsimpleginzu"), prefilled from SEC EDGAR, Tier 6's cost of
capital and Tier 9b's industry data -- every input overridable.

The model, year by year for ten years plus a terminal year:

    Revenue_t     = Revenue_{t-1} x (1 + g_t)
        g_1 = next year's growth; g_2..5 = the CAGR for years 2-5;
        g_6..10 step down linearly to the stable growth rate.
    EBIT_t        = Revenue_t x margin_t
        margin moves linearly from next year's margin to the target
        margin by the year of convergence, then stays there.
    Tax rate_t    = effective rate for years 1-5, moving linearly to the
                    marginal rate by year 10 (marginal in the terminal year).
    Reinvestment  = (Revenue_t - Revenue_{t-1}) / sales-to-capital
                    (one ratio for years 1-5, another for 6-10).
    FCFF_t        = EBIT_t x (1 - tax_t) - reinvestment_t
    Cost of capital: the initial WACC for years 1-5, moving linearly to the
                    terminal cost of capital by year 10.
    Terminal year: revenue grows at g; margin = target; tax = marginal;
                   reinvestment = g / RONIC x NOPAT (Damodaran: growth
                   needs reinvestment at the return on new capital).
    Terminal value = FCFF_11 / (terminal cost of capital - g)

    Value of operating assets = PV(FCFF 1-10) + PV(terminal value)
      adjusted for failure: x (1 - p) + p x distress proceeds
    Equity = operating assets - debt - minority interests + cash
             + non-operating assets;  minus options;  / shares.

No Streamlit imports. `python dcf.py MSFT` prints a valuation.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace

import pandas as pd

import damodaran_industry
import sec_edgar

YEARS = 10


class DcfError(Exception):
    pass


@dataclass
class DcfInputs:
    """Everything the model needs. Dollars in dollars, rates as decimals.
    `sources` says where each prefilled value came from; `stories` holds
    the owner's narrative for each driver (Damodaran: every number needs a
    story)."""

    ticker: str
    # Base year
    revenue: float
    ebit: float
    # Growth
    revenue_growth_next_year: float
    revenue_cagr_2_5: float
    # Profitability
    operating_margin_next_year: float
    target_operating_margin: float
    margin_convergence_year: int
    # Taxes
    effective_tax_rate: float
    marginal_tax_rate: float
    # Growth efficiency
    sales_to_capital_1_5: float
    sales_to_capital_6_10: float
    # Risk
    initial_cost_of_capital: float
    risk_free_rate: float
    terminal_growth: float
    terminal_cost_of_capital: float
    terminal_roic: float
    # Failure
    probability_of_failure: float = 0.0
    distress_proceeds_pct: float = 0.5  # of the value of operating assets (Damodaran: of book or fair value)
    # Bridge from operating assets to equity per share
    debt: float = 0.0
    minority_interests: float = 0.0
    cash: float = 0.0
    non_operating_assets: float = 0.0
    options_value: float = 0.0
    shares: float = 1.0
    price: float | None = None
    sources: dict[str, str] = field(default_factory=dict)
    stories: dict[str, str] = field(default_factory=dict)
    comparisons: dict[str, tuple] = field(default_factory=dict)  # input -> (company, industry, total market)

    def with_overrides(self, **kw) -> "DcfInputs":
        return replace(self, **kw)


@dataclass
class DcfResult:
    inputs: DcfInputs
    table: pd.DataFrame  # rows = line items, columns = Base, 1..10, Terminal
    pv_fcff: float
    terminal_value: float
    pv_terminal_value: float
    value_of_operating_assets_going_concern: float
    value_of_operating_assets: float  # after the failure adjustment
    value_of_equity: float
    value_of_common_equity: float  # after options
    value_per_share: float
    price: float | None
    notes: list[str] = field(default_factory=list)

    @property
    def upside(self) -> float | None:
        """Value / price - 1 (positive = the model says undervalued)."""
        if not self.price:
            return None
        return self.value_per_share / self.price - 1

    def bridge(self) -> pd.DataFrame:
        i = self.inputs
        rows = [
            ("PV of FCFF, years 1-10", self.pv_fcff, "sum of FCFF x cumulative discount factor"),
            ("Terminal value (end of year 10)", self.terminal_value, "FCFF_11 / (terminal cost of capital - g)"),
            ("PV of terminal value", self.pv_terminal_value, "terminal value x year-10 discount factor"),
            ("Value of operating assets (going concern)", self.value_of_operating_assets_going_concern, ""),
            ("Probability of failure", i.probability_of_failure, "your input"),
            ("Value of operating assets", self.value_of_operating_assets,
             "going concern x (1 - p) + p x distress proceeds"),
            ("- Debt", -i.debt, i.sources.get("debt", "")),
            ("- Minority interests", -i.minority_interests, i.sources.get("minority_interests", "")),
            ("+ Cash", i.cash, i.sources.get("cash", "")),
            ("+ Non-operating assets", i.non_operating_assets, i.sources.get("non_operating_assets", "")),
            ("Value of equity", self.value_of_equity, ""),
            ("- Value of options", -i.options_value, i.sources.get("options_value", "")),
            ("Value of equity in common stock", self.value_of_common_equity, ""),
            ("Shares outstanding", i.shares, i.sources.get("shares", "")),
            ("Estimated value per share", self.value_per_share, ""),
            ("Price", self.price, i.sources.get("price", "")),
            ("Value / price - 1", self.upside, "positive = undervalued on these assumptions"),
        ]
        return pd.DataFrame(rows, columns=["Item", "Value", "How"])


def growth_path(i: DcfInputs) -> list[float]:
    """g for years 1..10."""
    out = [i.revenue_growth_next_year] + [i.revenue_cagr_2_5] * 4
    for t in range(6, 11):
        out.append(i.revenue_cagr_2_5 - (i.revenue_cagr_2_5 - i.terminal_growth) * (t - 5) / 5)
    return out


def margin_path(i: DcfInputs) -> list[float]:
    """Operating margin for years 1..10: linear from next year's margin to
    the target by the convergence year (Damodaran's ginzu)."""
    n = max(1, int(i.margin_convergence_year))
    out = []
    for t in range(1, 11):
        if t >= n:
            out.append(i.target_operating_margin)
        else:
            out.append(i.operating_margin_next_year
                       + (i.target_operating_margin - i.operating_margin_next_year) * (t - 1) / (n - 1))
    return out


def tax_path(i: DcfInputs) -> list[float]:
    out = [i.effective_tax_rate] * 5
    for t in range(6, 11):
        out.append(i.effective_tax_rate + (i.marginal_tax_rate - i.effective_tax_rate) * (t - 5) / 5)
    return out


def cost_of_capital_path(i: DcfInputs) -> list[float]:
    out = [i.initial_cost_of_capital] * 5
    for t in range(6, 11):
        out.append(i.initial_cost_of_capital + (i.terminal_cost_of_capital - i.initial_cost_of_capital) * (t - 5) / 5)
    return out


def run_dcf(i: DcfInputs) -> DcfResult:
    if i.terminal_cost_of_capital <= i.terminal_growth:
        raise DcfError(f"Terminal cost of capital ({i.terminal_cost_of_capital:.2%}) must exceed stable growth "
                       f"({i.terminal_growth:.2%}), or the terminal value is infinite.")
    if i.sales_to_capital_1_5 <= 0 or i.sales_to_capital_6_10 <= 0:
        raise DcfError("Sales-to-capital ratios must be positive.")
    if i.terminal_roic <= 0:
        raise DcfError("Return on capital after year 10 must be positive.")
    if i.shares <= 0:
        raise DcfError("Shares outstanding must be positive.")
    notes: list[str] = []
    if i.terminal_growth > i.risk_free_rate + 1e-12:
        notes.append(f"Stable growth ({i.terminal_growth:.2%}) is above the risk-free rate ({i.risk_free_rate:.2%}); "
                     "Damodaran caps it there -- no firm can outgrow the economy forever.")

    g, m, tax, wacc = growth_path(i), margin_path(i), tax_path(i), cost_of_capital_path(i)
    revenue = [i.revenue]
    for t in range(10):
        revenue.append(revenue[-1] * (1 + g[t]))
    ebit = [i.ebit] + [revenue[t + 1] * m[t] for t in range(10)]
    nopat = [None] + [ebit[t + 1] * (1 - tax[t]) for t in range(10)]
    s2c = [i.sales_to_capital_1_5] * 5 + [i.sales_to_capital_6_10] * 5
    reinvest = [None] + [(revenue[t + 1] - revenue[t]) / s2c[t] for t in range(10)]
    fcff = [None] + [nopat[t] - reinvest[t] for t in range(1, 11)]
    cum = [1.0]
    for t in range(10):
        cum.append(cum[-1] * (1 + wacc[t]))
    df = [None] + [1 / cum[t] for t in range(1, 11)]
    pv = [None] + [fcff[t] * df[t] for t in range(1, 11)]

    rev_term = revenue[10] * (1 + i.terminal_growth)
    ebit_term = rev_term * i.target_operating_margin
    nopat_term = ebit_term * (1 - i.marginal_tax_rate)
    reinvest_term = i.terminal_growth / i.terminal_roic * nopat_term
    fcff_term = nopat_term - reinvest_term
    tv = fcff_term / (i.terminal_cost_of_capital - i.terminal_growth)
    pv_tv = tv * df[10]
    pv_sum = sum(pv[1:])
    op_gc = pv_sum + pv_tv
    op = op_gc * (1 - i.probability_of_failure) + i.probability_of_failure * i.distress_proceeds_pct * op_gc
    equity = op - i.debt - i.minority_interests + i.cash + i.non_operating_assets
    common = equity - i.options_value
    per_share = common / i.shares
    if reinvest_term < 0 or i.terminal_roic < i.terminal_cost_of_capital - 1e-12:
        notes.append("Return on new capital after year 10 is below the cost of capital: growth then destroys value.")
    if fcff[1] is not None and min(fcff[1:]) < 0:
        notes.append("Free cash flow is negative in some years: growth is being funded by new capital.")

    cols = ["Base"] + [str(t) for t in range(1, 11)] + ["Terminal"]
    rows = {
        "Revenue growth": [None] + g + [i.terminal_growth],
        "Revenue": revenue + [rev_term],
        "Operating margin": [i.ebit / i.revenue if i.revenue else None] + m + [i.target_operating_margin],
        "EBIT (operating income)": ebit + [ebit_term],
        "Tax rate": [i.effective_tax_rate] + tax + [i.marginal_tax_rate],
        "EBIT x (1 - t)": nopat + [nopat_term],
        "Sales to capital": [None] + s2c + [None],
        "Reinvestment": reinvest + [reinvest_term],
        "FCFF": fcff + [fcff_term],
        "Cost of capital": [None] + wacc + [i.terminal_cost_of_capital],
        "Cumulative discount factor": df + [None],
        "PV of FCFF": pv + [None],
    }
    table = pd.DataFrame(rows, index=cols).T
    return DcfResult(i, table, pv_sum, tv, pv_tv, op_gc, op, equity, common, per_share, i.price, notes)


# --- prefilling from the rest of the app ---------------------------------

def _latest_shares(facts: dict) -> tuple[float | None, str]:
    """Shares outstanding: the cover-page count (dei) if recent, else the
    latest quarter's diluted weighted average."""
    try:
        entries = facts["facts"]["dei"]["EntityCommonStockSharesOutstanding"]["units"]["shares"]
    except KeyError:
        entries = []
    if entries:
        last = max(entries, key=lambda e: (e.get("end", ""), e.get("filed", "")))
        if last.get("end", "") >= "2025":
            return float(last["val"]), f"SEC cover page (dei), {last['end']}"
    diluted = sec_edgar._facts_for_tag(facts, "WeightedAverageNumberOfDilutedSharesOutstanding", "shares")
    if diluted:
        last = max(diluted, key=lambda e: (e.get("end", ""), e.get("filed", "")))
        return float(last["val"]), f"SEC diluted weighted-average shares, period ending {last['end']}"
    return None, ""


def _latest_usd(facts: dict, tag: str) -> tuple[float | None, str | None]:
    entries = [e for e in sec_edgar._facts_for_tag(facts, tag) if e.get("form", "").startswith(("10-K", "10-Q"))]
    if not entries:
        return None, None
    last = max(entries, key=lambda e: (e.get("end", ""), e.get("filed", "")))
    return float(last["val"]), last["end"]


def mature_cost_of_capital(rf: float, erp: float, pre_tax_kd: float, tax: float, table=None) -> tuple[float, float]:
    """Cost of capital after year 10: a typical mature company -- equity at
    beta 1 (rf + ERP) and the whole market's debt weight (Damodaran's Total
    Market D/(D+E)) at the company's own after-tax cost of debt. Returns
    (cost of capital, debt weight)."""
    table = table or damodaran_industry.snapshot_table()
    wd = table.value(damodaran_industry.TOTAL_MARKET, "debt_weight")
    if wd is None:
        wd = 0.0
    return (1 - wd) * (rf + erp) + wd * pre_tax_kd * (1 - tax), wd


def default_inputs(w, comp=None, consensus=None) -> DcfInputs:
    """Prefill from a valuation.Wacc (`w`) and, when available, a
    damodaran_industry.IndustryComparison (`comp`). Defaults are
    deliberately plain -- no story is assumed; the owner supplies it:

      * growth next year: the company's 5-year revenue CAGR; years 2-5:
        halfway from that to stable growth (industry analyst expectations
        shown alongside);
      * margins: today's TTM operating margin, held flat (target = today);
      * sales to capital: the industry's, else the company's own;
      * tax: effective (company TTM) moving to marginal (Damodaran country);
      * cost of capital: Tier 6's WACC, moving to a mature company's after
        year 10 (mature_cost_of_capital); stable growth = rf; RONIC = the
        terminal cost of capital (no excess returns forever);
      * debt = the debt in the WACC (market value, incl. leases if toggled)."""
    ticker = w.ticker
    d = w.debt
    sources: dict[str, str] = {}
    comparisons: dict[str, tuple] = {}
    notes_src = "SEC EDGAR, trailing four quarters"

    if comp is not None:
        f = comp.fundamentals
        cv = comp.company.values
        ind = lambda k: comp.table.value(comp.industry, k)  # noqa: E731
        mkt = lambda k: comp.table.value(damodaran_industry.TOTAL_MARKET, k)  # noqa: E731
    else:
        f = damodaran_industry.company_fundamentals(ticker, ebit=d.ebit_ttm)
        cv = damodaran_industry.company_metrics(f).values
        ind = mkt = lambda k: None  # noqa: E731
    if not f.revenue:
        raise DcfError(f"{ticker}: no revenue found, so there's nothing to project.")
    ebit = d.ebit_ttm if d.ebit_ttm is not None else f.ebit
    if ebit is None:
        raise DcfError(f"{ticker}: no operating income (EBIT) found.")
    margin = ebit / f.revenue

    # Growth defaults to the company's own past (its 5-year revenue CAGR).
    # Damodaran's industry "expected growth" columns are simple averages of
    # analyst estimates across firms and can be extreme (Telecom. Services:
    # 55% next year), so they're shown for comparison, not used. 9d's
    # company consensus will be the better default.
    hist = cv.get("revenue_cagr_5y")
    if hist is None:
        g1 = g25 = w.risk_free
        sources["revenue_growth_next_year"] = sources["revenue_cagr_2_5"] = "equal to the risk-free rate (no 5-year revenue history)"
    else:
        g1, g25 = hist, (hist + w.risk_free) / 2
        sources["revenue_growth_next_year"] = "company's 5-year revenue CAGR (SEC 10-Ks)"
        sources["revenue_cagr_2_5"] = "halfway from the 5-year CAGR to stable growth (a fade, not a forecast)"
    comparisons["revenue_growth_next_year"] = (hist, ind("expected_revenue_growth_2y"), mkt("expected_revenue_growth_2y"))
    comparisons["revenue_cagr_2_5"] = (hist, ind("expected_revenue_growth_5y"), mkt("expected_revenue_growth_5y"))

    sources["operating_margin_next_year"] = "company's TTM operating margin (SEC)"
    sources["target_operating_margin"] = "held at today's margin -- change it to tell a story"
    comparisons["operating_margin_next_year"] = comparisons["target_operating_margin"] = (
        margin, ind("operating_margin"), mkt("operating_margin"))
    target_margin, convergence = margin, 5

    # Analyst consensus (Tier 9d), when given, replaces the plain growth and
    # target-margin defaults. Street EBIT is usually adjusted (non-GAAP), so
    # the Street's margin is put on a GAAP basis by the FY0 gap between the
    # Street's EBIT and SEC operating income.
    if consensus is not None:
        d = consensus.dcf_drivers()
        label = f"{consensus.source}, {consensus.as_of}"
        first = consensus.estimates[0]
        if d["revenue_growth_next_year"] is not None:
            g1 = d["revenue_growth_next_year"]
            sources["revenue_growth_next_year"] = (
                f"consensus Rev FY+1 / Rev FY0 - 1 ({label}; {first.analysts_revenue or '?'} analysts; "
                f"measured from the last 10-K, FY0 = {consensus.fy0_end})")
        if d["revenue_cagr_2_5"] is not None:
            g25 = d["revenue_cagr_2_5"]
            sources["revenue_cagr_2_5"] = (f"implied by the consensus {d['cagr_years']}-year revenue CAGR "
                                           f"({d['revenue_cagr']:.2%}) after next year's growth ({label})")
        m, year = d["target_operating_margin"], d["margin_year"]
        if m is not None:
            gap = consensus.street_vs_gaap()
            if gap is not None and gap > -0.5:
                target_margin = m / (1 + gap)
                sources["target_operating_margin"] = (
                    f"consensus EBIT FY+{year} / Rev FY+{year} = {m:.2%}, put on a GAAP basis "
                    f"(Street FY0 EBIT is {gap:+.1%} vs SEC operating income) ({label})")
            else:
                target_margin = m
                sources["target_operating_margin"] = (f"consensus EBIT FY+{year} / Rev FY+{year}, as reported by "
                                                      f"the Street -- may be non-GAAP ({label})")
            convergence = max(1, year)
            sources["margin_convergence_year"] = f"the consensus horizon (FY+{year})"

    # Sales to capital defaults to the industry's (Damodaran's suggestion):
    # a company's book capital carries goodwill from past acquisitions and
    # says little about what new growth will cost.
    s2c = ind("sales_to_capital")
    if s2c is not None and s2c > 0:
        sources["sales_to_capital_1_5"] = sources["sales_to_capital_6_10"] = \
            f"{comp.industry} sales / invested capital (Damodaran)"
    else:
        s2c = cv.get("sales_to_capital")
        if s2c is None or s2c <= 0:
            s2c = 1.0
            sources["sales_to_capital_1_5"] = sources["sales_to_capital_6_10"] = "placeholder 1.0x (no data)"
        else:
            sources["sales_to_capital_1_5"] = sources["sales_to_capital_6_10"] = \
                "company's revenue / (book equity + book debt - cash)"
    comparisons["sales_to_capital_1_5"] = comparisons["sales_to_capital_6_10"] = (
        cv.get("sales_to_capital"), ind("sales_to_capital"), mkt("sales_to_capital"))

    eff = cv.get("effective_tax_rate")
    if eff is None:
        eff, sources["effective_tax_rate"] = w.tax_rate, "marginal rate (no effective rate in SEC data)"
    else:
        sources["effective_tax_rate"] = "income tax / pre-tax income, TTM (SEC)"
    comparisons["effective_tax_rate"] = (cv.get("effective_tax_rate"), ind("effective_tax_rate"),
                                         mkt("effective_tax_rate"))
    sources["marginal_tax_rate"] = w.tax_rate_source

    rf = w.risk_free
    sources["initial_cost_of_capital"] = "WACC from the Valuation tab (Tier 6)"
    comparisons["initial_cost_of_capital"] = (w.wacc, ind("cost_of_capital"), mkt("cost_of_capital"))
    sources["risk_free_rate"] = f"FRED DGS10, {w.risk_free_as_of}"
    sources["terminal_growth"] = "equal to the risk-free rate (Damodaran's cap on stable growth)"
    terminal_wacc, mature_wd = mature_cost_of_capital(rf, w.erp, w.debt.pre_tax_cost_of_debt, w.tax_rate,
                                                      comp.table if comp else None)
    sources["terminal_cost_of_capital"] = (
        f"a mature company: beta 1 equity (rf + ERP {w.erp:.2%}) and the market's typical debt weight "
        f"({mature_wd:.0%}, Damodaran Total Market) at this company's after-tax cost of debt")
    sources["terminal_roic"] = "equal to the cost of capital after year 10 (no excess returns)"
    comparisons["terminal_roic"] = (cv.get("roc"), ind("roc"), mkt("roc"))

    facts = sec_edgar.get_company_facts(sec_edgar.get_cik_for_ticker(ticker))
    mi, mi_end = _latest_usd(facts, "MinorityInterest")
    sources["minority_interests"] = f"SEC MinorityInterest, {mi_end}" if mi is not None else "none tagged"
    shares, shares_src = _latest_shares(facts)
    if shares is None and w.price:
        shares, shares_src = w.market_value_of_equity / w.price, "Finviz market cap / price"
    if not shares:
        raise DcfError(f"{ticker}: no share count found.")
    sources["shares"] = shares_src
    sources["debt"] = ("market value of debt incl. finance leases"
                       + (" and capitalized operating leases" if w.includes_operating_leases else "")
                       + " (Valuation tab)")
    sources["cash"] = f"cash + short-term investments, SEC {f.balance_sheet_date}"
    sources["non_operating_assets"] = "your input (cross-holdings, investments not in operating income)"
    sources["options_value"] = "your input (Damodaran values employee options separately; 0 = none)"
    sources["price"] = "Finviz"
    sources["revenue"] = f"Total revenue, {notes_src}"
    sources["ebit"] = f"Operating income, {notes_src}"

    return DcfInputs(
        ticker=ticker,
        revenue=f.revenue,
        ebit=ebit,
        revenue_growth_next_year=g1,
        revenue_cagr_2_5=g25,
        operating_margin_next_year=margin,
        target_operating_margin=target_margin,
        margin_convergence_year=convergence,
        effective_tax_rate=eff,
        marginal_tax_rate=w.tax_rate,
        sales_to_capital_1_5=s2c,
        sales_to_capital_6_10=s2c,
        initial_cost_of_capital=w.wacc,
        risk_free_rate=rf,
        terminal_growth=rf,
        terminal_cost_of_capital=terminal_wacc,
        terminal_roic=terminal_wacc,
        debt=w.market_value_of_debt,
        minority_interests=mi or 0.0,
        cash=f.cash or 0.0,
        shares=shares,
        price=w.price,
        sources=sources,
        comparisons=comparisons,
    )


INPUT_LABELS = {
    "revenue_growth_next_year": ("Growth", "Revenue growth, next year", "rate"),
    "revenue_cagr_2_5": ("Growth", "Revenue growth (CAGR), years 2-5", "rate"),
    "operating_margin_next_year": ("Profitability", "Operating margin, next year", "rate"),
    "target_operating_margin": ("Profitability", "Target operating margin", "rate"),
    "margin_convergence_year": ("Profitability", "Year the target margin is reached", "year"),
    "sales_to_capital_1_5": ("Growth efficiency", "Sales to capital, years 1-5", "multiple"),
    "sales_to_capital_6_10": ("Growth efficiency", "Sales to capital, years 6-10", "multiple"),
    "effective_tax_rate": ("Taxes", "Effective tax rate (years 1-5)", "rate"),
    "marginal_tax_rate": ("Taxes", "Marginal tax rate (terminal)", "rate"),
    "initial_cost_of_capital": ("Risk", "Initial cost of capital (years 1-5)", "rate"),
    "terminal_cost_of_capital": ("Risk", "Cost of capital after year 10", "rate"),
    "risk_free_rate": ("Risk", "Risk-free rate", "rate"),
    "terminal_growth": ("Stable growth", "Growth after year 10", "rate"),
    "terminal_roic": ("Stable growth", "Return on capital after year 10 (RONIC)", "rate"),
    "probability_of_failure": ("Failure", "Probability of failure", "rate"),
    "distress_proceeds_pct": ("Failure", "Distress proceeds, % of operating asset value", "rate"),
}


def inputs_frame(i: DcfInputs) -> pd.DataFrame:
    """Damodaran's 'base year and comparison' view: each driver, its value,
    the company / industry / market comparison, and its source."""
    rows = []
    d = asdict(i)
    for key, (group, label, fmt) in INPUT_LABELS.items():
        c = i.comparisons.get(key, (None, None, None))
        rows.append((group, label, d[key], fmt, c[0], c[1], c[2], i.sources.get(key, "your input")))
    return pd.DataFrame(rows, columns=["Driver", "Input", "Value", "Format", "Company today", "Industry",
                                       "Total market", "Source"])


if __name__ == "__main__":
    import sys

    import valuation

    for tk in sys.argv[1:] or ["MSFT"]:
        w = valuation.build_wacc(tk)
        try:
            comp = damodaran_industry.build_industry_comparison(tk, industry=w.industry, wacc=w) if w.industry else None
        except damodaran_industry.IndustryDataError:
            comp = None
        r = run_dcf(default_inputs(w, comp))
        print(f"\n{tk}: value/share ${r.value_per_share:,.2f} vs price ${r.price or 0:,.2f} "
              f"({(r.upside or 0):+.1%}); operating assets ${r.value_of_operating_assets / 1e9:,.1f}B")
        print(inputs_frame(r.inputs)[["Input", "Value", "Source"]].to_string(index=False))
        for n in r.notes:
            print("  note:", n)
