"""
excel_export.py
===============

"Show your work" in Excel: the Valuation tab's whole calculation as a
workbook of LIVE FORMULAS, not pasted values -- so every number can be
clicked, traced back to its inputs, changed, and copied into the owner's
own DCF workbooks.

Sheets:

* **WACC** -- inputs as values (each with its source and as-of date), every
  derived figure as a formula. Key cells carry Excel names (rf, Beta, ERP,
  Kd, WACC ...), so formulas read like the textbook: =rf+Beta*(ERP+CRP).
  Ends with Economic Value Added (Bloomberg-style).
* **Beta regression** -- the period returns the beta came from, with the
  regression re-run by Excel itself: SLOPE, INTERCEPT, RSQ, and LINEST for
  the standard error; the Blume adjustment as a formula.
* **Debt schedule** -- the SEC maturity schedule priced as one amortizing
  bond (Plan A), year by year, or Damodaran's level-coupon formula (Plan B).
* **Operating leases** -- the lease payment schedule discounted at Kd.
* **Credit spreads** -- the rating-by-rating sensitivity matrix, as formulas.
* **Industry** -- (Tier 9b) the company vs Damodaran's industry averages:
  the company's SEC inputs, each ratio rebuilt as a formula on them, next to
  his industry and total-market figures.
* **Notes** -- units, sources, warnings.

Dollar figures are in $ millions; rates are decimals formatted as %.
Nothing here imports Streamlit; build_valuation_workbook() returns bytes.
"""

from __future__ import annotations

import datetime as dt
import io

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName

import beta as beta_mod

MILLION = 1e6
FMT_PCT = "0.00%"
FMT_USD = '#,##0;[Red]-#,##0'  # $ millions, no decimals
FMT_USD1 = '#,##0.0;[Red]-#,##0.0'
FMT_NUM = "0.00"
FMT_MULT = '0.0"x"'
FMT_RATIO = "0.0000"

HEADER_FONT = Font(bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="1F3864")
SECTION_FONT = Font(bold=True)
INPUT_FONT = Font(color="0000FF")  # banker's convention: blue = hard-coded input, black = formula


def _text(ws, row: int, col: int, value):
    """Write a cell as literal text, even if it starts with '=' (a note like
    '= risk-free rate' must not become a broken formula)."""
    c = ws.cell(row=row, column=col, value=value)
    if isinstance(value, str) and value.startswith("="):
        c.data_type = "s"
    return c


def _m(v: float | None) -> float | None:
    return None if v is None else v / MILLION


class _Sheet:
    """Writes Section / Item / Value / Formula / Source rows and remembers
    where each named value landed, so later formulas can refer to it."""

    def __init__(self, wb: Workbook, title: str, headers: list[str], widths: list[int], first: bool = False):
        self.ws = wb.active if first else wb.create_sheet()
        self.ws.title = title
        self.wb = wb
        self.row = 1
        for i, (h, w) in enumerate(zip(headers, widths), start=1):
            c = self.ws.cell(row=1, column=i, value=h)
            c.font, c.fill = HEADER_FONT, HEADER_FILL
            self.ws.column_dimensions[get_column_letter(i)].width = w
        self.ws.freeze_panes = "A2"
        self.row = 2

    def ref(self, col: int = 3, row: int | None = None, absolute: bool = True) -> str:
        r = self.row if row is None else row
        letter = get_column_letter(col)
        return f"${letter}${r}" if absolute else f"{letter}{r}"

    def name(self, name: str, col: int = 3, row: int | None = None) -> None:
        target = f"'{self.ws.title}'!{self.ref(col, row)}"
        self.wb.defined_names[name] = DefinedName(name, attr_text=target)


def _write_value_row(sh: _Sheet, section: str, item: str, value, fmt: str | None, formula_text: str,
                     source: str, name: str | None = None, is_input: bool = False) -> None:
    ws, r = sh.ws, sh.row
    ws.cell(row=r, column=1, value=section)
    ws.cell(row=r, column=2, value=item)
    c = ws.cell(row=r, column=3, value=value)
    if fmt:
        c.number_format = fmt
    if is_input:
        c.font = INPUT_FONT
    ws.cell(row=r, column=4, value=formula_text)
    _text(ws, r, 5, source)
    if name:
        sh.name(name)
    sh.row += 1


def _input(sh, section, item, value, fmt, source, name=None):
    _write_value_row(sh, section, item, value, fmt, "input", source, name, is_input=True)


def _calc(sh, section, item, formula, fmt, source="", name=None, fallback=None, ok=True):
    """A derived figure: the Excel formula when its inputs exist, else the
    Python value (or blank) with a note, so nothing silently computes on a
    blank-as-zero input."""
    if ok:
        _write_value_row(sh, section, item, formula, fmt, formula.lstrip("="), source, name)
    else:
        _write_value_row(sh, section, item, fallback, fmt, "n/a (input missing)", source, name)


def _section(sh: _Sheet, title: str) -> None:
    sh.ws.cell(row=sh.row, column=1, value=title).font = SECTION_FONT
    sh.row += 1


# ---------------------------------------------------------------------------
# Supporting sheets
# ---------------------------------------------------------------------------

