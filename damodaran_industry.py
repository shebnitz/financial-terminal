"""Damodaran's industry datasets (Tier 9b).

Aswath Damodaran (NYU Stern) publishes free, yearly-updated averages for
~94 US industries: margins, growth, capital efficiency, betas, costs of
capital. They are the "industry" column of his DCF model and the
standard teaching reference for "is this company's margin normal?".

This module:
  * downloads the US datasets we use (margin, histgr, capex, fundgrEB,
    betas, wacc -- .xls files on pages.stern.nyu.edu), caches each for a
    week, and falls back to a built-in snapshot (damodaran_snapshot.py)
    if his site can't be reached;
  * maps a ticker to his industry using his company list (indname.xlsx,
    ~48,000 companies worldwide; we keep the ~6,000 US ones);
  * relevers an industry's unlevered beta to a company's own debt/equity
    -- the "bottom-up beta" from his valuation classes;
  * builds a Company vs Industry vs Total Market comparison table, with
    the company side computed from SEC EDGAR to match his definitions.

No Streamlit imports. `python damodaran_industry.py MSFT KO` prints the
comparison.
"""
from __future__ import annotations

import io
import json
import os
import re
import time
from dataclasses import dataclass, field

import pandas as pd
import requests

import config
import damodaran_snapshot
import sec_edgar

DATASET_URL = "https://pages.stern.nyu.edu/~adamodar/pc/datasets/{name}.xls"
COMPANY_LIST_URL = "https://pages.stern.nyu.edu/~adamodar/pc/datasets/indname.xlsx"
DATA_PAGE_URL = "https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datacurrent.html"
_CACHE_TTL_SECONDS = 7 * 24 * 60 * 60

TOTAL_MARKET = "Total Market"
TOTAL_MARKET_EX_FINANCIALS = "Total Market (without financials)"


class IndustryDataError(Exception):
    """A Damodaran file couldn't be parsed (layout changed, or junk)."""


@dataclass(frozen=True)
class Column:
    key: str  # our name
    dataset: str  # his file name, without .xls
    header: str  # his column header (matched after normalizing whitespace/case)
    label: str  # how we show it
    fmt: str  # "rate", "number", "multiple" or "count"


# The columns we read, grouped the way his DCF model groups them.
COLUMNS: list[Column] = [
    Column("firms", "margin", "Number of firms", "Number of firms", "count"),
    # Growth
    Column("revenue_cagr_5y", "histgr", "CAGR in Revenues- Last 5 years", "Revenue CAGR, last 5 years", "rate"),
    Column("expected_revenue_growth_2y", "histgr", "Expected Growth in Revenues - Next 2 years",
           "Expected revenue growth, next 2 years (analysts)", "rate"),
    Column("expected_revenue_growth_5y", "histgr", "Expected Growth in Revenues - Next 5 years",
           "Expected revenue growth, next 5 years (analysts)", "rate"),
    # Profitability
    Column("gross_margin", "margin", "Gross Margin", "Gross margin", "rate"),
    Column("operating_margin", "margin", "Pre-tax Unadjusted Operating Margin", "Pre-tax operating margin", "rate"),
    Column("ebitda_margin", "margin", "EBITDA/Sales", "EBITDA / sales", "rate"),
    Column("net_margin", "margin", "Net Margin", "Net margin", "rate"),
    # Growth efficiency
    Column("sales_to_capital", "capex", "Sales/ Invested Capital (LTM)", "Sales / invested capital", "multiple"),
    Column("net_capex_to_sales", "capex", "Net Cap Ex/Sales", "Net capex / sales", "rate"),
    Column("roc", "fundgrEB", "ROC", "After-tax return on capital", "rate"),
    Column("reinvestment_rate", "fundgrEB", "Reinvestment Rate", "Reinvestment rate", "rate"),
    Column("expected_ebit_growth", "fundgrEB", "Expected Growth in EBIT", "Fundamental EBIT growth (ROC x reinvestment)",
           "rate"),
    # Risk
    Column("beta", "betas", "Beta", "Beta (levered)", "number"),
    Column("de_ratio", "betas", "D/E Ratio", "Debt / equity (market)", "rate"),
    Column("effective_tax_rate", "betas", "Effective Tax rate", "Effective tax rate", "rate"),
    Column("unlevered_beta", "betas", "Unlevered beta", "Unlevered beta", "number"),
    Column("unlevered_beta_cash", "betas", "Unlevered beta corrected for cash", "Unlevered beta, corrected for cash",
           "number"),
    Column("cost_of_equity", "wacc", "Cost of Equity", "Cost of equity", "rate"),
    Column("cost_of_debt", "wacc", "Cost of Debt", "Pre-tax cost of debt", "rate"),
    Column("debt_weight", "wacc", "D/(D+E)", "Debt weight D/(D+E)", "rate"),
    Column("cost_of_capital", "wacc", "Cost of Capital", "Cost of capital", "rate"),
]
DATASETS = list(dict.fromkeys(c.dataset for c in COLUMNS))
COLUMN_BY_KEY = {c.key: c for c in COLUMNS}


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s)).strip().lower()


