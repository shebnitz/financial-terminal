"""
Offline tests for Tier 9d: analyst consensus (consensus.py), its use in the
DCF defaults, its Excel sheet and the DCF tab's consensus panel. No network.
"""

import io
import os
import shutil
import subprocess
import sys

import openpyxl
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import consensus  # noqa: E402
import damodaran_industry as di  # noqa: E402
import dcf  # noqa: E402
import excel_export  # noqa: E402
import sec_edgar  # noqa: E402
from tests.test_damodaran_industry import _fundamentals, comparison  # noqa: E402,F401
from tests.test_dcf import APP_PATH, _facts  # noqa: E402
from tests.test_excel_export import _named  # noqa: E402
from tests.test_wacc import B, fake_inputs  # noqa: E402,F401

BASE = ("2025-12-31", 100 * B, 20 * B)  # FY0 end, revenue, GAAP operating income


def _fmp_rows():
    """FMP-shaped rows, newest first, FY0 included (as FMP returns them)."""
    rows = []
    for k, (rev, ebit, n) in enumerate([(100, 22, 20), (110, 24.2, 18), (121, 27.83, 16), (130, 30.0, 12),
                                        (140, 33.6, 9), (150, 37.5, 5)]):
        rows.append({"symbol": "X", "date": f"{2025 + k}-12-31", "revenueAvg": rev * B, "revenueLow": rev * 0.9 * B,
                     "revenueHigh": rev * 1.1 * B, "ebitAvg": ebit * B, "ebitLow": None, "ebitHigh": None,
                     "epsAvg": 5.0 + k, "numAnalystsRevenue": n, "numAnalystsEps": n})
    return rows[::-1]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(consensus.config, "CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(consensus, "HISTORY_DIR", str(tmp_path / "hist"))
    monkeypatch.setattr(consensus, "finviz_eps_next_5y", lambda t: 0.12)


class _Resp:
    def __init__(self, status, payload=None, text=""):
        self.status_code, self._payload, self.text = status, payload, text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def _cons(monkeypatch, rows=None):
    monkeypatch.setattr(consensus.requests, "get", lambda *a, **k: _Resp(200, rows or _fmp_rows()))
    return consensus.fmp_consensus("X", base=BASE)


# ---------------------------------------------------------------------------
# The consensus
# ---------------------------------------------------------------------------

def test_drivers_follow_the_definitions(monkeypatch):
    c = _cons(monkeypatch)
    assert c.years == 5 and c.estimates[0].fiscal_year_end == "2026-12-31"
    assert c.street_fy0.revenue == 100 * B
    assert c.revenue_growth_next_year() == pytest.approx(0.10)
    cagr, n = c.revenue_cagr()
    assert n == 5 and cagr == pytest.approx(1.5 ** 0.2 - 1)
    m, year = c.operating_margin_final()
    assert year == 5 and m == pytest.approx(0.25)
    d = c.dcf_drivers()
    assert d["revenue_cagr_2_5"] == pytest.approx((1.5 / 1.1) ** 0.25 - 1)
    assert c.street_vs_gaap() == pytest.approx(22 / 20 - 1)
    assert any("non-GAAP" in n for n in c.notes)
    assert c.finviz_eps_next_5y == 0.12


def test_frame_and_summary(monkeypatch):
    c = _cons(monkeypatch)
    f = c.frame()
    assert list(f["Year"])[:2] == ["FY0 (actual, SEC)", "FY+1"]
    assert f.loc[1, "Growth"] == pytest.approx(0.10)
    assert f.loc[0, "Operating margin"] == pytest.approx(0.20)
    s = c.summary()
    assert s.loc[0, "Analysts"] == 18 and "Rev FY+1 / Rev FY0" in s.loc[0, "Formula"]


def test_fiscal_year_alignment_skips_mismatches_and_gaps():
    est = consensus.parse_fmp(_fmp_rows())
    out, fy0, notes = consensus.align(est, "2025-12-31")
    assert len(out) == 5 and fy0.fiscal_year_end == "2025-12-31"
    # A June fiscal year: December-dated estimates don't line up.
    out, fy0, notes = consensus.align(est, "2025-06-30")
    assert out == [] and fy0 is None and notes
    # A missing FY+2 stops the series at FY+1.
    gap = [e for e in est if e.fiscal_year_end != "2027-12-31"]
    out, _, notes = consensus.align(gap, "2025-12-31")
    assert len(out) == 1 and any("FY+2" in n for n in notes)
    # Retail-style 52/53-week years (late January) still line up.
    nvda = [consensus.Estimate("2027-01-31", 1.0), consensus.Estimate("2028-01-30", 2.0)]
    out, _, _ = consensus.align(nvda, "2026-01-25")
    assert [e.revenue for e in out] == [1.0, 2.0]


def test_short_horizon_uses_the_last_year(monkeypatch):
    rows = [r for r in _fmp_rows() if r["date"] <= "2028-12-31"]
    c = _cons(monkeypatch, rows)
    assert c.revenue_cagr()[1] == 3 and c.operating_margin_final()[1] == 3
    assert any("FY+3 only" in n for n in c.notes)


@pytest.mark.parametrize("status, match", [(402, "free plan"), (401, "API key"), (500, "HTTP 500")])
def test_fmp_errors_are_plain_english(monkeypatch, status, match):
    monkeypatch.setattr(consensus.requests, "get", lambda *a, **k: _Resp(status, text="x"))
    with pytest.raises(consensus.ConsensusError, match=match):
        consensus.fmp_consensus("X", base=BASE)


def test_fmp_responses_are_cached(monkeypatch):
    calls = []

    def get(*a, **k):
        calls.append(k.get("headers"))
        return _Resp(200, _fmp_rows())
    monkeypatch.setattr(consensus.requests, "get", get)
    monkeypatch.setenv("FMP_API_KEY", "local-key")
    consensus.fmp_consensus("X", base=BASE)
    consensus.fmp_consensus("X", base=BASE)
    assert len(calls) == 1 and calls[0] == {"apikey": "local-key"}


def test_manual_entry():
    c = consensus.manual_consensus("X", [110 * B, 121 * B, None, None, None], ebit_final=30.25 * B, analysts=12,
                                   source="Koyfin (manual entry)", base=BASE)
    assert c.years == 2 and c.estimates[1].fiscal_year_end == "2027-12-31"
    assert c.revenue_cagr() == (pytest.approx(0.10), 2)
    assert c.operating_margin_final() == (pytest.approx(0.25), 2)
    assert c.street_vs_gaap() is None
    with pytest.raises(consensus.ConsensusError, match="next year"):
        consensus.manual_consensus("X", [None], base=BASE)


def test_snapshots_build_a_revision_history(monkeypatch):
    c = consensus.manual_consensus("X", [110 * B], base=BASE, as_of="2026-11-01")
    consensus.manual_consensus("X", [115 * B], base=BASE, as_of="2026-12-01")
    consensus.manual_consensus("X", [116 * B], base=BASE, as_of="2026-12-01")  # same day replaces
    h = consensus.history("X")
    assert list(h["date"]) == ["2026-11-01", "2026-12-01"]
    assert h["revenue_growth_next_year"].iloc[-1] == pytest.approx(0.16)
    assert consensus.history("NONE").empty and c.ticker == "X"


# ---------------------------------------------------------------------------
# DCF defaults and Excel
# ---------------------------------------------------------------------------

@pytest.fixture
def dcf_setup(comparison, monkeypatch):
    w, comp = comparison
    monkeypatch.setattr(sec_edgar, "get_cik_for_ticker", lambda t: "0000000000")
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: _facts())
    return w, comp, _cons(monkeypatch)