def _beta_sheet(wb: Workbook, est: beta_mod.BetaEstimate | None) -> dict[str, str]:
    """Returns the Excel names it defined (raw / adjusted beta)."""
    if est is None or est.returns is None or est.returns.empty:
        return {}
    ws = wb.create_sheet("Beta regression")
    for i, (h, w) in enumerate(zip(["Period end", f"{est.ticker} return", f"{est.index_label} return"],
                                   [14, 16, 26]), start=1):
        c = ws.cell(row=1, column=i, value=h)
        c.font, c.fill = HEADER_FONT, HEADER_FILL
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    r = 2
    for idx, row in est.returns.iterrows():
        ws.cell(row=r, column=1, value=idx.date()).number_format = "yyyy-mm-dd"
        ws.cell(row=r, column=2, value=float(row["stock"])).number_format = FMT_PCT
        ws.cell(row=r, column=3, value=float(row["market"])).number_format = FMT_PCT
        r += 1
    last = r - 1
    y, x = f"$B$2:$B${last}", f"$C$2:$C${last}"

    ws.column_dimensions["E"].width = 34
    ws.column_dimensions["F"].width = 12
    ws.column_dimensions["G"].width = 46
    stats = [
        ("Window", est.window_label, None, "user choice"),
        ("Observations (n)", f"=COUNT({y})", "0", "COUNT"),
        ("Raw beta (slope)", f"=SLOPE({y},{x})", FMT_NUM, "SLOPE(stock, market) = cov / var"),
        ("Alpha per period (intercept)", f"=INTERCEPT({y},{x})", FMT_PCT, "INTERCEPT"),
        ("R-squared", f"=RSQ({y},{x})", FMT_NUM, "RSQ"),
        ("Standard error of beta", f"=INDEX(LINEST({y},{x},TRUE,TRUE),2,1)", FMT_NUM, "LINEST stats, row 2 col 1"),
        ("95% range, low", "=F4-1.96*F7", FMT_NUM, "raw - 1.96 x SE"),
        ("95% range, high", "=F4+1.96*F7", FMT_NUM, "raw + 1.96 x SE"),
        ("Blume-adjusted beta", f"={beta_mod.BLUME_WEIGHT}*F4+{1 - beta_mod.BLUME_WEIGHT:.2f}", FMT_NUM,
         "0.67 x raw + 0.33 x 1.0 (Bloomberg Adj Beta)"),
    ]
    ws.cell(row=1, column=5, value="Regression").font = SECTION_FONT
    for i, (label, value, fmt, how) in enumerate(stats, start=2):
        ws.cell(row=i, column=5, value=label)
        c = ws.cell(row=i, column=6, value=value)
        if fmt:
            c.number_format = fmt
        ws.cell(row=i, column=7, value=how)
    ws.cell(row=12, column=5, value="Source")
    ws.cell(row=12, column=7, value=f"Yahoo Finance prices, {est.start} to {est.end}; returns from adjusted closes")
    wb.defined_names["Beta_raw"] = DefinedName("Beta_raw", attr_text="'Beta regression'!$F$4")
    wb.defined_names["Beta_adjusted"] = DefinedName("Beta_adjusted", attr_text="'Beta regression'!$F$10")
    return {"raw": "Beta_raw", "adjusted": "Beta_adjusted"}


def _schedule_sheet(wb: Workbook, title: str, amounts: list[float], cash_flow_kind: str, as_of: str,
                    notes: list[str]) -> tuple[str, str]:
    """A year-by-year PV table. cash_flow_kind "bond" adds coupon on the
    outstanding balance (Coupon name) to each principal payment; "plain"
    discounts the amounts as they are. Returns (face cell, PV cell)."""
    ws = wb.create_sheet(title)
    headers = ["Year", "Principal / payment ($M)"]
    if cash_flow_kind == "bond":
        headers += ["Outstanding at start ($M)", "Cash flow = Coupon x outstanding + principal"]
    headers += ["Discount factor = 1/(1+Kd)^t", "PV ($M)"]
    for i, h in enumerate(headers, start=1):
        c = ws.cell(row=1, column=i, value=h)
        c.font, c.fill = HEADER_FONT, HEADER_FILL
        ws.column_dimensions[get_column_letter(i)].width = 22 if i > 1 else 8
    ws.freeze_panes = "A2"
    first, last = 2, 1 + len(amounts)
    for t, amount in enumerate(amounts, start=1):
        r = t + 1
        ws.cell(row=r, column=1, value=t)
        c = ws.cell(row=r, column=2, value=_m(amount))
        c.number_format, c.font = FMT_USD1, INPUT_FONT
        if cash_flow_kind == "bond":
            ws.cell(row=r, column=3, value=f"=SUM($B${r}:$B${last})").number_format = FMT_USD1
            ws.cell(row=r, column=4, value=f"=Coupon*C{r}+B{r}").number_format = FMT_USD1
            cf_col = "D"
            df_col, pv_col = 5, 6
        else:
            cf_col = "B"
            df_col, pv_col = 3, 4
        ws.cell(row=r, column=df_col, value=f"=1/(1+Kd)^A{r}").number_format = FMT_RATIO
        ws.cell(row=r, column=pv_col, value=f"={cf_col}{r}*{get_column_letter(df_col)}{r}").number_format = FMT_USD1
    total = last + 1
    pv_letter = get_column_letter(pv_col)
    ws.cell(row=total, column=1, value="Total").font = SECTION_FONT
    ws.cell(row=total, column=2, value=f"=SUM(B{first}:B{last})").number_format = FMT_USD1
    ws.cell(row=total, column=pv_col, value=f"=SUM({pv_letter}{first}:{pv_letter}{last})").number_format = FMT_USD1
    note_row = total + 2
    ws.cell(row=note_row, column=1, value=f"Schedule as of the {as_of} 10-K (SEC EDGAR). Years 6+ spread the "
                                          "reported 'after year five' amount at the year 1-5 pace (Damodaran's "
                                          "convention, max 30 years).")
    for i, n in enumerate(notes, start=1):
        ws.cell(row=note_row + i, column=1, value=n)
    return f"'{title}'!$B${total}", f"'{title}'!${pv_letter}${total}"


def _credit_sheet(wb: Workbook, matrix: pd.DataFrame) -> None:
    ws = wb.create_sheet("Credit spreads")
    headers = ["Rating", "Coverage from", "Coverage to", "OAS bucket", "OAS (ICE BofA, FRED)",
               "Kd = rf + country spread + OAS", "Damodaran spread", "Kd = rf + country spread + Damodaran"]
    for i, h in enumerate(headers, start=1):
        c = ws.cell(row=1, column=i, value=h)
        c.font, c.fill = HEADER_FONT, HEADER_FILL
        ws.column_dimensions[get_column_letter(i)].width = 16 if i < 5 else 30
    for r, (rating, row) in enumerate(matrix.iterrows(), start=2):
        ws.cell(row=r, column=1, value=rating)
        for col, key in ((2, "Coverage from"), (3, "Coverage to")):
            v = row[key]
            ws.cell(row=r, column=col, value=None if pd.isna(v) else float(v)).number_format = "0.00"
        ws.cell(row=r, column=4, value=row["OAS bucket"])
        oas = row["OAS"]
        if oas is not None and not pd.isna(oas):
            c = ws.cell(row=r, column=5, value=float(oas))
            c.number_format, c.font = FMT_PCT, INPUT_FONT
            ws.cell(row=r, column=6, value=f"=rf+Country_spread+E{r}").number_format = FMT_PCT
        c = ws.cell(row=r, column=7, value=float(row["Damodaran spread"]))
        c.number_format, c.font = FMT_PCT, INPUT_FONT
        ws.cell(row=r, column=8, value=f"=rf+Country_spread+G{r}").number_format = FMT_PCT
    ws.freeze_panes = "A2"