@dataclass
class IndustryTable:
    """One row per industry (plus his Total Market rows), our COLUMNS keys."""

    rows: dict[str, dict[str, float | None]]
    dates: dict[str, str]  # dataset -> "Date updated" in that file
    source: str  # "live", "partial" (some files from the snapshot) or "snapshot"

    @property
    def as_of(self) -> str:
        return min(self.dates.values()) if self.dates else "unknown"

    def industries(self) -> list[str]:
        return sorted(k for k in self.rows if not k.startswith(TOTAL_MARKET))

    def value(self, industry: str, key: str) -> float | None:
        return self.rows.get(industry, {}).get(key)


def parse_dataset(sheets: dict[str, pd.DataFrame], dataset: str) -> tuple[str, dict[str, dict[str, float | None]]]:
    """Parse one of his workbooks, given its sheets read with header=None.
    Returns (date updated, {industry: {key: value}}) for this dataset's
    COLUMNS. Raises IndustryDataError if the layout isn't recognized."""
    wanted = [c for c in COLUMNS if c.dataset == dataset]
    date = "unknown"
    for df in sheets.values():
        for row in df.itertuples(index=False):
            if isinstance(row[0], str) and _norm(row[0]).startswith("date updated") and len(row) > 1:
                v = row[1]
                date = v.strftime("%Y-%m-%d") if hasattr(v, "strftime") else str(v)
                break
    sheet = sheets.get("Industry Averages")
    if sheet is None:
        raise IndustryDataError(f"{dataset}: no 'Industry Averages' sheet")
    header_row = None
    for i in range(min(40, len(sheet))):
        if _norm(sheet.iloc[i, 0]) == "industry name":
            header_row = i
            break
    if header_row is None:
        raise IndustryDataError(f"{dataset}: no 'Industry Name' header")
    headers = [_norm(h) for h in sheet.iloc[header_row].tolist()]
    positions = {}
    for c in wanted:
        target = _norm(c.header)
        # exact match first (betas has both "Unlevered beta" and "Unlevered beta corrected for cash")
        idx = [i for i, h in enumerate(headers) if h == target] or [i for i, h in enumerate(headers) if h.startswith(target)]
        if not idx:
            raise IndustryDataError(f"{dataset}: column '{c.header}' not found")
        positions[c.key] = idx[0]
    rows: dict[str, dict[str, float | None]] = {}
    for i in range(header_row + 1, len(sheet)):
        name = sheet.iloc[i, 0]
        if not isinstance(name, str) or not name.strip():
            continue
        out = {}
        for key, pos in positions.items():
            v = sheet.iloc[i, pos]
            out[key] = float(v) if isinstance(v, (int, float)) and not pd.isna(v) else None
        rows[name.strip()] = out
    if len(rows) < 20:
        raise IndustryDataError(f"{dataset}: only {len(rows)} industries parsed")
    return date, rows


