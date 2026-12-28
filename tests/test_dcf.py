"""
Offline tests for Tier 9c: the DCF model (dcf.py), its defaults, its
live-formula Excel export and the DCF tab. No network.
"""

import io
import os
import shutil
import subprocess
import sys

import openpyxl
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import damodaran_industry as di  # noqa: E402
import dcf  # noqa: E402
import excel_export  # noqa: E402
import sec_edgar  # noqa: E402
from tests.test_damodaran_industry import _fundamentals, comparison  # noqa: E402,F401  (fixture reused)
from tests.test_excel_export import _named  # noqa: E402
from tests.test_wacc import B, fake_inputs  # noqa: E402,F401

APP_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")


def _inputs(**over):
    base = dict(ticker="X", revenue=100 * B, ebit=20 * B, revenue_growth_next_year=0.10, revenue_cagr_2_5=0.08,
                operating_margin_next_year=0.20, target_operating_margin=0.25, margin_convergence_year=5,
                effective_tax_rate=0.20, marginal_tax_rate=0.25, sales_to_capital_1_5=1.5,
                sales_to_capital_6_10=1.2, initial_cost_of_capital=0.09, risk_free_rate=0.04,
                terminal_growth=0.04, terminal_cost_of_capital=0.08, terminal_roic=0.10, debt=20 * B,
                cash=10 * B, shares=1 * B, price=100.0)
    base.update(over)
    return dcf.DcfInputs(**base)


# ---------------------------------------------------------------------------
# The model
# ---------------------------------------------------------------------------

def test_no_growth_company_is_a_perpetuity():
    """Zero growth, flat margin, one tax rate and one cost of capital: value
    = NOPAT / WACC, the textbook perpetuity -- a check on the whole engine."""
    i = _inputs(revenue_growth_next_year=0, revenue_cagr_2_5=0, terminal_growth=0,
                operating_margin_next_year=0.2, target_operating_margin=0.2, effective_tax_rate=0.25,
                initial_cost_of_capital=0.08, terminal_cost_of_capital=0.08, debt=0, cash=0, risk_free_rate=0.04)
    r = dcf.run_dcf(i)
    nopat = 100 * B * 0.2 * 0.75
    assert r.value_of_operating_assets == pytest.approx(nopat / 0.08)
    assert r.table.loc["Reinvestment", "5"] == pytest.approx(0)


def test_paths_follow_damodarans_layout():
    i = _inputs(margin_convergence_year=3)
    g = dcf.growth_path(i)
    assert g[0] == 0.10 and g[1:5] == [0.08] * 4
    assert g[5] == pytest.approx(0.08 - 0.04 / 5) and g[9] == pytest.approx(0.04)
    m = dcf.margin_path(i)
    assert m[0] == 0.20 and m[1] == pytest.approx(0.225) and m[2:] == [0.25] * 8
    assert dcf.margin_path(_inputs(margin_convergence_year=1)) == [0.25] * 10
    t = dcf.tax_path(i)
    assert t[:5] == [0.20] * 5 and t[9] == pytest.approx(0.25)
    c = dcf.cost_of_capital_path(i)
    assert c[:5] == [0.09] * 5 and c[9] == pytest.approx(0.08)


def test_terminal_year_and_reinvestment():
    r = dcf.run_dcf(_inputs())
    t = r.table
    assert t.loc["Revenue", "Terminal"] == pytest.approx(t.loc["Revenue", "10"] * 1.04)
    nopat11 = t.loc["Revenue", "Terminal"] * 0.25 * (1 - 0.25)
    assert t.loc["Reinvestment", "Terminal"] == pytest.approx(0.04 / 0.10 * nopat11)
    assert r.terminal_value == pytest.approx(nopat11 * (1 - 0.4) / (0.08 - 0.04))
    assert t.loc["Reinvestment", "1"] == pytest.approx((110 - 100) * B / 1.5)
    assert r.pv_terminal_value == pytest.approx(r.terminal_value * t.loc["Cumulative discount factor", "10"])