# ---------------------------------------------------------------------------
# The workbook
# ---------------------------------------------------------------------------

def _industry_sheet(wb: Workbook, comp) -> None:
    """Company vs Damodaran industry: SEC inputs (blue, named Co_*), each
    company ratio as a formula on them, his figures as inputs."""
    import damodaran_industry as di

    f = comp.fundamentals
    ws = wb.create_sheet("Industry")
    sh = _Sheet.__new__(_Sheet)
    sh.ws, sh.wb = ws, wb
    for i, (h, wdt) in enumerate(zip(["Metric", "Company", "Industry", "Total market", "Company formula / source"],
                                     [48, 14, 14, 14, 70]), start=1):
        c = ws.cell(row=1, column=i, value=h)
        c.font, c.fill = HEADER_FONT, HEADER_FILL
        ws.column_dimensions[get_column_letter(i)].width = wdt
    ws.freeze_panes = "A2"
    r = 2
    ws.cell(row=r, column=1, value=f"{comp.ticker} in '{comp.industry}' ({comp.industry_source}); Damodaran data "
                                   f"as of {comp.table.as_of} ({comp.table.source})").font = SECTION_FONT
    r += 2
    ws.cell(row=r, column=1, value="Company inputs ($M, SEC EDGAR)").font = SECTION_FONT
    r += 1
    inputs = [
        ("Co_Revenue", "Revenue, TTM", _m(f.revenue)),
        ("Co_Gross_profit", "Gross profit, TTM", _m(f.gross_profit)),
        ("Co_EBIT", "EBIT, TTM", _m(f.ebit)),
        ("Co_Net_income", "Net income, TTM", _m(f.net_income)),
        ("Co_DA", "Depreciation & amortization, TTM", _m(f.depreciation)),
        ("Co_Capex", "Capital expenditures, TTM", _m(f.capex)),
        ("Co_Pretax", "Income before taxes, TTM", _m(f.pretax_income)),
        ("Co_Tax", "Provision for income taxes, TTM", _m(f.income_tax)),
        ("Co_Equity", f"Book equity, {f.balance_sheet_date}", _m(f.book_equity)),
        ("Co_Debt", f"Book debt incl. finance leases, {f.balance_sheet_date}", _m(f.book_debt)),
        ("Co_Cash", f"Cash + short-term investments, {f.balance_sheet_date}", _m(f.cash)),
        ("Co_Rev_FY_latest", f"Revenue, FY ending {f.fy_latest}", _m(f.revenue_latest_fy)),
        ("Co_Rev_FY_earliest", f"Revenue, FY ending {f.fy_earliest}", _m(f.revenue_earliest_fy)),
        ("Co_CAGR_years", "Years between them", f.cagr_years or None),
    ]
    have = {}
    for name, label, value in inputs:
        ws.cell(row=r, column=1, value=label)
        c = ws.cell(row=r, column=2, value=value)
        c.font, c.number_format = INPUT_FONT, ("0" if name == "Co_CAGR_years" else FMT_USD)
        ws.cell(row=r, column=5, value="input" if value is not None else "not tagged")
        sh.name(name, col=2, row=r)
        have[name] = value is not None
        r += 1
    r += 1
    ws.cell(row=r, column=1, value="Company vs industry").font = SECTION_FONT
    r += 1

    def ok(*names):
        return all(have.get(n, True) for n in names)

    ic = "(Co_Equity+Co_Debt-Co_Cash)"
    eff_ok = ok("Co_Tax", "Co_Pretax") and comp.company.values.get("effective_tax_rate") is not None
    ic_ok = ok("Co_Equity", "Co_Debt") and comp.company.values.get("sales_to_capital") is not None
    has_wacc = comp.company.values.get("cost_of_capital") is not None
    formulas = {
        "revenue_cagr_5y": ("=(Co_Rev_FY_latest/Co_Rev_FY_earliest)^(1/Co_CAGR_years)-1",
                            ok("Co_Rev_FY_latest", "Co_Rev_FY_earliest", "Co_CAGR_years")
                            and comp.company.values.get("revenue_cagr_5y") is not None),
        "gross_margin": ("=Co_Gross_profit/Co_Revenue", ok("Co_Gross_profit", "Co_Revenue")),
        "operating_margin": ("=Co_EBIT/Co_Revenue", ok("Co_EBIT", "Co_Revenue")),
        "ebitda_margin": ("=(Co_EBIT+Co_DA)/Co_Revenue", ok("Co_EBIT", "Co_DA", "Co_Revenue")),
        "net_margin": ("=Co_Net_income/Co_Revenue", ok("Co_Net_income", "Co_Revenue")),
        "sales_to_capital": (f"=Co_Revenue/{ic}", ic_ok and ok("Co_Revenue")),
        "net_capex_to_sales": ("=(Co_Capex-Co_DA)/Co_Revenue", ok("Co_Capex", "Co_DA", "Co_Revenue")),
        "effective_tax_rate": ("=Co_Tax/Co_Pretax", eff_ok),
        "roc": (f"=Co_EBIT*(1-Co_Eff_tax)/{ic}", eff_ok and ic_ok and ok("Co_EBIT")),
        "beta": ("=Beta", has_wacc),
        "de_ratio": ("=(MV_debt+Lease_PV)/E", has_wacc),
        "unlevered_beta": ("=Beta/(1+(1-Tax)*Co_DE)", has_wacc),
        "cost_of_equity": ("=Ke", has_wacc),
        "cost_of_debt": ("=Kd", has_wacc),
        "debt_weight": ("=Co_DE/(1+Co_DE)", has_wacc),
        "cost_of_capital": ("=WACC", has_wacc),
    }
    names = {"effective_tax_rate": "Co_Eff_tax", "de_ratio": "Co_DE"}
    fmt_map = {"rate": FMT_PCT, "multiple": '0.00"x"', "number": FMT_NUM, "count": "0"}
    for col in di.COLUMNS:
        if col.key == "firms":
            continue
        ws.cell(row=r, column=1, value=col.label)
        formula, good = formulas.get(col.key, (None, False))
        value = formula if good else comp.company.values.get(col.key)
        if value is not None and not (isinstance(value, float) and pd.isna(value)):
            ws.cell(row=r, column=2, value=value).number_format = fmt_map[col.fmt]
        if col.key in names:
            sh.name(names[col.key], col=2, row=r)
        for cidx, ind in ((3, comp.industry), (4, di.TOTAL_MARKET)):
            v = comp.table.value(ind, col.key)
            if v is not None:
                c = ws.cell(row=r, column=cidx, value=v)
                c.number_format, c.font = fmt_map[col.fmt], INPUT_FONT
        how = comp.company.formulas.get(col.key, "")
        ws.cell(row=r, column=5, value=(formula.lstrip("=") + "  |  " + how) if good else how)
        r += 1
    r += 1
    ws.cell(row=r, column=1, value=f"Industry: {int(comp.table.value(comp.industry, 'firms') or 0)} US firms. "
                                   "Source: Damodaran Online, pages.stern.nyu.edu/~adamodar (margin, histgr, capex, "
                                   "fundgrEB, betas, wacc datasets). His figures aggregate across the industry's firms.")