def _cached_download(url: str, cache_name: str, parser, binary: bool = True):
    """Fetch-parse-cache with a week's TTL; parse BEFORE caching so junk is
    never cached. Returns the parsed value or None if unreachable/unparseable."""
    os.makedirs(config.CACHE_DIR, exist_ok=True)
    path = os.path.join(config.CACHE_DIR, cache_name)
    try:
        if os.path.exists(path) and (time.time() - os.path.getmtime(path)) < _CACHE_TTL_SECONDS:
            with open(path, "rb") as f:
                return parser(f.read())
        resp = requests.get(url, timeout=60)
        resp.raise_for_status()
        parsed = parser(resp.content)
        with open(path, "wb") as f:
            f.write(resp.content)
        return parsed
    except (requests.exceptions.RequestException, IndustryDataError, OSError, ValueError, KeyError, ImportError):
        return None


def _parse_xls_bytes(dataset: str):
    def parse(content: bytes):
        sheets = pd.read_excel(io.BytesIO(content), sheet_name=None, header=None)
        return parse_dataset(sheets, dataset)
    return parse


def snapshot_table() -> IndustryTable:
    keys = [c.key for c in COLUMNS]
    rows = {name: dict(zip(keys, values)) for name, values in damodaran_snapshot.INDUSTRY_ROWS.items()}
    return IndustryTable(rows, {d: damodaran_snapshot.INDUSTRY_AS_OF for d in DATASETS}, "snapshot")


def get_industry_table() -> IndustryTable:
    """His US industry averages: live (cached a week), with any file that
    can't be fetched filled from the built-in snapshot. Never raises."""
    snap = snapshot_table()
    rows: dict[str, dict[str, float | None]] = {}
    dates: dict[str, str] = {}
    live = 0
    for dataset in DATASETS:
        parsed = _cached_download(DATASET_URL.format(name=dataset), f"damodaran_{dataset}.xls", _parse_xls_bytes(dataset))
        if parsed is None:
            dates[dataset] = snap.dates[dataset]
            keys = [c.key for c in COLUMNS if c.dataset == dataset]
            for name, values in snap.rows.items():
                rows.setdefault(name, {}).update({k: values.get(k) for k in keys})
        else:
            live += 1
            dates[dataset], parsed_rows = parsed
            for name, values in parsed_rows.items():
                rows.setdefault(name, {}).update(values)
    source = "live" if live == len(DATASETS) else ("snapshot" if live == 0 else "partial")
    return IndustryTable(rows, dates, source)


# --- ticker -> industry -------------------------------------------------

def parse_company_list(df: pd.DataFrame) -> dict[str, str]:
    """{US ticker: industry} from his company list (columns 'Exchange:Ticker',
    'Industry Group', 'Country'). Where a ticker appears twice, a NYSE or
    Nasdaq listing wins over others."""
    needed = {"Exchange:Ticker", "Industry Group", "Country"}
    if not needed <= set(df.columns):
        raise IndustryDataError(f"company list is missing {needed - set(df.columns)}")
    us = df[df["Country"] == "United States"].dropna(subset=["Exchange:Ticker", "Industry Group"])
    out: dict[str, str] = {}
    primary: set[str] = set()
    for exch_ticker, industry in zip(us["Exchange:Ticker"], us["Industry Group"]):
        exch, _, tk = str(exch_ticker).rpartition(":")
        tk = tk.strip().upper()
        is_primary = exch.upper().startswith(("NYSE", "NASDAQ"))
        if tk not in out or (is_primary and tk not in primary):
            out[tk] = str(industry).strip()
            if is_primary:
                primary.add(tk)
    if len(out) < 1000:
        raise IndustryDataError(f"company list: only {len(out)} US tickers parsed")
    return out


def _company_map_path() -> str:
    return os.path.join(config.CACHE_DIR, "damodaran_industry_map.json")


