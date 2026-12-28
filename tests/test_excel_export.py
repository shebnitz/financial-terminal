"""
Offline tests for v1.21's "show your work" additions: Economic Value Added
and the live-formula Excel export (excel_export.py).

The recalculation test opens the exported workbook in LibreOffice, lets it
compute every formula, and checks the results equal the app's own numbers.
It's skipped where LibreOffice isn't installed.
"""

import io
import os
import shutil
import subprocess
import sys

import numpy as np
import openpyxl
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import beta  # noqa: E402
import excel_export  # noqa: E402
import valuation  # noqa: E402
from tests.test_wacc import B, _fake_debt, fake_inputs  # noqa: E402,F401  (fixture reused)

M = 1e6


# ---------------------------------------------------------------------------
# EVA
# ---------------------------------------------------------------------------

def test_eva_math():
    nopat, ic, roic, eva = valuation.economic_value_added(10 * B, 0.25, 40 * B, 20 * B, 0.09)
    assert nopat == pytest.approx(7.5 * B)
    assert ic == pytest.approx(60 * B)
    assert roic == pytest.approx(0.125)
    assert eva == pytest.approx(7.5 * B - 0.09 * 60 * B)
    assert eva == pytest.approx((roic - 0.09) * ic)  # the same thing, as a spread


def test_eva_blanks_rather_than_misleads():
    assert valuation.economic_value_added(None, 0.25, 40 * B, 20 * B, 0.09) == (None, None, None, None)
    assert valuation.economic_value_added(10 * B, 0.25, None, 20 * B, 0.09)[1:] == (None, None, None)
    # Buybacks can push book equity so negative that invested capital isn't positive
    nopat, ic, roic, eva = valuation.economic_value_added(10 * B, 0.25, -30 * B, 20 * B, 0.09)
    assert nopat == pytest.approx(7.5 * B) and ic is None and roic is None and eva is None


def test_build_wacc_reports_eva(fake_inputs):
    fake_inputs(debt=_fake_debt(book_equity=200 * B))
    w = valuation.build_wacc("fake")
    assert w.nopat == pytest.approx(4.6 * B * 0.75)
    assert w.invested_capital == pytest.approx(305 * B)  # equity 200 + book debt 105
    assert w.eva == pytest.approx(w.nopat - w.wacc * 305 * B)
    rows = w.build_up().set_index("Item")
    assert rows.loc["EVA = NOPAT - WACC x invested capital", "Value"] == pytest.approx(w.eva)


def test_build_wacc_notes_missing_eva(fake_inputs):
    fake_inputs(debt=_fake_debt(book_equity=None))
    w = valuation.build_wacc("fake")
    assert w.eva is None and any("EVA not computed" in n for n in w.notes)


# ---------------------------------------------------------------------------
# A fake company whose numbers are internally consistent, so the workbook's
# formulas must reproduce them exactly.
# ---------------------------------------------------------------------------

def _consistent_debt(plan="A", interest=4.0 * B):
    rf, oas = 0.05, 0.008
    kd = rf + oas
    book_ex, fin_leases = 100 * B, 5 * B
    book_total = book_ex + fin_leases
    coupon = interest / book_total if interest else kd
    debt_sched = valuation.PaymentSchedule("2025-12-31", [10 * B, 12 * B, 9 * B, 15 * B, 8 * B], 40 * B)
    if plan == "A":
        mv_ex = valuation.market_value_ratio_from_schedule(debt_sched, coupon, kd) * book_ex
        method, wam, schedule = "maturity schedule", debt_sched.weighted_average_maturity(), debt_sched
    else:
        mv_ex = valuation.level_coupon_market_value(book_ex, interest or kd * book_ex, kd, 5.0)
        method, wam, schedule = "assumed maturity", 5.0, None
    lease_sched = valuation.PaymentSchedule("2025-12-31", [3 * B, 3 * B, 2.5 * B, 2 * B, 2 * B], 6 * B)
    liability_then, liability_now = 15 * B, 18 * B
    lease_pv = valuation.present_value(lease_sched.annual_amounts(), kd) / liability_then * liability_now
    return _fake_debt(
        interest_expense_ttm=interest, interest_coverage=(4.6 * B / interest) if interest else None,
        risk_free=rf, oas_spread=oas, pre_tax_cost_of_debt=kd, book_total_debt=book_total,
        book_debt_ex_leases=book_ex, finance_leases=fin_leases, effective_coupon=interest / book_total if interest else None,
        market_value_method=method, weighted_average_maturity=wam, market_value_debt_ex_leases=mv_ex,
        market_value_of_debt=mv_ex + fin_leases, debt_schedule=schedule, balance_sheet_date="2026-09-30",
        operating_lease_liability_reported=liability_now, operating_lease_pv=lease_pv,
        operating_lease_schedule=lease_sched, operating_lease_liability_at_schedule=liability_then,
        book_equity=250 * B,
    )