def build_valuation_workbook(w, industry=None) -> bytes:
    """`w` is a valuation.Wacc; `industry` an optional
    damodaran_industry.IndustryComparison. Returns the .xlsx file's bytes."""
    d = w.debt
    wb = Workbook()
    sh = _Sheet(wb, "WACC", ["Section", "Item", "Value", "Formula", "Source"], [20, 44, 14, 44, 60], first=True)
    beta_names = _beta_sheet(wb, w.beta_estimate)

    # --- Cost of equity
    S = "Cost of equity"
    _input(sh, S, "Risk-free rate (10Y Treasury)", w.risk_free, FMT_PCT, f"FRED DGS10, {w.risk_free_as_of}", "rf")
    if w.beta_choice == "industry" and w.industry_unlevered_beta is not None:
        _input(sh, S, f"Industry unlevered beta, cash-corrected ({w.industry})", w.industry_unlevered_beta, FMT_NUM,
               f"Damodaran betas.xls, {w.industry_as_of}", "Industry_unlevered_beta")
        _calc(sh, S, "Beta (bottom-up: relevered at company D/E)",
              "=Industry_unlevered_beta*(1+(1-Tax)*(MV_debt+Lease_PV)/E)", FMT_NUM,
              "Hamada: unlevered x (1 + (1 - t) x D/E), D incl. operating leases", "Beta")
    elif w.beta_choice in beta_names:
        label = "Blume-adjusted" if w.beta_choice == "adjusted" else "raw"
        _calc(sh, S, f"Beta ({label} regression)", f"={beta_names[w.beta_choice]}", FMT_NUM,
              "Beta regression sheet", "Beta")
    else:
        _input(sh, S, "Beta", w.beta, FMT_NUM, w.beta_source, "Beta")
    _input(sh, S, "Equity risk premium (implied)", w.erp, FMT_PCT, f"Damodaran, {w.erp_as_of} ({w.erp_source})", "ERP")
    _input(sh, S, f"Country risk premium ({w.country}, vs US)", w.country_risk_premium, FMT_PCT,
           f"Damodaran country table, {w.country_table_as_of}", "CRP")
    _calc(sh, S, "Cost of equity", "=rf+Beta*(ERP+CRP)", FMT_PCT, "CAPM, Damodaran's beta approach", "Ke")

    # --- Cost of debt
    S = "Cost of debt"
    ebit, interest = d.ebit_ttm, d.interest_expense_ttm
    _input(sh, S, "EBIT, TTM ($M)", _m(ebit), FMT_USD, "SEC EDGAR, trailing four quarters", "EBIT")
    _input(sh, S, "Interest expense, TTM ($M)", _m(interest), FMT_USD, "SEC EDGAR, trailing four quarters", "Interest")
    _calc(sh, S, "Interest coverage", "=EBIT/Interest", FMT_MULT, "EBIT / interest", "Coverage",
          fallback=d.interest_coverage, ok=bool(ebit and interest))
    _write_value_row(sh, S, "Synthetic rating", d.rating, None, "lookup: coverage in Damodaran's table "
                     "(see Credit spreads sheet)", f"Damodaran, {d.ratings_as_of} ({d.ratings_source})")
    spread = d.oas_spread if d.spread_source == "oas" else d.damodaran_spread
    spread_src = (f"ICE BofA {d.oas_bucket} OAS, FRED {d.oas_as_of}" if d.spread_source == "oas"
                  else "Damodaran ratings table")
    _input(sh, S, "Credit spread", spread, FMT_PCT, spread_src, "Spread")
    _input(sh, S, f"Country default spread ({w.country}, vs US)", w.country_default_spread, FMT_PCT,
           "Damodaran country table", "Country_spread")
    _calc(sh, S, "Pre-tax cost of debt", "=rf+Country_spread+Spread", FMT_PCT, "", "Kd")
    _input(sh, S, "Marginal tax rate", w.tax_rate, FMT_PCT, w.tax_rate_source, "Tax")
    _calc(sh, S, "After-tax cost of debt", "=Kd*(1-Tax)", FMT_PCT, "", "Kd_after")

    # --- Market value of debt
    S = "Capital structure"
    _input(sh, S, "Book debt incl. finance leases ($M)", _m(d.book_total_debt), FMT_USD,
           f"SEC EDGAR, {d.balance_sheet_date}", "Book_debt")
    _input(sh, S, "Book debt excl. finance leases ($M)", _m(d.book_debt_ex_leases), FMT_USD,
           f"SEC EDGAR, {d.balance_sheet_date}", "Book_debt_ex_leases")
    _input(sh, S, "Finance leases, at book ($M)", _m(d.finance_leases) or 0.0, FMT_USD,
           "SEC EDGAR (already discounted under ASC 842)", "Finance_leases")
    _calc(sh, S, "Effective coupon", "=Interest/Book_debt", FMT_PCT, "TTM interest / book debt incl. leases",
          "Coupon", fallback=d.effective_coupon if d.effective_coupon is not None else d.pre_tax_cost_of_debt,
          ok=bool(interest and d.book_total_debt))
    mv_ok = d.market_value_debt_ex_leases is not None and d.book_debt_ex_leases
    if d.market_value_method == "maturity schedule" and d.debt_schedule is not None and mv_ok:
        face, pv = _schedule_sheet(wb, "Debt schedule", d.debt_schedule.annual_amounts(), "bond",
                                   d.debt_schedule.as_of, d.debt_schedule.notes)
        _calc(sh, S, "Market value / face (Plan A)", f"={pv}/{face}", FMT_RATIO,
              "Debt schedule sheet: maturities priced as one amortizing bond at Kd", "MV_ratio")
        _calc(sh, S, "Market value of debt excl. leases ($M)", "=MV_ratio*Book_debt_ex_leases", FMT_USD,
              "ratio applied to today's book debt", "MV_debt_ex_leases")
    elif d.market_value_method == "assumed maturity" and mv_ok:
        _input(sh, S, "Assumed maturity, years (Plan B)", d.weighted_average_maturity, "0.0",
               "no SEC maturity schedule tagged", "N_years")
        _calc(sh, S, "Interest used as coupon ($M)", "=Interest", FMT_USD, "", "PlanB_interest",
              fallback=_m(d.pre_tax_cost_of_debt * (d.book_debt_ex_leases or 0)), ok=bool(interest))
        _calc(sh, S, "Market value of debt excl. leases ($M)",
              "=PlanB_interest*(1-(1+Kd)^-N_years)/Kd+Book_debt_ex_leases/(1+Kd)^N_years", FMT_USD,
              "Damodaran level-coupon bond: coupon annuity + PV of face", "MV_debt_ex_leases")
    else:
        _input(sh, S, "Market value of debt excl. leases ($M)", _m(d.market_value_debt_ex_leases) or 0.0,
               FMT_USD, "no balance-sheet debt found", "MV_debt_ex_leases")
    _calc(sh, S, "Market value of debt incl. finance leases ($M)", "=MV_debt_ex_leases+Finance_leases",
          FMT_USD, "", "MV_debt")

    lease_pv_m = _m(d.operating_lease_pv) or 0.0
    sched = d.operating_lease_schedule
    if sched is not None and d.operating_lease_pv:
        face, pv = _schedule_sheet(wb, "Operating leases", sched.annual_amounts(), "plain", sched.as_of, sched.notes)
        # Same scaling as valuation.build_cost_of_debt: PV / liability at the
        # 10-K date, applied to today's reported liability (when both exist).
        then, now = d.operating_lease_liability_at_schedule, d.operating_lease_liability_reported
        if then and now and sched.as_of != d.balance_sheet_date:
            _input(sh, S, "Operating lease liability at the 10-K date ($M)", _m(then), FMT_USD,
                   f"SEC EDGAR, {sched.as_of}", "Lease_liability_then")
            _input(sh, S, "Operating lease liability, latest ($M)", _m(now), FMT_USD,
                   f"SEC EDGAR, {d.balance_sheet_date}", "Lease_liability_now")
            _calc(sh, S, "Operating leases, capitalized ($M)", f"={pv}/Lease_liability_then*Lease_liability_now",
                  FMT_USD, "PV of lease payments at Kd, scaled to today's liability", "Lease_PV")
        else:
            _calc(sh, S, "Operating leases, capitalized ($M)", f"={pv}", FMT_USD,
                  "PV of lease payments at Kd (Operating leases sheet)", "Lease_PV")
    else:
        _input(sh, S, "Operating leases, capitalized ($M)", lease_pv_m, FMT_USD, "none found", "Lease_PV")
    _input(sh, S, "Count operating leases as debt? (1 = yes)", 1 if w.includes_operating_leases else 0, "0",
           "Valuation tab toggle", "Include_leases")
    _calc(sh, S, "Debt used in WACC ($M)", "=MV_debt+Include_leases*Lease_PV", FMT_USD, "", "D")
    _input(sh, S, "Market value of equity ($M)", _m(w.market_value_of_equity), FMT_USD, "Finviz market cap", "E")
    _calc(sh, S, "Equity weight E/(D+E)", "=E/(D+E)", FMT_PCT, "", "We")
    _calc(sh, S, "Debt weight D/(D+E)", "=D/(D+E)", FMT_PCT, "", "Wd")

    _section(sh, "WACC")
    _calc(sh, "WACC", "WACC", "=We*Ke+Wd*Kd*(1-Tax)", FMT_PCT, "market-value weights", "WACC")

    # --- EVA
    S = "Economic Value Added"
    _calc(sh, S, "NOPAT = EBIT x (1 - t) ($M)", "=EBIT*(1-Tax)", FMT_USD, "", "NOPAT",
          fallback=None, ok=ebit is not None)
    _input(sh, S, "Book equity ($M)", _m(d.book_equity), FMT_USD, f"SEC EDGAR, {d.balance_sheet_date}", "Book_equity")
    ic_ok = w.invested_capital is not None
    _calc(sh, S, "Invested capital = equity + debt ($M)", "=Book_equity+Book_debt", FMT_USD, "book values",
          "Invested_capital", fallback=None, ok=ic_ok)
    _calc(sh, S, "ROIC = NOPAT / invested capital", "=NOPAT/Invested_capital", FMT_PCT, "", "ROIC",
          fallback=None, ok=ic_ok and ebit is not None)
    _calc(sh, S, "ROIC - WACC", "=ROIC-WACC", FMT_PCT, "value created per $ of capital", "EVA_spread",
          fallback=None, ok=ic_ok and ebit is not None)
    _calc(sh, S, "EVA = NOPAT - WACC x invested capital ($M)", "=NOPAT-WACC*Invested_capital", FMT_USD,
          "Bloomberg EVA: EBIT(1-t) - WACC x (equity + debt)", "EVA", fallback=None,
          ok=ic_ok and ebit is not None)

    for row in sh.ws.iter_rows(min_row=2, max_col=5):
        row[3].alignment = Alignment(wrap_text=False)

    _credit_sheet(wb, w.credit_matrix)
    if industry is not None:
        _industry_sheet(wb, industry)

    notes_ws = wb.create_sheet("Notes")
    notes_ws.column_dimensions["A"].width = 120
    lines = [
        f"{w.ticker} cost of capital, generated {dt.date.today().isoformat()} by the Financial Terminal.",
        "Dollar figures in $ millions; rates as decimals shown as %.",
        "Blue numbers are inputs (with their source in column E of the WACC sheet); black numbers are formulas.",
        "Named cells (Formulas > Name Manager): rf, Beta, ERP, CRP, Ke, Kd, Tax, D, E, WACC, EVA ...",
        "",
        "Warnings from the calculation:",
    ] + [f"- {n}" for n in w.notes] + ([] if w.notes else ["- none"])
    for i, line in enumerate(lines, start=1):
        notes_ws.cell(row=i, column=1, value=line)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# DCF (Tier 9c): Damodaran's FCFF model as live formulas