def get_company_industry_map() -> dict[str, str] | None:
    """{ticker: industry} for US companies, cached a week as a small JSON
    (his workbook is ~8 MB; we keep only what we need). None if his site
    can't be reached and nothing is cached."""
    os.makedirs(config.CACHE_DIR, exist_ok=True)
    path = _company_map_path()
    fresh = os.path.exists(path) and (time.time() - os.path.getmtime(path)) < _CACHE_TTL_SECONDS
    if fresh:
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            pass
    try:
        resp = requests.get(COMPANY_LIST_URL, timeout=120)
        resp.raise_for_status()
        df = pd.read_excel(io.BytesIO(resp.content), sheet_name="By company name", usecols=[1, 2, 5])
        mapping = parse_company_list(df)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(mapping, f)
        return mapping
    except (requests.exceptions.RequestException, IndustryDataError, OSError, ValueError, KeyError):
        if os.path.exists(path):  # stale beats nothing
            try:
                with open(path, encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, ValueError):
                return None
        return None


def industry_for_ticker(ticker: str) -> str | None:
    """His industry for a US ticker, or None if not listed (or offline).
    Class-share tickers are tried with '.' and '-' and without the class."""
    mapping = get_company_industry_map()
    if not mapping:
        return None
    t = ticker.strip().upper()
    for candidate in (t, t.replace("-", "."), t.replace(".", "-"), re.split(r"[.\-]", t)[0]):
        if candidate in mapping:
            return mapping[candidate]
    # Another share class of the same company (GOOG -> GOOGL, BRK.B -> BRK.A):
    # SEC's ticker list gives every ticker filed under the same CIK.
    for sibling in sibling_tickers(t):
        for form in (sibling, sibling.replace("-", ".")):
            if form in mapping:
                return mapping[form]
    return None


def sibling_tickers(ticker: str) -> list[str]:
    """Other tickers SEC lists under the same CIK as `ticker` (share classes)."""
    try:
        data = sec_edgar._get_json(sec_edgar.TICKERS_URL, cache_key="company_tickers")
    except sec_edgar.SecEdgarError:
        return []
    t = ticker.strip().upper().replace(".", "-")
    rows = list(data.values())
    ciks = {r["cik_str"] for r in rows if r["ticker"].upper() in (t, t.replace("-", "."))}
    return [r["ticker"].upper() for r in rows if r["cik_str"] in ciks and r["ticker"].upper() != t]


def industry_names() -> list[str]:
    """Industries for a picker, without waiting on the network: the cached
    margin file if present, else the snapshot."""
    path = os.path.join(config.CACHE_DIR, "damodaran_margin.xls")
    if os.path.exists(path):
        try:
            with open(path, "rb") as f:
                _, rows = _parse_xls_bytes("margin")(f.read())
            return sorted(k for k in rows if not k.startswith(TOTAL_MARKET))
        except (OSError, IndustryDataError, ValueError, ImportError):
            pass
    return snapshot_table().industries()


# --- bottom-up beta ------------------------------------------------------

def relever_beta(unlevered_beta: float, debt_to_equity: float, tax_rate: float) -> float:
    """Hamada: levered beta = unlevered beta x (1 + (1 - t) x D/E)."""
    return unlevered_beta * (1 + (1 - tax_rate) * debt_to_equity)


def unlever_beta(levered_beta: float, debt_to_equity: float, tax_rate: float) -> float:
    return levered_beta / (1 + (1 - tax_rate) * debt_to_equity)


# --- company vs industry --------------------------------------------------

def cagr(latest: float | None, earliest: float | None, years: int) -> float | None:
    """Compound annual growth rate; None unless both ends are positive."""
    if latest is None or earliest is None or years <= 0 or latest <= 0 or earliest <= 0:
        return None
    return (latest / earliest) ** (1 / years) - 1