def test_bridge_to_value_per_share():
    i = _inputs(probability_of_failure=0.1, distress_proceeds_pct=0.5, minority_interests=2 * B,
                non_operating_assets=3 * B, options_value=1 * B)
    r = dcf.run_dcf(i)
    op = r.value_of_operating_assets_going_concern * 0.9 + 0.1 * 0.5 * r.value_of_operating_assets_going_concern
    assert r.value_of_operating_assets == pytest.approx(op)
    assert r.value_of_equity == pytest.approx(op - 20 * B - 2 * B + 10 * B + 3 * B)
    assert r.value_per_share == pytest.approx((r.value_of_equity - 1 * B) / B)
    assert r.upside == pytest.approx(r.value_per_share / 100 - 1)
    assert list(r.bridge().columns) == ["Item", "Value", "How"]


@pytest.mark.parametrize("over, match", [
    (dict(terminal_cost_of_capital=0.04), "must exceed"),
    (dict(sales_to_capital_1_5=0), "Sales-to-capital"),
    (dict(shares=0), "Shares"),
    (dict(terminal_roic=0), "Return on capital"),
])
def test_impossible_inputs_are_refused(over, match):
    with pytest.raises(dcf.DcfError, match=match):
        dcf.run_dcf(_inputs(**over))


def test_warnings():
    r = dcf.run_dcf(_inputs(terminal_growth=0.05, terminal_roic=0.07))
    assert any("above the risk-free rate" in n for n in r.notes)
    assert any("destroys value" in n for n in r.notes)
    assert not dcf.run_dcf(_inputs()).notes


def test_mature_cost_of_capital():
    table = di.snapshot_table()
    wd = table.value(di.TOTAL_MARKET, "debt_weight")
    k, got_wd = dcf.mature_cost_of_capital(0.05, 0.046, 0.06, 0.25, table)
    assert got_wd == wd
    assert k == pytest.approx((1 - wd) * 0.096 + wd * 0.06 * 0.75)


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

def _facts(dei_shares=True):
    facts = {"facts": {"us-gaap": {
        "MinorityInterest": {"units": {"USD": [{"end": "2026-09-30", "val": 2 * B, "form": "10-Q", "filed": "x"}]}},
        "WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": [
            {"end": "2026-09-30", "val": 1.1 * B, "form": "10-Q", "filed": "x"}]}},
    }}}
    if dei_shares:
        facts["facts"]["dei"] = {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"end": "2026-10-20", "val": 1.0 * B, "filed": "x"}]}}}
    return facts


@pytest.fixture
def defaults(comparison, monkeypatch):
    w, comp = comparison
    monkeypatch.setattr(sec_edgar, "get_cik_for_ticker", lambda t: "0000000000")
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: _facts())
    return w, comp, dcf.default_inputs(w, comp)


def test_default_inputs(defaults):
    w, comp, i = defaults
    hist = comp.company.values["revenue_cagr_5y"]
    assert i.revenue_growth_next_year == pytest.approx(hist)
    assert i.revenue_cagr_2_5 == pytest.approx((hist + w.risk_free) / 2)
    assert i.operating_margin_next_year == i.target_operating_margin == pytest.approx(i.ebit / i.revenue)
    assert i.sales_to_capital_1_5 == comp.table.value(comp.industry, "sales_to_capital")
    assert i.initial_cost_of_capital == w.wacc
    assert i.terminal_growth == w.risk_free
    assert i.terminal_roic == i.terminal_cost_of_capital
    assert i.debt == w.market_value_of_debt
    assert i.minority_interests == 2 * B and i.shares == 1.0 * B
    assert "cover page" in i.sources["shares"]
    assert i.comparisons["operating_margin_next_year"][1] == comp.table.value(comp.industry, "operating_margin")
    dcf.run_dcf(i)  # the defaults run


def test_shares_fall_back_to_diluted_weighted_average():
    shares, src = dcf._latest_shares(_facts(dei_shares=False))
    assert shares == 1.1 * B and "diluted" in src


def test_inputs_frame_lists_every_driver(defaults):
    frame = dcf.inputs_frame(defaults[2])
    assert len(frame) == len(dcf.INPUT_LABELS)
    assert list(frame.columns) == ["Driver", "Input", "Value", "Format", "Company today", "Industry",
                                   "Total market", "Source"]


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------