# ---------------------------------------------------------------------------

# (field, Excel name, label, format, in $ millions?)
_DCF_INPUTS = [
    ("revenue", "Revenue_base", "Revenue, base year (TTM)", FMT_USD, True),
    ("ebit", "EBIT_base", "EBIT, base year (TTM)", FMT_USD, True),
    ("revenue_growth_next_year", "g_1", "Revenue growth, next year", FMT_PCT, False),
    ("revenue_cagr_2_5", "g_2_5", "Revenue growth (CAGR), years 2-5", FMT_PCT, False),
    ("operating_margin_next_year", "Margin_1", "Operating margin, next year", FMT_PCT, False),
    ("target_operating_margin", "Margin_target", "Target operating margin", FMT_PCT, False),
    ("margin_convergence_year", "Convergence_year", "Year the target margin is reached", "0", False),
    ("effective_tax_rate", "Tax_effective", "Effective tax rate (years 1-5)", FMT_PCT, False),
    ("marginal_tax_rate", "Tax_marginal", "Marginal tax rate (terminal)", FMT_PCT, False),
    ("sales_to_capital_1_5", "S2C_1_5", "Sales to capital, years 1-5", '0.00"x"', False),
    ("sales_to_capital_6_10", "S2C_6_10", "Sales to capital, years 6-10", '0.00"x"', False),
    ("initial_cost_of_capital", "WACC_initial", "Initial cost of capital (years 1-5)", FMT_PCT, False),
    ("risk_free_rate", "Rf_dcf", "Risk-free rate", FMT_PCT, False),
    ("terminal_growth", "g_stable", "Growth after year 10", FMT_PCT, False),
    ("terminal_cost_of_capital", "WACC_stable", "Cost of capital after year 10", FMT_PCT, False),
    ("terminal_roic", "RONIC", "Return on capital after year 10", FMT_PCT, False),
    ("probability_of_failure", "P_failure", "Probability of failure", FMT_PCT, False),
    ("distress_proceeds_pct", "Distress_pct", "Distress proceeds, % of operating asset value", FMT_PCT, False),
    ("debt", "Debt_dcf", "Debt", FMT_USD, True),
    ("minority_interests", "Minority", "Minority interests", FMT_USD, True),
    ("cash", "Cash_dcf", "Cash + short-term investments", FMT_USD, True),
    ("non_operating_assets", "NonOp", "Non-operating assets", FMT_USD, True),
    ("options_value", "Options", "Value of options", FMT_USD, True),
    ("shares", "Shares_m", "Shares outstanding (millions)", FMT_USD1, True),
    ("price", "Price", "Price per share ($)", "0.00", False),
]