@dataclass
class CompanyFundamentals:
    """The SEC inputs behind the company column, in dollars (TTM flows,
    latest balance sheet), so every ratio can be traced -- and rebuilt as
    formulas in the Excel export."""

    revenue: float | None = None
    gross_profit: float | None = None
    ebit: float | None = None
    net_income: float | None = None
    depreciation: float | None = None
    capex: float | None = None
    pretax_income: float | None = None
    income_tax: float | None = None
    book_equity: float | None = None
    book_debt: float | None = None
    cash: float | None = None  # cash + short-term investments
    revenue_latest_fy: float | None = None
    revenue_earliest_fy: float | None = None
    cagr_years: int = 0
    fy_latest: str | None = None
    fy_earliest: str | None = None
    balance_sheet_date: str | None = None


def _div(a, b):
    return None if a is None or b in (None, 0) else a / b


def company_fundamentals(ticker: str, ebit: float | None = None) -> CompanyFundamentals:
    """Pull the inputs from SEC EDGAR. `ebit` (e.g. the cost-of-debt EBIT,
    which rebuilds EBIT for companies that don't tag operating income)
    overrides the operating income line when given."""
    cik = sec_edgar.get_cik_for_ticker(ticker)
    inc = sec_edgar.build_statement(cik, "Income Statement", n_periods=4)
    cf = sec_edgar.build_statement(cik, "Cash Flow Statement", n_periods=4)
    bs, _ = sec_edgar.valuation_balance_sheet(cik)  # v1.29: latest balance sheet with long-term debt
    annual = sec_edgar.build_statement(cik, "Income Statement", n_periods=6, period_type="annual")
    ttm = sec_edgar._ttm_sum
    f = CompanyFundamentals(
        revenue=ttm(inc, "Total revenue"),
        gross_profit=ttm(inc, "Gross profit"),
        ebit=ebit if ebit is not None else ttm(inc, "Operating income"),
        net_income=ttm(inc, "Net income"),
        depreciation=ttm(cf, "Depreciation and amortization"),
        capex=ttm(cf, "Capital expenditures"),
        pretax_income=ttm(inc, "Income before taxes"),
        income_tax=ttm(inc, "Provision for income taxes"),
    )
    if len(bs.columns):
        col = bs.columns[0]
        f.balance_sheet_date = str(col)

        def bv(label):
            if label not in bs.index:
                return None
            v = bs.loc[label, col]
            return None if pd.isna(v) else float(v)

        f.book_equity = bv("Total stockholders' equity")
        f.book_debt = bv("Total debt")
        cash, sti = bv("Cash and cash equivalents"), bv("Short-term investments")
        f.cash = None if cash is None and sti is None else (cash or 0.0) + (sti or 0.0)
    if "Total revenue" in annual.index:
        revs = annual.loc["Total revenue"].dropna()
        revs = revs[[c for c in revs.index if c != "TTM"]]
        if len(revs) >= 2:
            f.revenue_latest_fy, f.fy_latest = float(revs.iloc[0]), str(revs.index[0])
            f.revenue_earliest_fy, f.fy_earliest = float(revs.iloc[-1]), str(revs.index[-1])
            f.cagr_years = len(revs) - 1
    return f


@dataclass
class CompanyMetrics:
    values: dict[str, float | None]
    formulas: dict[str, str]  # key -> how the company figure was computed