def test_dcf_workbook_is_formulas():
    r = dcf.run_dcf(_inputs())
    wb = openpyxl.load_workbook(io.BytesIO(excel_export.build_dcf_workbook(r)))
    assert wb.sheetnames == ["DCF", "Story & notes"]
    assert _named(wb, "g_1").value == 0.10
    assert _named(wb, "Revenue_base").value == pytest.approx(100_000)
    assert _named(wb, "Terminal_value").value == "=N" + _named(wb, "Terminal_value").value.split("=N")[1]
    assert _named(wb, "Value_per_share").value == "=Common_equity_value/Shares_m"


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
def test_dcf_workbook_recalculates_to_the_models_numbers(tmp_path):
    i = _inputs(margin_convergence_year=3, probability_of_failure=0.1, minority_interests=2 * B,
                non_operating_assets=3 * B, options_value=1 * B)
    i.stories = {"Growth": "cloud keeps compounding"}
    r = dcf.run_dcf(i)
    src = tmp_path / "in" / "d.xlsx"
    src.parent.mkdir()
    src.write_bytes(excel_export.build_dcf_workbook(r))
    subprocess.run(["soffice", "--headless", "--convert-to", "xlsx", "--outdir", str(tmp_path), str(src)],
                   check=True, capture_output=True, timeout=180)
    wb = openpyxl.load_workbook(tmp_path / "d.xlsx", data_only=True)
    M = 1e6
    for name, expected in {
        "PV_FCFF": r.pv_fcff / M,
        "Terminal_value": r.terminal_value / M,
        "PV_terminal": r.pv_terminal_value / M,
        "Operating_value": r.value_of_operating_assets / M,
        "Equity_value": r.value_of_equity / M,
        "Value_per_share": r.value_per_share,
        "Upside": r.upside,
    }.items():
        assert _named(wb, name).value == pytest.approx(expected, rel=1e-9), name
    assert wb["Story & notes"]["B2"].value == "cloud keeps compounding"


# ---------------------------------------------------------------------------
# The DCF tab (Streamlit AppTest)
# ---------------------------------------------------------------------------

def _load_tab(monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr(sec_edgar, "get_cik_for_ticker", lambda t: "0000000000")
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: _facts())
    monkeypatch.setattr(di, "company_fundamentals", lambda t, ebit=None: _fundamentals())
    import consensus

    def no_consensus(t, base=None):
        raise consensus.ConsensusError(f"{t}: not covered by Financial Modeling Prep's free plan")
    monkeypatch.setattr(consensus, "fmp_consensus", no_consensus)
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    at.text_input(key="dcf_ticker").set_value("FAKE").run()
    at.button(key="dcf_load").click().run()
    assert not at.exception, at.exception
    return at


def test_dcf_tab_loads_values_and_exports(fake_inputs, monkeypatch):
    fake_inputs(industry="Semiconductor")
    at = _load_tab(monkeypatch)
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Estimated value per share"].startswith("$")
    labels = [d.label for d in at.get("download_button")]
    assert "Export DCF to Excel (live formulas)" in labels and "Export DCF to CSV" in labels
    assert any("Year by year" in m.value for m in at.markdown)


def test_dcf_tab_override_changes_the_value(fake_inputs, monkeypatch):
    fake_inputs(industry="Semiconductor")
    at = _load_tab(monkeypatch)
    before = {m.label: m.value for m in at.metric}["Estimated value per share"]
    at.number_input(key="dcf_target_operating_margin").set_value(60.0).run()
    assert not at.exception
    after = {m.label: m.value for m in at.metric}["Estimated value per share"]
    assert after != before
    frames = [df.value for df in at.dataframe if "Source" in df.value.columns and "Driver" in df.value.columns]
    assert any((f["Source"] == "your override").any() for f in frames)


def test_dcf_tab_shows_impossible_inputs_as_an_error(fake_inputs, monkeypatch):
    fake_inputs(industry="Semiconductor")
    at = _load_tab(monkeypatch)
    at.number_input(key="dcf_terminal_growth").set_value(50.0).run()
    assert not at.exception
    assert any("must exceed" in e.value for e in at.error)


def test_text_starting_with_equals_stays_text():
    i = _inputs()
    i.sources = {"terminal_growth": "= risk-free rate"}
    i.stories = {"Growth": "=SUM(A1)"}
    wb = openpyxl.load_workbook(io.BytesIO(excel_export.build_dcf_workbook(dcf.run_dcf(i))))
    ws = wb["DCF"]
    cells = [c for row in ws.iter_rows() for c in row if c.value == "= risk-free rate"]
    assert cells and cells[0].data_type == "s"
    assert wb["Story & notes"]["B2"].data_type == "s"