def test_consensus_drives_the_dcf_defaults(dcf_setup):
    w, comp, c = dcf_setup
    plain = dcf.default_inputs(w, comp)
    i = dcf.default_inputs(w, comp, c)
    d = c.dcf_drivers()
    assert i.revenue_growth_next_year == pytest.approx(0.10)
    assert i.revenue_cagr_2_5 == pytest.approx(d["revenue_cagr_2_5"])
    assert i.target_operating_margin == pytest.approx(0.25 / 1.1)  # on a GAAP basis
    assert i.margin_convergence_year == 5
    assert "GAAP basis" in i.sources["target_operating_margin"]
    assert plain.sales_to_capital_1_5 == i.sales_to_capital_1_5
    dcf.run_dcf(i)


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
def test_consensus_sheet_recalculates(dcf_setup, tmp_path):
    w, comp, c = dcf_setup
    r = dcf.run_dcf(dcf.default_inputs(w, comp, c))
    src = tmp_path / "in" / "d.xlsx"
    src.parent.mkdir()
    src.write_bytes(excel_export.build_dcf_workbook(r, c))
    assert "Consensus" in openpyxl.load_workbook(io.BytesIO(src.read_bytes())).sheetnames
    subprocess.run(["soffice", "--headless", "--convert-to", "xlsx", "--outdir", str(tmp_path), str(src)],
                   check=True, capture_output=True, timeout=180)
    wb = openpyxl.load_workbook(tmp_path / "d.xlsx", data_only=True)
    d = c.dcf_drivers()
    assert _named(wb, "Cons_g1").value == pytest.approx(d["revenue_growth_next_year"])
    assert _named(wb, "Cons_CAGR").value == pytest.approx(d["revenue_cagr"])
    assert _named(wb, "Cons_g_2_5").value == pytest.approx(d["revenue_cagr_2_5"])
    assert _named(wb, "Cons_margin_GAAP").value == pytest.approx(r.inputs.target_operating_margin)
    assert _named(wb, "Value_per_share").value == pytest.approx(r.value_per_share)


