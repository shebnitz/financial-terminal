"""
Tests for Tier 8's "Growth %" chart view: a toggle on the Trend chart
(Tier 5) that switches between the plain dollar/value line and a QoQ or
YoY percent-change line, per the owner's own Bloomberg-style chart example.

Same split as test_trend_chart.py: plain pytest tests for the pure
_growth_series() helper, plus a few AppTest-level checks that the new
"Chart view"/"Growth basis" widgets actually show up and react right.

Run with:  python -m pytest tests/test_growth_chart.py -v
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

import app as app_module  # noqa: E402

APP_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")


# ---------------------------------------------------------------------------
# _growth_series() -- a plain function, no Streamlit involved.
# ---------------------------------------------------------------------------

def test_growth_series_qoq_is_simple_period_over_period_percent_change():
    df = pd.DataFrame(
        {"2026-06-30": [110.0], "2026-03-31": [100.0]},
        index=["Total revenue"],
    )
    series = app_module._growth_series(df, "Total revenue", periods_back=1)
    assert list(series.index) == ["2026-06-30"]
    assert round(series["2026-06-30"], 4) == 0.10  # (110-100)/100 = +10%


def test_growth_series_yoy_compares_four_quarters_back():
    # Oldest to newest: 100, 120, 130, 140, 150 -- YoY (periods_back=4)
    # for the newest point compares 150 against the oldest, 100.
    df = pd.DataFrame(
        {
            "2026-06-30": [150.0],
            "2026-03-31": [140.0],
            "2025-12-31": [130.0],
            "2025-09-30": [120.0],
            "2025-06-30": [100.0],
        },
        index=["Total revenue"],
    )
    series = app_module._growth_series(df, "Total revenue", periods_back=4)
    assert list(series.index) == ["2026-06-30"]  # only one point has a 4-back comparison available
    assert round(series["2026-06-30"], 4) == 0.50  # (150-100)/100 = +50%


def test_growth_series_excludes_the_ttm_column():
    df = pd.DataFrame(
        {"TTM": [9999.0], "2026-06-30": [110.0], "2026-03-31": [100.0]},
        index=["Total revenue"],
    )
    series = app_module._growth_series(df, "Total revenue", periods_back=1)
    assert "TTM" not in series.index
    assert round(series["2026-06-30"], 4) == 0.10


def test_growth_series_drops_a_comparison_against_a_missing_prior_period():
    df = pd.DataFrame(
        {"2026-06-30": [110.0], "2026-03-31": [float("nan")]},
        index=["Total revenue"],
    )
    series = app_module._growth_series(df, "Total revenue", periods_back=1)
    assert series.empty  # no prior value to compare against -- not a fake 0% or inf


def test_growth_series_not_enough_periods_comes_back_empty():
    df = pd.DataFrame({"2026-06-30": [100.0]}, index=["Total revenue"])
    series = app_module._growth_series(df, "Total revenue", periods_back=4)
    assert series.empty


def test_growth_series_on_a_percent_row_is_percent_change_of_the_value_not_percentage_points():
    # A margin going from 20% to 25% is a +25% GROWTH in the margin's
    # own value (0.25 / 0.20 - 1), not a +5 percentage-point move --
    # this pins down which one _growth_series() computes.
    df = pd.DataFrame(
        {"2026-06-30": [0.25], "2026-03-31": [0.20]},
        index=["Operating margin %"],
    )
    series = app_module._growth_series(df, "Operating margin %", periods_back=1)
    assert round(series["2026-06-30"], 4) == 0.25


# ---------------------------------------------------------------------------
# The widgets themselves, via AppTest.
# ---------------------------------------------------------------------------

def _install_fakes(monkeypatch, fake_df):
    import sec_edgar

    monkeypatch.setattr(sec_edgar, "build_statement", lambda cik, statement, n_periods=4, period_type="quarterly": fake_df)
    monkeypatch.setattr(sec_edgar, "get_cik_for_ticker", lambda ticker: "0001326801")
    monkeypatch.setattr(sec_edgar, "company_name", lambda cik: "Meta Platforms, Inc.")


FIVE_QUARTER_DF = pd.DataFrame(
    {
        "2026-06-30": [150.0],
        "2026-03-31": [140.0],
        "2025-12-31": [130.0],
        "2025-09-30": [120.0],
        "2025-06-30": [100.0],
    },
    index=["Total revenue"],
)


def test_default_chart_view_is_value_not_growth(monkeypatch):
    # The owner asked for growth as a toggle-able EXTRA, not the default --
    # "not standard in every chart".
    _install_fakes(monkeypatch, FIVE_QUARTER_DF)
    at = AppTest.from_file(APP_PATH).run()
    [b for b in at.sidebar.button if b.label == "Fetch data"][0].click().run()
    assert not at.exception, at.exception

    chart_view = [r for r in at.radio if r.label == "Chart view"][0]
    assert chart_view.value == "Value"
    assert len(at.get("vega_lite_chart")) == 1  # a chart renders by default, same as before Tier 8


def test_growth_basis_picker_appears_in_quarterly_mode_and_defaults_to_qoq(monkeypatch):
    _install_fakes(monkeypatch, FIVE_QUARTER_DF)
    at = AppTest.from_file(APP_PATH).run()
    [b for b in at.sidebar.button if b.label == "Fetch data"][0].click().run()
    [r for r in at.radio if r.label == "Chart view"][0].set_value("Growth %").run()
    assert not at.exception, at.exception

    basis_radios = [r for r in at.radio if r.label == "Growth basis"]
    assert len(basis_radios) == 1
    assert basis_radios[0].value == "QoQ"  # first option, Streamlit's default
    assert len(at.get("vega_lite_chart")) == 1


def test_growth_basis_picker_is_hidden_in_annual_mode(monkeypatch):
    # Annual mode has no QoQ/YoY distinction to offer -- every column
    # is already a full fiscal year.
    _install_fakes(monkeypatch, FIVE_QUARTER_DF)
    at = AppTest.from_file(APP_PATH).run()
    [r for r in at.sidebar.radio if r.label == "Period type"][0].set_value("Annual (10-K)").run()
    [b for b in at.sidebar.button if b.label == "Fetch data"][0].click().run()
    [r for r in at.radio if r.label == "Chart view"][0].set_value("Growth %").run()
    assert not at.exception, at.exception

    assert len([r for r in at.radio if r.label == "Growth basis"]) == 0
    assert len(at.get("vega_lite_chart")) == 1  # still charts (implicitly YoY/period-over-period)


def test_switching_to_yoy_with_too_few_periods_shows_a_helpful_caption(monkeypatch):
    # Only 2 quarters fetched -- YoY (4 periods back) can't find even
    # one comparison point. The caption should say so and point at the
    # fix, not just say "no data" the way a genuinely-empty row would.
    two_quarter_df = pd.DataFrame(
        {"2026-06-30": [150.0], "2026-03-31": [140.0]}, index=["Total revenue"]
    )
    _install_fakes(monkeypatch, two_quarter_df)
    at = AppTest.from_file(APP_PATH).run()
    [b for b in at.sidebar.button if b.label == "Fetch data"][0].click().run()
    [r for r in at.radio if r.label == "Chart view"][0].set_value("Growth %").run()
    [r for r in at.radio if r.label == "Growth basis"][0].set_value("YoY").run()
    assert not at.exception, at.exception

    assert len(at.get("vega_lite_chart")) == 0
    assert any("How many recent quarters" in c.value for c in at.caption)


if __name__ == "__main__":
    print("Running test_growth_chart.py manually (prefer `pytest tests/` normally)...")
    test_growth_series_qoq_is_simple_period_over_period_percent_change()
    test_growth_series_yoy_compares_four_quarters_back()
    test_growth_series_excludes_the_ttm_column()
    test_growth_series_drops_a_comparison_against_a_missing_prior_period()
    test_growth_series_not_enough_periods_comes_back_empty()
    test_growth_series_on_a_percent_row_is_percent_change_of_the_value_not_percentage_points()
    print("Manual (non-AppTest) checks passed -- run pytest for the full suite.")
