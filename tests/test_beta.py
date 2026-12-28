"""
Offline tests for Tier 6e: our own regression beta (beta.py) and how
build_wacc / the Valuation tab use it. No network: Yahoo responses are
hand-built, and price series are synthetic with a known answer.
"""

import json
import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import beta  # noqa: E402
import config  # noqa: E402
import valuation  # noqa: E402
from tests.test_wacc import APP_PATH, fake_inputs  # noqa: E402,F401  (fixture reused)


def _chart(timestamps, closes, adjcloses=None, error=None):
    if error:
        return {"chart": {"result": None, "error": {"code": "Not Found", "description": error}}}
    indicators = {"quote": [{"close": closes}]}
    if adjcloses is not None:
        indicators["adjclose"] = [{"adjclose": adjcloses}]
    return {"chart": {"result": [{"meta": {}, "timestamp": timestamps, "indicators": indicators}], "error": None}}


# 2024-01-02, -03, -04 at 14:30 UTC (the NYSE open), as Yahoo sends them.
TS = [1704205800, 1704292200, 1704378600]


def _estimate(**over):
    base = dict(
        ticker="FAKE", index_symbol="^SP500TR", index_label="S&P 500 Total Return", years=5,
        frequency="monthly", start="2022-01-31", end="2026-12-31", observations=60,
        raw_beta=0.26, adjusted_beta=beta.blume_adjust(0.26), alpha=0.001, r_squared=0.06, std_error=0.13,
    )
    base.update(over)
    return beta.BetaEstimate(**base)


# ---------------------------------------------------------------------------
# Parsing Yahoo's chart JSON
# ---------------------------------------------------------------------------

def test_parse_prefers_adjusted_close_and_indexes_by_date():
    s = beta.parse_chart_json(_chart(TS, [10.0, 11.0, 12.0], [9.0, 10.0, 11.0]), "KO")
    assert list(s) == [9.0, 10.0, 11.0]
    assert [d.strftime("%Y-%m-%d") for d in s.index] == ["2024-01-02", "2024-01-03", "2024-01-04"]


def test_parse_falls_back_to_close_and_drops_gaps():
    s = beta.parse_chart_json(_chart(TS, [100.0, None, 102.0]), "^SP500TR")
    assert list(s) == [100.0, 102.0]


def test_parse_errors_are_plain_english():
    with pytest.raises(beta.BetaError, match="No data found"):
        beta.parse_chart_json(_chart([], [], error="No data found, symbol may be delisted"), "ZZZZ")
    with pytest.raises(beta.BetaError, match="no prices"):
        beta.parse_chart_json({"chart": {"result": [{"timestamp": []}], "error": None}}, "ZZZZ")
    with pytest.raises(beta.BetaError, match="no prices"):
        beta.parse_chart_json(_chart(TS, [None, None, None]), "ZZZZ")


def test_yahoo_symbol_uses_dashes_for_share_classes():
    assert beta.yahoo_symbol(" brk.b ") == "BRK-B"
    assert beta.yahoo_symbol("MSFT") == "MSFT"


# ---------------------------------------------------------------------------
# Fetch + cache
# ---------------------------------------------------------------------------

class _Resp:
    def __init__(self, status, payload=None):
        self.status_code = status
        self.ok = 200 <= status < 300
        self._payload = payload

    def json(self):
        return self._payload