def company_metrics(
    f: CompanyFundamentals,
    beta: float | None = None,
    market_debt: float | None = None,
    market_equity: float | None = None,
    marginal_tax: float | None = None,
    cost_of_equity: float | None = None,
    cost_of_debt: float | None = None,
    cost_of_capital: float | None = None,
) -> CompanyMetrics:
    """The company's figures on Damodaran's definitions (see COLUMNS)."""
    v: dict[str, float | None] = {}
    fm: dict[str, str] = {}
    v["revenue_cagr_5y"] = cagr(f.revenue_latest_fy, f.revenue_earliest_fy, f.cagr_years)
    fm["revenue_cagr_5y"] = (f"(Rev FY {f.fy_latest} / Rev FY {f.fy_earliest})^(1/{f.cagr_years}) - 1, 10-K"
                             if f.cagr_years else "needs two 10-K years")
    v["gross_margin"] = _div(f.gross_profit, f.revenue)
    fm["gross_margin"] = "Gross profit / revenue, TTM"
    v["operating_margin"] = _div(f.ebit, f.revenue)
    fm["operating_margin"] = "EBIT / revenue, TTM"
    ebitda = None if f.ebit is None or f.depreciation is None else f.ebit + f.depreciation
    v["ebitda_margin"] = _div(ebitda, f.revenue)
    fm["ebitda_margin"] = "(EBIT + D&A) / revenue, TTM"
    v["net_margin"] = _div(f.net_income, f.revenue)
    fm["net_margin"] = "Net income / revenue, TTM"
    invested = None
    if f.book_equity is not None and f.book_debt is not None:
        invested = f.book_equity + f.book_debt - (f.cash or 0.0)
        if invested <= 0:
            invested = None
    v["sales_to_capital"] = _div(f.revenue, invested)
    fm["sales_to_capital"] = "Revenue TTM / (book equity + book debt - cash)"
    net_capex = None if f.capex is None or f.depreciation is None else f.capex - f.depreciation
    v["net_capex_to_sales"] = _div(net_capex, f.revenue)
    fm["net_capex_to_sales"] = "(Capex - D&A) / revenue, TTM"
    eff_tax = _div(f.income_tax, f.pretax_income)
    if eff_tax is not None and not 0 <= eff_tax <= 1:
        eff_tax = None
    v["effective_tax_rate"] = eff_tax
    fm["effective_tax_rate"] = "Income tax / pre-tax income, TTM"
    v["roc"] = None if f.ebit is None or eff_tax is None or invested is None else f.ebit * (1 - eff_tax) / invested
    fm["roc"] = "EBIT x (1 - effective t) / (book equity + book debt - cash)"
    v["reinvestment_rate"] = v["expected_ebit_growth"] = None
    fm["reinvestment_rate"] = fm["expected_ebit_growth"] = "industry only (needs working-capital changes)"
    v["expected_revenue_growth_2y"] = v["expected_revenue_growth_5y"] = None
    fm["expected_revenue_growth_2y"] = fm["expected_revenue_growth_5y"] = "industry only (company consensus: 9d)"
    de = _div(market_debt, market_equity)
    v["de_ratio"] = de
    fm["de_ratio"] = "Market value of debt incl. leases / market cap"
    v["beta"] = beta
    fm["beta"] = "beta used in the cost of equity"
    t = marginal_tax if marginal_tax is not None else eff_tax
    v["unlevered_beta"] = None if beta is None or de is None or t is None else unlever_beta(beta, de, t)
    fm["unlevered_beta"] = "beta / (1 + (1 - marginal t) x D/E)"
    v["unlevered_beta_cash"] = None
    fm["unlevered_beta_cash"] = "industry only"
    v["cost_of_equity"], fm["cost_of_equity"] = cost_of_equity, "Valuation tab"
    v["cost_of_debt"], fm["cost_of_debt"] = cost_of_debt, "Valuation tab"
    total = None if market_debt is None or market_equity is None else market_debt + market_equity
    v["debt_weight"], fm["debt_weight"] = _div(market_debt, total), "D / (D + E), market values"
    v["cost_of_capital"], fm["cost_of_capital"] = cost_of_capital, "Valuation tab (WACC)"
    v["firms"], fm["firms"] = None, ""
    return CompanyMetrics(v, fm)


