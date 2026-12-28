"""
Offline tests for Tier 9b: Damodaran's industry data (damodaran_industry.py),
the bottom-up industry beta in build_wacc, and the Industry sheet of the
Excel export. No network: his workbooks are mimicked with DataFrames laid
out like his (FAQ sheet with "Date updated", header row "Industry Name").
"""

import io
import os
import shutil
import subprocess
import sys

import openpyxl
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import damodaran_industry as di  # noqa: E402
import damodaran_snapshot  # noqa: E402
import excel_export  # noqa: E402
import valuation  # noqa: E402
from tests.test_excel_export import _consistent_debt, _named  # noqa: E402
from tests.test_wacc import B, fake_inputs  # noqa: E402,F401  (fixture reused)

M = 1e6


def _his_workbook(headers, rows, date="2026-01-05", header_row=7):
    """Sheets shaped like one of his .xls files, read with header=None."""
    faq = pd.DataFrame([["Date updated:", pd.Timestamp(date)], ["Created by:", "Aswath Damodaran"]])
    blank = [[None] * (len(headers) + 1) for _ in range(header_row)]
    body = [["Industry Name"] + headers] + [[name] + values for name, values in rows]
    return {"Variables & FAQ": faq, "Industry Averages": pd.DataFrame(blank + body)}


def _rows(n, make):
    return [(f"Industry {i:02d}", make(i)) for i in range(n)]


# ---------------------------------------------------------------------------
# Parsing his files
# ---------------------------------------------------------------------------

def test_parse_dataset_reads_the_columns_we_use():
    headers = ["Number of firms", "Beta ", "D/E Ratio", "Effective Tax rate", "Unlevered beta", "Cash/Firm value",
               "Unlevered beta corrected for cash", "HiLo Risk"]
    rows = _rows(25, lambda i: [10 + i, 1.1, 0.2, 0.1, 0.95, 0.05, 1.0 + i / 100, 0.5])
    date, parsed = di.parse_dataset(_his_workbook(headers, rows), "betas")
    assert date == "2026-01-05"
    assert len(parsed) == 25
    r = parsed["Industry 03"]
    assert r["beta"] == 1.1 and r["de_ratio"] == 0.2
    # "Unlevered beta" must not be confused with "Unlevered beta corrected for cash"
    assert r["unlevered_beta"] == 0.95
    assert r["unlevered_beta_cash"] == pytest.approx(1.03)


def test_parse_dataset_handles_newlines_in_headers_and_blank_cells():
    headers = ["Number of Firms", "ROC", "Reinvestment\nRate", "Expected Growth in EBIT"]
    rows = _rows(25, lambda i: [5, 0.2, None if i == 0 else 0.5, 0.1])
    _, parsed = di.parse_dataset(_his_workbook(headers, rows), "fundgrEB")
    assert parsed["Industry 01"]["reinvestment_rate"] == 0.5
    assert parsed["Industry 00"]["reinvestment_rate"] is None


@pytest.mark.parametrize("breakage, match", [
    ("missing column", "not found"),
    ("few rows", "only"),
    ("no sheet", "Industry Averages"),
    ("no header", "Industry Name"),
])
def test_parse_dataset_rejects_layouts_it_doesnt_recognize(breakage, match):
    headers = ["Number of Firms", "ROC", "Reinvestment Rate", "Expected Growth in EBIT"]
    rows = _rows(25, lambda i: [5, 0.2, 0.5, 0.1])
    if breakage == "missing column":
        headers = headers[:2] + ["Something else", headers[3]]
    if breakage == "few rows":
        rows = rows[:5]
    sheets = _his_workbook(headers, rows)
    if breakage == "no sheet":
        sheets = {"Variables & FAQ": sheets["Variables & FAQ"]}
    if breakage == "no header":
        sheets["Industry Averages"].iloc[7, 0] = "Sector"
    with pytest.raises(di.IndustryDataError, match=match):
        di.parse_dataset(sheets, "fundgrEB")


def test_snapshot_is_complete_and_matches_columns():
    assert list(damodaran_snapshot.INDUSTRY_COLUMNS) == [c.key for c in di.COLUMNS]
    assert all(len(v) == len(di.COLUMNS) for v in damodaran_snapshot.INDUSTRY_ROWS.values())
    table = di.snapshot_table()
    assert len(table.industries()) > 80
    assert di.TOTAL_MARKET in table.rows and di.TOTAL_MARKET not in table.industries()
    assert table.value("Semiconductor", "unlevered_beta_cash") > 1