def build_dcf_workbook(result, consensus=None) -> bytes:
    """`result` is a dcf.DcfResult. Every projected figure is an Excel
    formula on the blue inputs, so changing a driver re-values the company."""
    import dcf as dcf_mod

    i = result.inputs
    wb = Workbook()
    ws = wb.active
    ws.title = "DCF"
    widths = [44, 14] + [13] * 11 + [13]
    for col, wdt in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(col)].width = wdt
    ws.cell(row=1, column=1, value=f"{i.ticker}: discounted cash flow (Damodaran FCFF model)").font = Font(bold=True, size=13)
    ws.cell(row=2, column=1, value="Blue = input (source in column G); black = formula. Dollars in $ millions.")

    # --- Inputs
    r = 4
    for c, h in enumerate(["Input", "Value", "Company today", "Industry", "Total market", "", "Source / story"], start=1):
        cell = ws.cell(row=r, column=c, value=h)
        cell.font, cell.fill = HEADER_FONT, HEADER_FILL
    r += 1
    comp_fmt = {"rate": FMT_PCT, "multiple": '0.00"x"'}
    for key, name, label, fmt, millions in _DCF_INPUTS:
        v = getattr(i, key)
        ws.cell(row=r, column=1, value=label)
        cell = ws.cell(row=r, column=2, value=(_m(v) if millions else v))
        cell.number_format, cell.font = fmt, INPUT_FONT
        wb.defined_names[name] = DefinedName(name, attr_text=f"'DCF'!$B${r}")
        cmp_ = i.comparisons.get(key)
        if cmp_:
            kind = dcf_mod.INPUT_LABELS.get(key, ("", "", "rate"))[2]
            for off, val in enumerate(cmp_):
                if val is not None and not (isinstance(val, float) and pd.isna(val)):
                    ws.cell(row=r, column=3 + off, value=val).number_format = comp_fmt.get(kind, FMT_NUM)
        _text(ws, r, 7, i.sources.get(key, "your input"))
        r += 1

    # --- Year-by-year table
    r += 1
    header_row = r
    cols = ["", "Base"] + [str(t) for t in range(1, 11)] + ["Terminal"]
    for c, h in enumerate(cols, start=1):
        cell = ws.cell(row=r, column=c, value=h)
        cell.font, cell.fill = HEADER_FONT, HEADER_FILL
    r += 1
    year_row = r
    ws.cell(row=r, column=1, value="Year (t)")
    for c in range(2, 15):
        ws.cell(row=r, column=c, value=c - 2)  # Base = 0 ... Terminal = 11
    rows = {}
    labels = ["Revenue growth", "Revenue", "Operating margin", "EBIT (operating income)", "Tax rate",
              "EBIT x (1 - t)", "Sales to capital", "Reinvestment", "FCFF", "Cost of capital",
              "Cumulative discount factor", "PV of FCFF"]
    for k, label in enumerate(labels, start=1):
        rows[label] = year_row + k
        ws.cell(row=year_row + k, column=1, value=label)

    def at(label, col):
        return f"{get_column_letter(col)}{rows[label]}"

    fmts = {"Revenue growth": FMT_PCT, "Revenue": FMT_USD, "Operating margin": FMT_PCT,
            "EBIT (operating income)": FMT_USD, "Tax rate": FMT_PCT, "EBIT x (1 - t)": FMT_USD,
            "Sales to capital": '0.00"x"', "Reinvestment": FMT_USD, "FCFF": FMT_USD, "Cost of capital": FMT_PCT,
            "Cumulative discount factor": FMT_RATIO, "PV of FCFF": FMT_USD}
    base, term = 2, 14
    put = lambda label, col, formula: ws.cell(row=rows[label], column=col, value=formula)  # noqa: E731
    put("Revenue", base, "=Revenue_base")
    put("Operating margin", base, "=EBIT_base/Revenue_base")
    put("EBIT (operating income)", base, "=EBIT_base")
    put("Tax rate", base, "=Tax_effective")
    for col in range(3, 13):  # years 1..10
        t = f"{get_column_letter(col)}${year_row}"
        prev = col - 1
        put("Revenue growth", col, f"=IF({t}=1,g_1,IF({t}<=5,g_2_5,g_2_5-(g_2_5-g_stable)*({t}-5)/5))")
        put("Revenue", col, f"={at('Revenue', prev)}*(1+{at('Revenue growth', col)})")
        put("Operating margin", col,
            f"=IF({t}>=Convergence_year,Margin_target,Margin_1+(Margin_target-Margin_1)*({t}-1)/(Convergence_year-1))")
        put("EBIT (operating income)", col, f"={at('Revenue', col)}*{at('Operating margin', col)}")
        put("Tax rate", col, f"=IF({t}<=5,Tax_effective,Tax_effective+(Tax_marginal-Tax_effective)*({t}-5)/5)")
        put("EBIT x (1 - t)", col, f"={at('EBIT (operating income)', col)}*(1-{at('Tax rate', col)})")
        put("Sales to capital", col, f"=IF({t}<=5,S2C_1_5,S2C_6_10)")
        put("Reinvestment", col, f"=({at('Revenue', col)}-{at('Revenue', prev)})/{at('Sales to capital', col)}")
        put("FCFF", col, f"={at('EBIT x (1 - t)', col)}-{at('Reinvestment', col)}")
        put("Cost of capital", col,
            f"=IF({t}<=5,WACC_initial,WACC_initial+(WACC_stable-WACC_initial)*({t}-5)/5)")
        prev_df = "1" if col == 3 else at("Cumulative discount factor", prev)
        put("Cumulative discount factor", col, f"={prev_df}/(1+{at('Cost of capital', col)})")
        put("PV of FCFF", col, f"={at('FCFF', col)}*{at('Cumulative discount factor', col)}")
    put("Revenue growth", term, "=g_stable")
    put("Revenue", term, f"={at('Revenue', 12)}*(1+g_stable)")
    put("Operating margin", term, "=Margin_target")
    put("EBIT (operating income)", term, f"={at('Revenue', term)}*{at('Operating margin', term)}")
    put("Tax rate", term, "=Tax_marginal")
    put("EBIT x (1 - t)", term, f"={at('EBIT (operating income)', term)}*(1-{at('Tax rate', term)})")
    put("Reinvestment", term, f"=g_stable/RONIC*{at('EBIT x (1 - t)', term)}")
    put("FCFF", term, f"={at('EBIT x (1 - t)', term)}-{at('Reinvestment', term)}")
    put("Cost of capital", term, "=WACC_stable")
    for label, rr in rows.items():
        for col in range(2, 15):
            ws.cell(row=rr, column=col).number_format = fmts[label]

    # --- Valuation
    r = rows["PV of FCFF"] + 2
    ws.cell(row=r, column=1, value="Valuation").font = SECTION_FONT
    r += 1
    fc = rows["FCFF"]
    steps = [
        ("PV of FCFF, years 1-10", f"=SUM(C{rows['PV of FCFF']}:L{rows['PV of FCFF']})", FMT_USD, "PV_FCFF"),
        ("Terminal value", f"=N{fc}/(WACC_stable-g_stable)", FMT_USD, "Terminal_value"),
        ("PV of terminal value", f"=Terminal_value*L{rows['Cumulative discount factor']}", FMT_USD, "PV_terminal"),
        ("Value of operating assets (going concern)", "=PV_FCFF+PV_terminal", FMT_USD, "Operating_value_gc"),
        ("Value of operating assets (after failure risk)",
         "=Operating_value_gc*(1-P_failure)+P_failure*Distress_pct*Operating_value_gc", FMT_USD, "Operating_value"),
        ("- Debt", "=-Debt_dcf", FMT_USD, None),
        ("- Minority interests", "=-Minority", FMT_USD, None),
        ("+ Cash", "=Cash_dcf", FMT_USD, None),
        ("+ Non-operating assets", "=NonOp", FMT_USD, None),
        ("Value of equity", "=Operating_value-Debt_dcf-Minority+Cash_dcf+NonOp", FMT_USD, "Equity_value"),
        ("- Value of options", "=-Options", FMT_USD, None),
        ("Value of equity in common stock", "=Equity_value-Options", FMT_USD, "Common_equity_value"),
        ("Estimated value per share ($)", "=Common_equity_value/Shares_m", "0.00", "Value_per_share"),
        ("Price ($)", "=Price", "0.00", None),
        ("Value / price - 1", "=IF(Price>0,Value_per_share/Price-1,\"\")", FMT_PCT, "Upside"),
    ]
    for label, formula, fmt, name in steps:
        ws.cell(row=r, column=1, value=label)
        c = ws.cell(row=r, column=2, value=formula)
        c.number_format = fmt
        ws.cell(row=r, column=3, value=formula.lstrip("="))
        if name:
            wb.defined_names[name] = DefinedName(name, attr_text=f"'DCF'!$B${r}")
        r += 1
    ws.freeze_panes = ws.cell(row=header_row + 1, column=2)

    if consensus is not None:
        _consensus_sheet(wb, consensus)

    # --- Stories and notes
    notes = wb.create_sheet("Story & notes")
    notes.column_dimensions["A"].width = 24
    notes.column_dimensions["B"].width = 110
    lines = [("Story", "")] + [(k.replace("_", " ").title(), v) for k, v in i.stories.items() if v] + [
        ("", ""),
        ("Model", "Damodaran's FCFF valuation (fcffsimpleginzu): growth for 10 years, margins converging to a "
                  "target, reinvestment = change in revenue / sales-to-capital, cost of capital moving to a "
                  "mature rate in years 6-10, terminal reinvestment = g / RONIC."),
        ("Generated", f"{dt.date.today().isoformat()} by the Financial Terminal"),
    ] + [("Warning", n) for n in result.notes]
    for k, (a, b) in enumerate(lines, start=1):
        notes.cell(row=k, column=1, value=a).font = SECTION_FONT if a == "Story" else Font()
        _text(notes, k, 2, b)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _consensus_sheet(wb, c) -> None:
    """Analyst consensus: the Street's revenue / EBIT by fiscal year (blue
    inputs) and the drivers the DCF takes from them, as formulas."""
    ws = wb.create_sheet("Consensus")
    for col, wdt in zip("ABCDEFGHIJ", [20, 14, 14, 14, 14, 12, 14, 12, 10, 60]):
        ws.column_dimensions[col].width = wdt
    ws.cell(row=1, column=1, value=f"{c.ticker}: analyst consensus").font = Font(bold=True, size=13)
    _text(ws, 2, 1, f"Source: {c.source}, as of {c.as_of}. FY0 = last 10-K (SEC), fiscal year ending "
                    f"{c.fy0_end}. $ millions; blue = input, black = formula.")
    hdr = ["Year", "Fiscal year end", "Revenue", "Low", "High", "Growth", "EBIT", "Op. margin", "Analysts"]
    for k, h in enumerate(hdr, start=1):
        cell = ws.cell(row=4, column=k, value=h)
        cell.font, cell.fill = HEADER_FONT, HEADER_FILL
    rows = [("FY0 (SEC actual)", c.fy0_end, c.fy0_revenue, None, None, c.fy0_ebit, None)] + [
        (f"FY+{k}", e.fiscal_year_end, e.revenue, e.revenue_low, e.revenue_high, e.ebit, e.analysts_revenue)
        for k, e in enumerate(c.estimates, start=1)]
    first = 5
    for i, (label, end, rev, lo, hi, ebit, n) in enumerate(rows):
        r = first + i
        ws.cell(row=r, column=1, value=label)
        ws.cell(row=r, column=2, value=end)
        for col, v in ((3, rev), (4, lo), (5, hi), (7, ebit)):
            if v is not None:
                cell = ws.cell(row=r, column=col, value=_m(v))
                cell.number_format, cell.font = FMT_USD, INPUT_FONT
        if i > 0:
            ws.cell(row=r, column=6, value=f"=C{r}/C{r - 1}-1").number_format = FMT_PCT
        if ebit is not None:
            ws.cell(row=r, column=8, value=f"=G{r}/C{r}").number_format = FMT_PCT
        if n is not None:
            ws.cell(row=r, column=9, value=n)
    last = first + len(rows) - 1
    n_years = len(c.estimates)
    wb.defined_names["Cons_rev_FY0"] = DefinedName("Cons_rev_FY0", attr_text=f"'Consensus'!$C${first}")
    r = last + 2
    ws.cell(row=r, column=1, value="Drivers").font = SECTION_FONT
    d = c.dcf_drivers()
    m_row = first + d["margin_year"] if d["margin_year"] else None
    items = [
        ("Revenue growth, next year", f"=C{first + 1}/C{first}-1", "Cons_g1"),
        (f"Revenue CAGR, {n_years} years", f"=(C{last}/C{first})^(1/{n_years})-1", "Cons_CAGR"),
    ]
    if n_years >= 2:
        items.append(("Implied CAGR, years 2-5", f"=((1+Cons_CAGR)^{n_years}/(1+Cons_g1))^(1/{n_years - 1})-1",
                      "Cons_g_2_5"))
    if m_row:
        items.append((f"Operating margin, FY+{d['margin_year']}", f"=G{m_row}/C{m_row}", "Cons_margin"))
    if c.street_fy0 is not None and c.street_fy0.ebit is not None and c.fy0_ebit:
        r_in = r + len(items) + 1
        items.append(("Street EBIT vs GAAP operating income, FY0", f"=Street_EBIT_FY0/G{first}-1", "Cons_gap"))
        if m_row:
            items.append(("Operating margin on a GAAP basis", "=Cons_margin/(1+Cons_gap)", "Cons_margin_GAAP"))
    else:
        r_in = None
    for k, (label, formula, name) in enumerate(items, start=1):
        ws.cell(row=r + k, column=1, value=label)
        cell = ws.cell(row=r + k, column=3, value=formula)
        cell.number_format = FMT_PCT
        _text(ws, r + k, 4, formula)
        wb.defined_names[name] = DefinedName(name, attr_text=f"'Consensus'!$C${r + k}")
    if r_in is not None:
        rr = r + len(items) + 2
        ws.cell(row=rr, column=1, value="Street EBIT estimate for FY0 ($M)")
        cell = ws.cell(row=rr, column=3, value=_m(c.street_fy0.ebit))
        cell.number_format, cell.font = FMT_USD, INPUT_FONT
        wb.defined_names["Street_EBIT_FY0"] = DefinedName("Street_EBIT_FY0", attr_text=f"'Consensus'!$C${rr}")
    rr = r + len(items) + 4
    for k, note in enumerate(c.notes):
        _text(ws, rr + k, 1, note)