@dataclass
class IndustryComparison:
    ticker: str
    industry: str
    industry_source: str  # "Damodaran's company list" or "your choice"
    table: IndustryTable
    fundamentals: CompanyFundamentals
    company: CompanyMetrics
    bottom_up_beta: float | None  # industry unlevered beta (cash-corrected), relevered at the company's D/E
    notes: list[str] = field(default_factory=list)

    def frame(self) -> pd.DataFrame:
        """Metric | Company | Industry | Total market | Format | How the company figure is computed."""
        rows = []
        for c in COLUMNS:
            if c.key == "firms":
                continue
            rows.append((
                c.label,
                self.company.values.get(c.key),
                self.table.value(self.industry, c.key),
                self.table.value(TOTAL_MARKET, c.key),
                c.fmt,
                self.company.formulas.get(c.key, ""),
            ))
        return pd.DataFrame(rows, columns=["Metric", "Company", "Industry", "Total market", "Format", "Company figure"])


def build_industry_comparison(
    ticker: str,
    industry: str | None = None,
    wacc=None,
    table: IndustryTable | None = None,
    industry_source: str | None = None,
) -> IndustryComparison:
    """Company vs Damodaran industry. `industry` None -> his own mapping.
    `wacc` (a valuation.Wacc) supplies beta, market values and costs of
    capital for the risk rows; without it those rows are blank."""
    ticker = ticker.strip().upper()
    table = table or get_industry_table()
    notes: list[str] = []
    if table.source != "live":
        notes.append(f"Damodaran's site was partly or fully unreachable; used the built-in "
                     f"{damodaran_snapshot.INDUSTRY_AS_OF} industry snapshot where needed.")
    if industry:
        source = industry_source or "your choice"
    else:
        industry = industry_for_ticker(ticker)
        source = "Damodaran's company list"
        if industry is None:
            raise IndustryDataError(f"{ticker} isn't in Damodaran's US company list (or it couldn't be "
                                    "downloaded); pick an industry.")
    if industry not in table.rows:
        raise IndustryDataError(f"Unknown industry '{industry}'.")
    ebit = getattr(getattr(wacc, "debt", None), "ebit_ttm", None)
    f = company_fundamentals(ticker, ebit=ebit)
    kw = {}
    mv_debt = None
    if wacc is not None:
        d = wacc.debt
        mv_debt = (d.market_value_of_debt or 0.0) + (d.operating_lease_pv or 0.0)
        kw = dict(beta=wacc.beta, market_debt=mv_debt, market_equity=wacc.market_value_of_equity,
                  marginal_tax=wacc.tax_rate, cost_of_equity=wacc.cost_of_equity,
                  cost_of_debt=d.pre_tax_cost_of_debt, cost_of_capital=wacc.wacc)
    metrics = company_metrics(f, **kw)
    bu = None
    ub = table.value(industry, "unlevered_beta_cash")
    if ub is not None and wacc is not None and wacc.market_value_of_equity:
        bu = relever_beta(ub, mv_debt / wacc.market_value_of_equity, wacc.tax_rate)
    firms = table.value(industry, "firms")
    if firms is not None and firms < 10:
        notes.append(f"'{industry}' has only {int(firms)} firms in Damodaran's sample; its averages are noisy.")
    return IndustryComparison(ticker, industry, source, table, f, metrics, bu, notes)


def _fmt(v, fmt):
    if v is None or pd.isna(v):
        return "-"
    return {"rate": f"{v:.2%}", "multiple": f"{v:.2f}x", "number": f"{v:.2f}", "count": f"{v:,.0f}"}[fmt]


if __name__ == "__main__":
    import sys

    import valuation

    for tk in sys.argv[1:] or ["MSFT"]:
        w = valuation.build_wacc(tk)
        comp = build_industry_comparison(tk, wacc=w)
        print(f"\n{tk} -- {comp.industry} ({comp.industry_source}); Damodaran data as of {comp.table.as_of} "
              f"[{comp.table.source}]")
        for _, r in comp.frame().iterrows():
            print(f"  {r.Metric:<50} {_fmt(r.Company, r.Format):>9} {_fmt(r.Industry, r.Format):>9} "
                  f"{_fmt(r['Total market'], r.Format):>9}")
        print(f"  Bottom-up beta (industry unlevered, relevered at {tk}'s D/E): {_fmt(comp.bottom_up_beta, 'number')}")
        for n in comp.notes:
            print("  note:", n)