def test_industry_table_falls_back_per_file(monkeypatch):
    snap = di.snapshot_table()

    def fake_download(url, cache_name, parser, binary=True):
        if "margin" in url:  # pretend only margin.xls is reachable, with a changed number
            rows = {k: {c.key: v.get(c.key) for c in di.COLUMNS if c.dataset == "margin"} for k, v in snap.rows.items()}
            rows["Semiconductor"]["gross_margin"] = 0.99
            return "2027-01-05", rows
        return None

    monkeypatch.setattr(di, "_cached_download", fake_download)
    table = di.get_industry_table()
    assert table.source == "partial"
    assert table.value("Semiconductor", "gross_margin") == 0.99  # live
    assert table.value("Semiconductor", "beta") == snap.value("Semiconductor", "beta")  # snapshot
    assert table.dates["margin"] == "2027-01-05"

    monkeypatch.setattr(di, "_cached_download", lambda *a, **k: None)
    assert di.get_industry_table().source == "snapshot"


# ---------------------------------------------------------------------------
# Ticker -> industry
# ---------------------------------------------------------------------------

def _company_list(extra=()):
    rows = [(f"NYSE:T{i:04d}", "Semiconductor", "United States") for i in range(1200)]
    rows += [("LSE:VOD", "Telecom (Wireless)", "United Kingdom"),
             ("OTCPK:MSFT", "Wrong listing", "United States"),
             ("NasdaqGS:MSFT", "Software (System & Application)", "United States"),
             ("NYSE:BRK.A", "Diversified", "United States")]
    rows += list(extra)
    return pd.DataFrame(rows, columns=["Exchange:Ticker", "Industry Group", "Country"])


def test_parse_company_list_keeps_us_and_prefers_main_exchanges():
    m = di.parse_company_list(_company_list())
    assert m["MSFT"] == "Software (System & Application)"  # Nasdaq beats OTC
    assert "VOD" not in m  # not a US company
    assert m["BRK.A"] == "Diversified"
    with pytest.raises(di.IndustryDataError):
        di.parse_company_list(_company_list().head(50))


def test_industry_for_ticker_tries_share_class_spellings(monkeypatch):
    monkeypatch.setattr(di, "get_company_industry_map",
                        lambda: {"BRK.A": "Diversified", "GOOGL": "Software (Entertainment)", "MSFT": "Software"})
    monkeypatch.setattr(di, "sibling_tickers",
                        lambda t: {"GOOG": ["GOOGL"], "BRK.B": ["BRK-A"]}.get(t, []))
    assert di.industry_for_ticker("msft") == "Software"
    assert di.industry_for_ticker("GOOG") == "Software (Entertainment)"
    assert di.industry_for_ticker("BRK.B") == "Diversified"
    assert di.industry_for_ticker("ZZZZ") is None
    monkeypatch.setattr(di, "get_company_industry_map", lambda: None)
    assert di.industry_for_ticker("MSFT") is None


# ---------------------------------------------------------------------------
# Formulas
# ---------------------------------------------------------------------------

def test_relever_and_unlever_are_inverses():
    assert di.relever_beta(1.0, 0.5, 0.25) == pytest.approx(1.375)
    assert di.unlever_beta(di.relever_beta(0.8, 0.3, 0.21), 0.3, 0.21) == pytest.approx(0.8)


def test_cagr():
    assert di.cagr(161.051, 100, 5) == pytest.approx(0.10)
    assert di.cagr(100, -5, 5) is None and di.cagr(None, 100, 5) is None and di.cagr(100, 50, 0) is None


def _fundamentals(**over):
    base = dict(revenue=100 * B, gross_profit=60 * B, ebit=30 * B, net_income=20 * B, depreciation=5 * B,
                capex=8 * B, pretax_income=28 * B, income_tax=7 * B, book_equity=50 * B, book_debt=30 * B,
                cash=20 * B, revenue_latest_fy=95 * B, revenue_earliest_fy=50 * B, cagr_years=5,
                fy_latest="2026-06-30", fy_earliest="2021-06-30", balance_sheet_date="2026-09-30")
    base.update(over)
    return di.CompanyFundamentals(**base)


def test_company_metrics_on_damodarans_definitions():
    m = di.company_metrics(_fundamentals(), beta=1.2, market_debt=40 * B, market_equity=400 * B,
                           marginal_tax=0.25, cost_of_equity=0.1, cost_of_debt=0.055, cost_of_capital=0.095)
    v = m.values
    assert v["gross_margin"] == pytest.approx(0.6)
    assert v["operating_margin"] == pytest.approx(0.3)
    assert v["ebitda_margin"] == pytest.approx(0.35)
    assert v["net_margin"] == pytest.approx(0.2)
    assert v["sales_to_capital"] == pytest.approx(100 / 60)  # invested capital = 50 + 30 - 20
    assert v["net_capex_to_sales"] == pytest.approx(0.03)
    assert v["effective_tax_rate"] == pytest.approx(0.25)
    assert v["roc"] == pytest.approx(30 * 0.75 / 60)
    assert v["revenue_cagr_5y"] == pytest.approx((95 / 50) ** 0.2 - 1)
    assert v["de_ratio"] == pytest.approx(0.1)
    assert v["unlevered_beta"] == pytest.approx(1.2 / (1 + 0.75 * 0.1))
    assert v["debt_weight"] == pytest.approx(40 / 440)
    assert v["expected_revenue_growth_5y"] is None  # industry only, until 9d
    assert "Rev FY 2026-06-30" in m.formulas["revenue_cagr_5y"]


