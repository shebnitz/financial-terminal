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
    ws.cell(row=r, column=5, value=source)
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

def build_valuation_workbook(w) -> bytes:
    """`w` is a valuation.Wacc. Returns the .xlsx file's bytes."""
    d = w.debt
    wb = Workbook()
    sh = _Sheet(wb, "WACC", ["Section", "Item", "Value", "Formula", "Source"], [20, 44, 14, 44, 60], first=True)
    beta_names = _beta_sheet(wb, w.beta_estimate)

    # --- Cost of equity
    S = "Cost of equity"
    _input(sh, S, "Risk-free rate (10Y Treasury)", w.risk_free, FMT_PCT, f"FRED DGS10, {w.risk_free_as_of}", "rf")
    if w.beta_choice in beta_names:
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