# ---------------------------------------------------------------------------
# The DCF tab's consensus panel
# ---------------------------------------------------------------------------

def _tab(monkeypatch, covered=True):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr(sec_edgar, "get_cik_for_ticker", lambda t: "0000000000")
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: _facts())
    monkeypatch.setattr(di, "company_fundamentals", lambda t, ebit=None: _fundamentals())
    monkeypatch.setattr(consensus, "sec_base_year", lambda t: BASE)
    if covered:
        monkeypatch.setattr(consensus.requests, "get", lambda *a, **k: _Resp(200, _fmp_rows()))
    else:
        monkeypatch.setattr(consensus.requests, "get", lambda *a, **k: _Resp(402, text="x"))
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    at.text_input(key="dcf_ticker").set_value("FAKE").run()
    at.button(key="dcf_load").click().run()
    assert not at.exception, at.exception
    return at


def test_tab_loads_fmp_consensus_into_the_inputs(fake_inputs, monkeypatch):
    fake_inputs(industry="Semiconductor")
    at = _tab(monkeypatch)
    assert any("Analyst consensus" in m.value for m in at.markdown)
    assert at.checkbox(key="dcf_use_consensus").value is True
    assert at.number_input(key="dcf_revenue_growth_next_year").value == pytest.approx(10.0)
    at.checkbox(key="dcf_use_consensus").uncheck().run()
    assert not at.exception
    assert at.number_input(key="dcf_revenue_growth_next_year").value != pytest.approx(10.0)


def test_tab_manual_entry_when_not_covered(fake_inputs, monkeypatch):
    fake_inputs(industry="Semiconductor")
    at = _tab(monkeypatch, covered=False)
    assert any("free plan" in w.value for w in at.warning)
    at.number_input(key="dcf_manual_rev_1").set_value(120_000.0)
    at.number_input(key="dcf_manual_rev_2").set_value(132_000.0)
    at.number_input(key="dcf_manual_ebit").set_value(33_000.0)
    at.button(key="dcf_manual_apply").click().run()
    assert not at.exception, at.exception
    assert at.number_input(key="dcf_revenue_growth_next_year").value == pytest.approx(20.0)
    assert at.number_input(key="dcf_target_operating_margin").value == pytest.approx(25.0)