def test_company_metrics_blank_rather_than_mislead():
    v = di.company_metrics(_fundamentals(book_equity=-80 * B, income_tax=-3 * B, gross_profit=None)).values
    assert v["sales_to_capital"] is None and v["roc"] is None  # invested capital not positive
    assert v["effective_tax_rate"] is None  # a tax benefit isn't a rate
    assert v["gross_margin"] is None
    assert v["beta"] is None and v["cost_of_capital"] is None  # no WACC given


# ---------------------------------------------------------------------------
# Bottom-up beta in build_wacc, and the comparison
# ---------------------------------------------------------------------------

def test_build_wacc_bottom_up_industry_beta(fake_inputs):
    fake_inputs(industry="Semiconductor")
    w = valuation.build_wacc("fake", beta_choice="industry")
    ub = di.snapshot_table().value("Semiconductor", "unlevered_beta_cash")
    de = (85 * B + 15 * B) / (900 * B)  # MV of debt incl. finance leases + operating leases, over market cap
    assert w.debt_to_equity == pytest.approx(de)
    assert w.beta == pytest.approx(ub * (1 + 0.75 * de))
    assert w.beta_choice == "industry" and "bottom-up" in w.beta_source
    table = w.beta_comparison()
    row = table[table["Beta"].str.startswith("Industry bottom-up")]
    assert len(row) == 1 and bool(row["Used"].iloc[0])


def test_industry_beta_is_shown_even_when_not_used(fake_inputs):
    fake_inputs(industry="Semiconductor")
    w = valuation.build_wacc("fake")  # Finviz fallback (no regression in tests)
    assert w.beta_choice == "finviz"
    assert w.industry == "Semiconductor" and w.industry_beta is not None
    assert w.beta_comparison()["Beta"].str.startswith("Industry").sum() == 1


def test_industry_choice_without_an_industry_falls_back_with_a_note(fake_inputs):
    fake_inputs(industry=None)
    w = valuation.build_wacc("fake", beta_choice="industry")
    assert w.beta_choice == "finviz" and w.industry is None  # adjusted -> no regression in tests -> Finviz
    assert any("No Damodaran industry" in n for n in w.notes)


def test_user_picked_industry_wins(fake_inputs):
    fake_inputs(industry="Semiconductor")
    w = valuation.build_wacc("fake", industry="Beverage (Soft)")
    assert w.industry == "Beverage (Soft)" and w.industry_source == "your choice"


@pytest.fixture
def comparison(fake_inputs, monkeypatch):
    fake_inputs(debt=_consistent_debt("A"), industry="Semiconductor")
    monkeypatch.setattr(di, "company_fundamentals", lambda t, ebit=None: _fundamentals())
    w = valuation.build_wacc("fake", beta_choice="industry")
    return w, di.build_industry_comparison("fake", industry=w.industry, wacc=w, table=di.snapshot_table())


def test_build_industry_comparison(comparison):
    w, comp = comparison
    frame = comp.frame()
    assert list(frame.columns) == ["Metric", "Company", "Industry", "Total market", "Format", "Company figure"]
    gm = frame[frame.Metric == "Gross margin"].iloc[0]
    assert gm.Company == pytest.approx(0.6)
    assert gm.Industry == di.snapshot_table().value("Semiconductor", "gross_margin")
    assert comp.bottom_up_beta == pytest.approx(w.industry_beta)
    assert frame[frame.Metric == "Cost of capital"].iloc[0].Company == pytest.approx(w.wacc)


def test_build_industry_comparison_needs_an_industry(monkeypatch):
    monkeypatch.setattr(di, "industry_for_ticker", lambda t: None)
    with pytest.raises(di.IndustryDataError, match="pick an industry"):
        di.build_industry_comparison("ZZZZ", table=di.snapshot_table())
    with pytest.raises(di.IndustryDataError, match="Unknown industry"):
        di.build_industry_comparison("ZZZZ", industry="Basket Weaving", table=di.snapshot_table())


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------

