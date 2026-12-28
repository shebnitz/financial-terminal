"""
Tier 6d (v1.19): offline tests for Cost of Equity, WACC and the Valuation
tab -- Damodaran's implied ERP and country risk table (parsing, snapshot
fallback), relative country premiums, the CAPM and WACC formulas,
build_wacc() end to end, and the tab itself via Streamlit's AppTest.
No network: Finviz, SEC, FRED and Damodaran are all faked.

Run with:  python -m pytest tests/test_wacc.py -v
"""

import os
import sys

import pandas as pd
import pytest
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import damodaran_snapshot  # noqa: E402
import fred_data  # noqa: E402
import sec_edgar  # noqa: E402
import valuation  # noqa: E402

B = 1_000_000_000
APP_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CACHE_DIR", str(tmp_path))


def _no_network(monkeypatch):
    def boom(*a, **k):
        raise requests.exceptions.ConnectionError("offline")

    monkeypatch.setattr(valuation.requests, "get", boom)


# ---------------------------------------------------------------------------
# Implied ERP
# ---------------------------------------------------------------------------

HOME_SNIPPET = (
    "<p>Equity Risk Premiums (Data, Updates and Papers)</p><p><b>Implied ERP on January 1, 2027 = "
    "4.33 %</b> (Trailing 12 month, with adjusted payout); 3.97% (Trailing 12 month cash yield) "
    "(with the US treasury rate of 4.88% used as the riskfree rate in US dollars; increase each of the "
    "premiums by the default spread (0.22%)for the US ...)</p>"
)


def test_parse_erp_reads_headline_treasury_and_us_spread():
    erp = valuation.parse_damodaran_erp(HOME_SNIPPET)
    assert erp == valuation.ErpEstimate("January 1, 2027", 0.0433, 0.0488, 0.0022, "live")


def test_parse_erp_rejects_a_page_without_it():
    with pytest.raises(valuation.ValuationError):
        valuation.parse_damodaran_erp("<html>Home</html>")


def test_erp_falls_back_to_snapshot_offline(monkeypatch):
    _no_network(monkeypatch)
    erp = valuation.get_damodaran_erp()
    assert erp.source == "snapshot" and erp.erp == damodaran_snapshot.ERP == 0.0462


# ---------------------------------------------------------------------------
# Country risk table
# ---------------------------------------------------------------------------

def _country_page(as_of="July 1, 2026"):
    rows = "".join(
        f"<tr><td>{name}</td><td>{r}</td><td>{ds * 100:.2f}%</td><td>{crp * 100:.2f}%</td>"
        f"<td>{erp * 100:.2f}%</td><td>{tax * 100:.2f}%</td><td>NA</td><td>NA</td></tr>"
        for name, (r, ds, crp, erp, tax) in damodaran_snapshot.COUNTRY_RISK.items()
    )
    header = "<tr><td>Country</td><td>Moody's rating</td><td>Adj. Default Spread</td></tr>"
    return f"<html><p>Last updated: {as_of}</p><table>{header}{rows}</table></html>"


def test_parse_country_table_round_trips_the_snapshot():
    table = valuation.parse_country_risk(_country_page())
    assert table.source == "live" and table.as_of == "July 1, 2026"
    assert table.countries == valuation.SNAPSHOT_COUNTRIES.countries
    us = table.countries["United States"]
    assert (us.rating, us.default_spread, us.country_risk_premium, us.tax_rate) == ("Aa1", 0.0023, 0.0023, 0.25)


def test_parse_country_table_rejects_a_changed_layout():
    with pytest.raises(valuation.ValuationError):
        valuation.parse_country_risk("<table><tr><td>United States</td></tr></table>")


def test_country_table_falls_back_to_snapshot_offline(monkeypatch):
    _no_network(monkeypatch)
    assert valuation.get_country_risk_table().source == "snapshot"


def test_country_names_never_touch_the_network(monkeypatch):
    _no_network(monkeypatch)  # would raise if called... but get() is never reached
    names = valuation.country_names()
    assert names[0] == "United States"
    assert len(names) == len(damodaran_snapshot.COUNTRY_RISK)
    assert names[1:] == sorted(names[1:])


def test_relative_country_premiums():
    t = valuation.SNAPSHOT_COUNTRIES
    assert valuation.relative_country_premiums(t, "United States") == (0.0, 0.0)
    ds, crp = valuation.relative_country_premiums(t, "India")  # Baa3: 1.87% / 2.85%
    assert ds == pytest.approx(0.0187 - 0.0023) and crp == pytest.approx(0.0285 - 0.0023)
    ds, crp = valuation.relative_country_premiums(t, "Germany")  # Aaa: safer than the Aa1 US
    assert ds == pytest.approx(-0.0023) and crp == pytest.approx(-0.0023)
    with pytest.raises(valuation.ValuationError):
        valuation.relative_country_premiums(t, "Atlantis")


# ---------------------------------------------------------------------------
# Formulas
# ---------------------------------------------------------------------------