def test_fetch_caches_and_reuses(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CACHE_DIR", str(tmp_path))
    calls = []

    def fake_get(url, params, headers, timeout):
        calls.append((url, params, headers))
        return _Resp(200, _chart(TS, [1.0, 2.0, 3.0]))

    monkeypatch.setattr(beta.requests, "get", fake_get)
    assert list(beta.get_price_history("^GSPC")) == [1.0, 2.0, 3.0]
    assert list(beta.get_price_history("^GSPC")) == [1.0, 2.0, 3.0]
    assert len(calls) == 1  # second call came from the disk cache
    url, params, headers = calls[0]
    assert url.endswith("/%5EGSPC") or url.endswith("/^GSPC")
    assert params["interval"] == "1d" and params["range"] == "10y"
    assert "Mozilla" in headers["User-Agent"]  # Yahoo 429s requests' default agent
    assert os.path.exists(tmp_path / "yahoo__GSPC.json")


def test_fetch_404_and_repeated_429(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(beta.time, "sleep", lambda s: None)
    monkeypatch.setattr(beta.requests, "get", lambda *a, **k: _Resp(404))
    with pytest.raises(beta.BetaError, match="no price history"):
        beta.get_price_history("ZZZZ")
    attempts = []
    monkeypatch.setattr(beta.requests, "get", lambda *a, **k: attempts.append(1) or _Resp(429))
    with pytest.raises(beta.BetaError, match="kept refusing"):
        beta.get_price_history("KO")
    assert len(attempts) == beta._MAX_HTTP_ATTEMPTS


def test_market_history_falls_back_to_price_index(monkeypatch):
    def fake_history(symbol):
        if symbol == "^SP500TR":
            raise beta.BetaError("TR index unavailable")
        return pd.Series([1.0, 2.0])

    monkeypatch.setattr(beta, "get_price_history", fake_history)
    _, symbol, label = beta.get_market_history()
    assert symbol == "^GSPC" and "price" in label


# ---------------------------------------------------------------------------
# The regression
# ---------------------------------------------------------------------------

def test_ols_recovers_an_exact_line():
    x = pd.Series([0.01, -0.02, 0.03, 0.00, -0.01])
    fit = beta.ols_beta(0.001 + 1.5 * x, x)
    assert fit["beta"] == pytest.approx(1.5)
    assert fit["alpha"] == pytest.approx(0.001)
    assert fit["r_squared"] == pytest.approx(1.0)
    assert fit["std_error"] == pytest.approx(0.0, abs=1e-12)


def test_ols_matches_numpy_on_noisy_data():
    rng = np.random.default_rng(7)
    x = rng.normal(0, 0.04, 200)
    y = 0.8 * x + rng.normal(0, 0.05, 200)
    fit = beta.ols_beta(y, x)
    slope, intercept = np.polyfit(x, y, 1)
    assert fit["beta"] == pytest.approx(slope)
    assert fit["alpha"] == pytest.approx(intercept)
    assert fit["r_squared"] == pytest.approx(np.corrcoef(x, y)[0, 1] ** 2)
    # Textbook slope standard error
    resid = y - (intercept + slope * x)
    se = np.sqrt((resid**2).sum() / (len(x) - 2) / ((x - x.mean()) ** 2).sum())
    assert fit["std_error"] == pytest.approx(se)


def test_ols_rejects_degenerate_input():
    with pytest.raises(beta.BetaError):
        beta.ols_beta([0.1, 0.2], [0.1, 0.2])
    with pytest.raises(beta.BetaError, match="don't vary"):
        beta.ols_beta([0.1, 0.2, 0.3], [0.0, 0.0, 0.0])


def test_blume_adjustment():
    assert beta.blume_adjust(1.0) == pytest.approx(1.0)
    assert beta.blume_adjust(0.26) == pytest.approx(0.5042)
    assert beta.blume_adjust(2.32) == pytest.approx(1.8844)


def _synthetic_prices(stock_beta=0.5, years=6, seed=1):
    """Daily business-day prices where the stock's daily return is exactly
    stock_beta x the market's -- so the daily regression beta is known."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(end="2026-12-24", periods=252 * years)
    m_ret = rng.normal(0.0004, 0.01, len(dates))
    market = pd.Series(100 * np.cumprod(1 + m_ret), index=dates)
    stock = pd.Series(50 * np.cumprod(1 + stock_beta * m_ret), index=dates)
    return stock, market


def test_period_returns_counts_by_frequency():
    stock, market = _synthetic_prices()
    assert len(beta.period_returns(stock, market, 5, "monthly")) in (59, 60, 61)
    assert len(beta.period_returns(stock, market, 2, "weekly")) in (103, 104, 105)
    daily = beta.period_returns(stock, market, 1, "daily")
    assert 250 <= len(daily) <= 262
    assert list(daily.columns) == ["stock", "market"]
    with pytest.raises(beta.BetaError, match="Unknown return frequency"):
        beta.period_returns(stock, market, 1, "hourly")


def test_period_returns_uses_only_common_dates():
    stock, market = _synthetic_prices()
    r = beta.period_returns(stock.iloc[::2], market, 1, "daily")  # stock missing every other day
    assert len(r) < 140


def test_estimate_recovers_known_beta_and_reports_stats():
    stock, market = _synthetic_prices(stock_beta=0.5)
    b = beta.estimate_from_prices("FAKE", stock, market, years=2, frequency="daily")
    assert b.raw_beta == pytest.approx(0.5)
    assert b.adjusted_beta == pytest.approx(0.67 * 0.5 + 0.33)
    assert b.r_squared == pytest.approx(1.0)
    assert b.window_label == "2Y daily"
    assert not b.is_weak
    # Monthly compounding bends the line only slightly
    monthly = beta.estimate_from_prices("FAKE", stock, market, years=5, frequency="monthly")
    assert monthly.raw_beta == pytest.approx(0.5, abs=0.02)
    assert monthly.start < monthly.end


def test_estimate_needs_enough_observations():
    stock, market = _synthetic_prices(years=1)
    with pytest.raises(beta.BetaError, match="only .* monthly returns"):
        beta.estimate_from_prices("FAKE", stock, market, years=1, frequency="monthly")


def test_ci95_and_weakness():
    b = _estimate(raw_beta=0.26, std_error=0.13, r_squared=0.06)
    lo, hi = b.ci95
    assert lo == pytest.approx(0.26 - 1.96 * 0.13) and hi == pytest.approx(0.26 + 1.96 * 0.13)
    assert b.is_weak


def test_estimate_beta_wires_fetches_together(monkeypatch):
    stock, market = _synthetic_prices(stock_beta=1.3)
    fetched = []
    monkeypatch.setattr(beta, "get_price_history", lambda s: fetched.append(s) or stock)
    monkeypatch.setattr(beta, "get_market_history", lambda: (market, "^SP500TR", "S&P 500 Total Return"))
    b = beta.estimate_beta("brk.b", 2, "daily")
    assert fetched == ["BRK-B"] and b.ticker == "BRK.B"
    assert b.raw_beta == pytest.approx(1.3)


# ---------------------------------------------------------------------------
# build_wacc's beta choices
# ---------------------------------------------------------------------------

def test_default_uses_blume_adjusted_regression(fake_inputs):
    calls = fake_inputs(beta_estimate=_estimate(raw_beta=1.1, adjusted_beta=beta.blume_adjust(1.1), r_squared=0.4))
    w = valuation.build_wacc("fake")
    assert calls["beta_args"] == ("FAKE", 5, "monthly")
    assert w.beta_choice == "adjusted" and w.beta == pytest.approx(0.67 * 1.1 + 0.33)
    assert "Blume-adjusted" in w.beta_source and "raw 1.10" in w.beta_source
    assert w.cost_of_equity == pytest.approx(0.05 + w.beta * 0.0462)
    assert w.finviz_beta == 1.2  # kept for comparison


def test_raw_and_finviz_choices_and_window(fake_inputs):
    calls = fake_inputs(beta_estimate=_estimate(raw_beta=1.1, r_squared=0.4))
    w = valuation.build_wacc("fake", beta_choice="raw", beta_years=2, beta_frequency="weekly")
    assert calls["beta_args"] == ("FAKE", 2, "weekly")
    assert w.beta == 1.1 and w.beta_source.endswith("(Yahoo Finance prices)")
    w = valuation.build_wacc("fake", beta_choice="finviz")
    assert w.beta == 1.2 and w.beta_choice == "finviz" and w.beta_estimate is not None


def test_override_wins_over_every_choice(fake_inputs):
    fake_inputs(beta_estimate=_estimate())
    w = valuation.build_wacc("fake", beta=0.8, beta_choice="raw")
    assert w.beta == 0.8 and w.beta_choice == "override"


def test_regression_failure_falls_back_to_finviz_with_note(fake_inputs):
    fake_inputs()  # no estimate -> the regression "fails"
    w = valuation.build_wacc("fake")
    assert w.beta == 1.2 and w.beta_choice == "finviz" and w.beta_estimate is None
    assert any("Couldn't estimate a regression beta" in n for n in w.notes)
    fake_inputs(market={"Price": 10.0, "Market Cap": 5e9, "Beta": None})
    with pytest.raises(valuation.ValuationError, match="no beta available"):
        valuation.build_wacc("fake")


def test_weak_regression_is_flagged(fake_inputs):
    fake_inputs(beta_estimate=_estimate(r_squared=0.06))
    w = valuation.build_wacc("fake")
    assert any("R² 0.06" in n and "judgement call" in n for n in w.notes)
    fake_inputs(beta_estimate=_estimate(r_squared=0.5))
    assert not any("judgement call" in n for n in valuation.build_wacc("fake").notes)


def test_unknown_beta_choice_is_rejected(fake_inputs):
    fake_inputs()
    with pytest.raises(valuation.ValuationError, match="Unknown beta choice"):
        valuation.build_wacc("fake", beta_choice="industry")


def test_beta_comparison_marks_the_beta_used(fake_inputs):
    fake_inputs(beta_estimate=_estimate())
    table = valuation.build_wacc("fake").beta_comparison()
    assert list(table.columns) == ["Beta", "Value", "Detail", "Used"]
    assert table["Used"].tolist() == [True, False, False]
    assert table["Beta"].tolist()[2] == "Finviz"
    assert "R² 0.06" in table["Detail"].iloc[0]
    over = valuation.build_wacc("fake", beta=0.9).beta_comparison()
    assert over["Used"].tolist() == [False, False, False, True]


# ---------------------------------------------------------------------------
# The Valuation tab
# ---------------------------------------------------------------------------

def test_tab_offers_beta_controls():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(APP_PATH).run()
    assert not at.exception
    assert at.radio(key="val_beta_choice").value == "Regression, Blume-adjusted"
    assert at.selectbox(key="val_beta_years").value == 5
    assert at.selectbox(key="val_beta_freq").value == "monthly"
    assert at.number_input(key="val_beta").disabled


def test_tab_passes_beta_choice_and_shows_comparison(fake_inputs):
    from streamlit.testing.v1 import AppTest

    calls = fake_inputs(beta_estimate=_estimate(raw_beta=1.1, adjusted_beta=beta.blume_adjust(1.1), r_squared=0.4))
    at = AppTest.from_file(APP_PATH).run()
    at.radio(key="val_beta_choice").set_value("Regression, raw").run()
    at.selectbox(key="val_beta_freq").set_value("weekly").run()
    at.selectbox(key="val_beta_years").set_value(2).run()
    [b for b in at.button if b.label == "Run Valuation"][0].click().run()
    assert not at.exception, at.exception
    assert calls["beta_args"][1:] == (2, "weekly")
    assert {m.label: m.value for m in at.metric}["Cost of equity"] == f"{0.05 + 1.1 * 0.0462:.2%}"
    beta_table = at.dataframe[0].value
    assert beta_table["Used"].tolist() == ["", "✓", ""]


def test_tab_your_own_beta(fake_inputs):
    from streamlit.testing.v1 import AppTest

    fake_inputs(beta_estimate=_estimate())
    at = AppTest.from_file(APP_PATH).run()
    at.radio(key="val_beta_choice").set_value("Your own").run()
    assert not at.number_input(key="val_beta").disabled
    at.number_input(key="val_beta").set_value(0.75).run()
    [b for b in at.button if b.label == "Run Valuation"][0].click().run()
    assert {m.label: m.value for m in at.metric}["Cost of equity"] == f"{0.05 + 0.75 * 0.0462:.2%}"