def test_workbook_industry_sheet_and_bottom_up_beta_formula(comparison):
    w, comp = comparison
    wb = openpyxl.load_workbook(io.BytesIO(excel_export.build_valuation_workbook(w, comp)))
    assert "Industry" in wb.sheetnames
    assert _named(wb, "Beta").value == "=Industry_unlevered_beta*(1+(1-Tax)*(MV_debt+Lease_PV)/E)"
    assert _named(wb, "Co_Revenue").value == pytest.approx(100_000)
    assert _named(wb, "Co_Eff_tax").value == "=Co_Tax/Co_Pretax"
    assert _named(wb, "Co_DE").value == "=(MV_debt+Lease_PV)/E"
    # without a comparison, no Industry sheet
    wb2 = openpyxl.load_workbook(io.BytesIO(excel_export.build_valuation_workbook(w)))
    assert "Industry" not in wb2.sheetnames


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
def test_industry_sheet_recalculates_to_the_apps_numbers(comparison, tmp_path):
    w, comp = comparison
    src = tmp_path / "in" / "v.xlsx"
    src.parent.mkdir()
    src.write_bytes(excel_export.build_valuation_workbook(w, comp))
    subprocess.run(["soffice", "--headless", "--convert-to", "xlsx", "--outdir", str(tmp_path), str(src)],
                   check=True, capture_output=True, timeout=180)
    wb = openpyxl.load_workbook(tmp_path / "v.xlsx", data_only=True)
    assert _named(wb, "Beta").value == pytest.approx(w.beta, rel=1e-9)
    assert _named(wb, "WACC").value == pytest.approx(w.wacc, rel=1e-9)
    ws = wb["Industry"]
    by_label = {ws.cell(row=r, column=1).value: ws.cell(row=r, column=2).value for r in range(1, ws.max_row + 1)}
    for col in di.COLUMNS:
        expected = comp.company.values.get(col.key)
        if expected is not None:
            assert by_label[col.label] == pytest.approx(expected, rel=1e-9), col.label


# ---------------------------------------------------------------------------
# The Valuation tab (Streamlit AppTest)
# ---------------------------------------------------------------------------

APP_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")


def _run_valuation(beta_label=None, industry=None):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(APP_PATH).run()
    at.text_input(key="val_ticker").set_value("FAKE").run()
    if beta_label:
        at.radio(key="val_beta_choice").set_value(beta_label).run()
    if industry:
        at.selectbox(key="val_industry").set_value(industry).run()
    [b for b in at.button if b.label == "Run Valuation"][0].click().run()
    assert not at.exception, at.exception
    return at


def test_tab_shows_industry_comparison_and_bottom_up_beta(fake_inputs, monkeypatch):
    fake_inputs(industry="Semiconductor")
    monkeypatch.setattr(di, "company_fundamentals", lambda t, ebit=None: _fundamentals())
    at = _run_valuation(beta_label="Industry bottom-up")
    assert any("Industry comparison" in m.value for m in at.markdown)
    assert any("Semiconductor" in c.value and "Damodaran's company list" in c.value for c in at.caption)
    labels = [d.label for d in at.get("download_button")]
    assert "Export industry comparison to CSV" in labels and "Export to Excel (live formulas)" in labels
    beta_table = [df.value for df in at.dataframe if "Beta" in df.value.columns][0]
    used = beta_table[beta_table["Used"] == "✓"]["Beta"].tolist()
    assert used == ["Industry bottom-up (Semiconductor)"]


def test_tab_asks_for_an_industry_when_the_ticker_isnt_listed(fake_inputs):
    fake_inputs(industry=None)
    at = _run_valuation()
    assert any("pick an industry" in i.value for i in at.info)


def test_tab_uses_the_industry_picked(fake_inputs, monkeypatch):
    fake_inputs(industry=None)
    monkeypatch.setattr(di, "company_fundamentals", lambda t, ebit=None: _fundamentals())
    at = _run_valuation(industry="Beverage (Soft)")
    assert any("Beverage (Soft)" in c.value and "your choice" in c.value for c in at.caption)


# ---------------------------------------------------------------------------
# v1.22 tag fix found along the way: capex under PaymentsToAcquireProductiveAssets
# ---------------------------------------------------------------------------

def test_capex_falls_back_to_productive_assets_tag(monkeypatch):
    import sec_edgar

    def dur(val):
        return {"start": "2026-07-01", "end": "2026-09-30", "val": val, "form": "10-Q", "filed": "2026-10-30",
                "accn": "x", "fy": 2026, "fp": "Q3"}

    facts = {"entityName": "Fake", "facts": {"us-gaap": {
        "PaymentsToAcquireProductiveAssets": {"units": {"USD": [dur(3_000 * M)]}},
        "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": [dur(10_000 * M)]}},
    }}}
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: facts)
    df = sec_edgar.build_statement("0000000000", "Cash Flow Statement", n_periods=1)
    assert df.loc["Capital expenditures", "2026-09-30"] == 3_000 * M
    assert df.loc["Free cash flow", "2026-09-30"] == 7_000 * M  # was blank for NVDA and T