def test_cost_of_equity_capm_with_beta_scaled_crp():
    assert valuation.cost_of_equity(0.0502, 1.07, 0.0462) == pytest.approx(0.0502 + 1.07 * 0.0462)  # MSFT
    assert valuation.cost_of_equity(0.05, 1.2, 0.045, 0.02) == pytest.approx(0.05 + 1.2 * 0.065)


def test_wacc_formula():
    # ORCL-like: 68.9% equity at 13.52%, 31.1% debt at 5.82% pre-tax, 25% tax
    w = valuation.weighted_average_cost_of_capital(376.9, 170.5, 0.1352, 0.0582, 0.25)
    assert w == pytest.approx(376.9 / 547.4 * 0.1352 + 170.5 / 547.4 * 0.0582 * 0.75)
    assert valuation.weighted_average_cost_of_capital(100, 0, 0.09, 0.05, 0.25) == pytest.approx(0.09)
    with pytest.raises(valuation.ValuationError):
        valuation.weighted_average_cost_of_capital(0, 0, 0.09, 0.05, 0.25)


# ---------------------------------------------------------------------------
# build_wacc end to end
# ---------------------------------------------------------------------------

def _fake_debt(**over):
    base = dict(
        ticker="FAKE", ebit_ttm=4.6 * B, interest_expense_ttm=1.0 * B, interest_coverage=4.6,
        rating="A2/A", oas_bucket="A", ratings_as_of="January 2026", ratings_source="snapshot",
        risk_free=0.05, risk_free_as_of="2026-12-22", country_risk_premium=0.0, oas_spread=0.008,
        oas_as_of="2026-12-23", damodaran_spread=0.0078, spread_source="oas", pre_tax_cost_of_debt=0.058,
        balance_sheet_date="2026-09-30", book_total_debt=105 * B, book_debt_ex_leases=100 * B,
        finance_leases=5 * B, effective_coupon=0.0095, market_value_method="maturity schedule",
        weighted_average_maturity=8.0, market_value_debt_ex_leases=80 * B, market_value_of_debt=85 * B,
        debt_schedule=None, reported_fair_value_of_debt=None, operating_lease_liability_reported=12 * B,
        operating_lease_pv=15 * B, operating_lease_schedule=None, notes=[],
    )
    base.update(over)
    return valuation.CostOfDebt(**base)


@pytest.fixture
def fake_inputs(monkeypatch):
    calls = {}

    def install(market=None, debt=None, beta_estimate=None, industry=None):
        market = market or {"Price": 100.0, "Market Cap": 900 * B, "Beta": 1.2}
        monkeypatch.setattr(sec_edgar, "get_market_data", lambda t: market)

        # Never touch Yahoo in tests. With no estimate given, the regression
        # "fails" and build_wacc falls back to Finviz's beta.
        def fake_estimate(ticker, years, frequency):
            calls["beta_args"] = (ticker, years, frequency)
            if beta_estimate is None:
                raise valuation.beta_mod.BetaError("no prices in tests")
            return beta_estimate

        monkeypatch.setattr(valuation.beta_mod, "estimate_beta", fake_estimate)

        def fake_cod(ticker, **kw):
            calls["cod_kwargs"] = kw
            return debt or _fake_debt()

        monkeypatch.setattr(valuation, "build_cost_of_debt", fake_cod)
        # Damodaran industry data: the built-in snapshot, and no ticker mapping
        # unless a test names an industry.
        monkeypatch.setattr(valuation.damodaran_industry, "industry_for_ticker", lambda t: industry)
        monkeypatch.setattr(valuation.damodaran_industry, "get_industry_table",
                            valuation.damodaran_industry.snapshot_table)
        monkeypatch.setattr(valuation, "get_damodaran_erp", lambda: valuation.SNAPSHOT_ERP)
        monkeypatch.setattr(valuation, "get_country_risk_table", lambda: valuation.SNAPSHOT_COUNTRIES)
        monkeypatch.setattr(valuation, "get_damodaran_ratings", lambda: valuation.SNAPSHOT_RATINGS)
        monkeypatch.setattr(
            fred_data, "credit_spreads",
            lambda: pd.DataFrame({"OAS": [0.0047, 0.0068, 0.008, 0.0121, 0.0208, 0.0396, 0.1332]},
                                 index=["AAA", "AA", "A", "BBB", "BB", "B", "CCC & lower"]),
        )
        return calls

    return install


def test_build_wacc_us_company(fake_inputs):
    calls = fake_inputs()
    w = valuation.build_wacc("fake")
    assert w.cost_of_equity == pytest.approx(0.05 + 1.2 * 0.0462)
    assert w.beta_source.startswith("Finviz")
    assert w.tax_rate == 0.25 and "Damodaran" in w.tax_rate_source
    assert w.after_tax_cost_of_debt == pytest.approx(0.058 * 0.75)
    # Debt = MV of debt 85B + capitalized operating leases 15B
    assert w.market_value_of_debt == pytest.approx(100 * B)
    assert w.equity_weight == pytest.approx(0.9) and w.debt_weight == pytest.approx(0.1)
    assert w.wacc == pytest.approx(0.9 * w.cost_of_equity + 0.1 * 0.058 * 0.75)
    assert calls["cod_kwargs"]["country_risk_premium"] == 0.0
    assert list(w.credit_matrix.index)[0] == "Aaa/AAA"