def _estimate_with_returns(stock_beta=1.3):
    rng = np.random.default_rng(3)
    dates = pd.date_range("2022-01-31", periods=60, freq="ME")
    m = rng.normal(0.008, 0.04, 60)
    s = stock_beta * m + rng.normal(0, 0.03, 60)
    returns = pd.DataFrame({"stock": s, "market": m}, index=dates)
    fit = beta.ols_beta(returns["stock"], returns["market"])
    return beta.BetaEstimate(
        ticker="FAKE", index_symbol="^SP500TR", index_label="S&P 500 Total Return", years=5, frequency="monthly",
        start="2022-01-31", end="2026-12-31", observations=fit["n"], raw_beta=fit["beta"],
        adjusted_beta=beta.blume_adjust(fit["beta"]), alpha=fit["alpha"], r_squared=fit["r_squared"],
        std_error=fit["std_error"], returns=returns,
    )


def _workbook(w) -> openpyxl.Workbook:
    return openpyxl.load_workbook(io.BytesIO(excel_export.build_valuation_workbook(w)))


def _named(wb, name):
    sheet, cell = list(wb.defined_names[name].destinations)[0]
    return wb[sheet][cell.replace("$", "")]


# ---------------------------------------------------------------------------
# Workbook structure
# ---------------------------------------------------------------------------

def test_workbook_sheets_names_and_formulas(fake_inputs):
    fake_inputs(debt=_consistent_debt("A"), beta_estimate=_estimate_with_returns())
    wb = _workbook(valuation.build_wacc("fake"))
    assert wb.sheetnames == ["WACC", "Beta regression", "Debt schedule", "Operating leases", "Credit spreads", "Notes"]
    for name in ["rf", "Beta", "ERP", "CRP", "Ke", "Kd", "Tax", "D", "E", "WACC", "NOPAT", "EVA"]:
        assert name in wb.defined_names, name
    assert _named(wb, "Ke").value == "=rf+Beta*(ERP+CRP)"
    assert _named(wb, "Kd").value == "=rf+Country_spread+Spread"
    assert _named(wb, "WACC").value == "=We*Ke+Wd*Kd*(1-Tax)"
    assert _named(wb, "EVA").value == "=NOPAT-WACC*Invested_capital"
    assert _named(wb, "Beta").value == "=Beta_adjusted"  # traces to the regression sheet
    assert _named(wb, "Beta_raw").value.startswith("=SLOPE(")
    assert _named(wb, "MV_debt_ex_leases").value == "=MV_ratio*Book_debt_ex_leases"
    assert _named(wb, "E").value == pytest.approx(900 * B / M)  # $ millions
    assert _named(wb, "rf").font.color.rgb.endswith("0000FF")  # inputs in blue


def test_plan_b_writes_the_level_coupon_formula(fake_inputs):
    fake_inputs(debt=_consistent_debt("B"))
    wb = _workbook(valuation.build_wacc("fake"))
    assert "Debt schedule" not in wb.sheetnames
    assert "N_years" in _named(wb, "MV_debt_ex_leases").value


def test_missing_inputs_fall_back_to_values_not_broken_formulas(fake_inputs):
    fake_inputs(debt=_consistent_debt("A", interest=None))
    wb = _workbook(valuation.build_wacc("fake"))
    assert _named(wb, "Coverage").value is None  # no interest -> no coverage, not =EBIT/0
    assert _named(wb, "Coupon").value == pytest.approx(0.058)  # coupon = Kd, as the app does


def test_finviz_or_own_beta_is_an_input(fake_inputs):
    fake_inputs()
    wb = _workbook(valuation.build_wacc("fake", beta=0.8))
    assert _named(wb, "Beta").value == 0.8
    assert "Beta regression" not in wb.sheetnames


# ---------------------------------------------------------------------------
# Recalculated by a real spreadsheet engine
# ---------------------------------------------------------------------------

@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
@pytest.mark.parametrize("plan", ["A", "B"])
def test_formulas_recalculate_to_the_apps_numbers(fake_inputs, tmp_path, plan):
    fake_inputs(debt=_consistent_debt(plan), beta_estimate=_estimate_with_returns())
    w = valuation.build_wacc("fake")
    src = tmp_path / "in" / "v.xlsx"
    src.parent.mkdir()
    src.write_bytes(excel_export.build_valuation_workbook(w))
    subprocess.run(["soffice", "--headless", "--convert-to", "xlsx", "--outdir", str(tmp_path), str(src)],
                   check=True, capture_output=True, timeout=180)
    wb = openpyxl.load_workbook(tmp_path / "v.xlsx", data_only=True)
    expected = {
        "Beta_raw": w.beta_estimate.raw_beta,
        "Beta": w.beta,
        "Ke": w.cost_of_equity,
        "Kd": w.debt.pre_tax_cost_of_debt,
        "MV_debt": w.debt.market_value_of_debt / M,
        "Lease_PV": w.debt.operating_lease_pv / M,
        "D": w.market_value_of_debt / M,
        "WACC": w.wacc,
        "ROIC": w.roic,
        "EVA": w.eva / M,
    }
    for name, value in expected.items():
        assert _named(wb, name).value == pytest.approx(value, rel=1e-9), name
    se = wb["Beta regression"]["F7"].value
    assert se == pytest.approx(w.beta_estimate.std_error, rel=1e-9)