def test_build_wacc_overrides_and_lease_toggle(fake_inputs):
    fake_inputs()
    w = valuation.build_wacc("fake", beta=0.9, tax_rate=0.21, include_operating_leases=False)
    assert w.beta == 0.9 and w.beta_choice == "override" and w.beta_source == "your override"
    assert w.tax_rate == 0.21 and w.tax_rate_source == "override"
    assert w.market_value_of_debt == pytest.approx(85 * B)
    assert not w.includes_operating_leases


def test_build_wacc_country_risk_flows_to_equity_and_debt(fake_inputs):
    calls = fake_inputs()
    w = valuation.build_wacc("fake", country="India")
    assert w.country_risk_premium == pytest.approx(0.0285 - 0.0023)
    assert w.cost_of_equity == pytest.approx(0.05 + 1.2 * (0.0462 + 0.0285 - 0.0023))
    assert calls["cod_kwargs"]["country_risk_premium"] == pytest.approx(0.0187 - 0.0023)
    assert w.tax_rate == 0.30  # India's marginal rate in his table


def test_low_beta_is_flagged(fake_inputs):
    fake_inputs(market={"Price": 30.0, "Market Cap": 160 * B, "Beta": 0.23})  # T on Finviz
    w = valuation.build_wacc("fake")
    assert any("beta" in n and "too low" in n for n in w.notes)


def test_missing_beta_or_market_cap_is_a_plain_error(fake_inputs):
    fake_inputs(market={"Price": 10.0, "Market Cap": 5 * B, "Beta": None})
    with pytest.raises(valuation.ValuationError, match="beta"):
        valuation.build_wacc("fake")
    assert valuation.build_wacc("fake", beta=1.0).beta == 1.0
    fake_inputs(market={"Price": 10.0, "Market Cap": None, "Beta": 1.0})
    with pytest.raises(valuation.ValuationError, match="market cap"):
        valuation.build_wacc("fake")


def test_finviz_failure_becomes_valuation_error(fake_inputs, monkeypatch):
    fake_inputs()

    def boom(t):
        raise sec_edgar.MarketDataError("Finviz down")

    monkeypatch.setattr(sec_edgar, "get_market_data", boom)
    with pytest.raises(valuation.ValuationError, match="Finviz down"):
        valuation.build_wacc("fake")


def test_no_debt_weights_debt_at_zero(fake_inputs):
    fake_inputs(debt=_fake_debt(market_value_of_debt=None, operating_lease_pv=None))
    w = valuation.build_wacc("fake")
    assert w.debt_weight == 0 and w.wacc == pytest.approx(w.cost_of_equity)
    assert any("No balance-sheet debt" in n for n in w.notes)


def test_build_up_table_lists_every_step(fake_inputs):
    fake_inputs()
    table = valuation.build_wacc("fake").build_up()
    assert list(table.columns) == ["Section", "Item", "Value", "Format", "Source"]
    assert table.iloc[-1]["Item"].startswith("EVA")
    assert "WACC" in set(table["Item"])
    assert set(table["Section"]) == {"Cost of equity", "Cost of debt", "Capital structure", "WACC", "Economic Value Added"}
    assert table.set_index("Item").loc["Synthetic rating", "Value"] == "A2/A"


# ---------------------------------------------------------------------------
# The Valuation tab (Streamlit AppTest)
# ---------------------------------------------------------------------------

def test_valuation_tab_renders_its_controls():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(APP_PATH).run()
    assert not at.exception
    assert any(ti.key == "val_ticker" for ti in at.text_input)
    assert any(sb.key == "val_country" for sb in at.selectbox)
    assert any(b.label == "Run Valuation" for b in at.button)


def test_running_valuation_shows_metrics_table_and_csv(fake_inputs):
    from streamlit.testing.v1 import AppTest

    fake_inputs()
    at = AppTest.from_file(APP_PATH).run()
    at.text_input(key="val_ticker").set_value("FAKE").run()
    [b for b in at.button if b.label == "Run Valuation"][0].click().run()
    assert not at.exception, at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Cost of equity"] == f"{0.05 + 1.2 * 0.0462:.2%}"
    assert metrics["Pre-tax cost of debt"] == "5.80%"
    assert "WACC" in metrics
    assert any(d.label == "Export valuation build-up to CSV" for d in at.get("download_button"))


def test_valuation_error_is_shown_not_raised(monkeypatch):
    from streamlit.testing.v1 import AppTest

    def boom(*a, **k):
        raise valuation.ValuationError("FAKE: Finviz has no market cap")

    monkeypatch.setattr(valuation, "build_wacc", boom)
    at = AppTest.from_file(APP_PATH).run()
    [b for b in at.button if b.label == "Run Valuation"][0].click().run()
    assert not at.exception
    assert any("no market cap" in e.value for e in at.error)
