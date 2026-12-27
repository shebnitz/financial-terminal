"""
Tests for the Tier 5 "Trend" chart on the Single Company tab: the pure
_trend_series() helper in app.py (unit-tested directly, no Streamlit
involved), plus an AppTest-level check that picking a metric actually
renders a chart.

Run with:  python -m pytest tests/test_trend_chart.py -v
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

import app as app_module  # noqa: E402

APP_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")


# ---------------------------------------------------------------------------
# _trend_series() -- a plain function, so these are plain pytest tests,
# no AppTest/Streamlit runtime needed.
# ---------------------------------------------------------------------------

def test_trend_series_reverses_build_statements_newest_first_column_order():
    # build_statement() always returns columns newest-period-first (see
    # its own docstring/sort) -- right for the table, backwards for a
    # left-to-right trend line. _trend_series() must flip that back to
    # chronological before handing it to st.line_chart.
    df = pd.DataFrame(
        {"2026-06-30": [300.0], "2025-06-30": [100.0], "2025-12-31": [200.0]},
        index=["Total revenue"],
    )
    series = app_module._trend_series(df, "Total revenue", is_dollar_amount=False, dollar_divisor=1_000_000)
    assert list(series.index) == ["2025-06-30", "2025-12-31", "2026-06-30"]
    assert list(series.values) == [100.0, 200.0, 300.0]


def test_trend_series_scales_dollar_amounts_but_only_when_told_to():
    df = pd.DataFrame({"2026-06-30": [60_801_000_000.0]}, index=["Total revenue"])

    scaled = app_module._trend_series(df, "Total revenue", is_dollar_amount=True, dollar_divisor=1_000_000)
    assert scaled["2026-06-30"] == 60801.0  # $ millions

    unscaled = app_module._trend_series(df, "Total revenue", is_dollar_amount=False, dollar_divisor=1_000_000)
    assert unscaled["2026-06-30"] == 60_801_000_000.0  # EPS/share-count path -- never divided


def test_trend_series_drops_missing_periods_instead_of_charting_a_gap_at_zero():
    df = pd.DataFrame(
        {"2026-06-30": [100.0], "2026-03-31": [float("nan")]},
        index=["Total revenue"],
    )
    series = app_module._trend_series(df, "Total revenue", is_dollar_amount=False, dollar_divisor=1_000_000)
    assert list(series.index) == ["2026-06-30"]  # the NaN period is gone, not charted as 0


def test_trend_series_all_missing_comes_back_empty():
    df = pd.DataFrame({"2026-06-30": [float("nan")]}, index=["Total revenue"])
    series = app_module._trend_series(df, "Total revenue", is_dollar_amount=True, dollar_divisor=1_000_000)
    assert series.empty


def test_trend_series_excludes_the_ttm_column(monkeypatch):
    # Tier 7's TTM column is a trailing-twelve-months SUMMARY, not a
    # real point in time -- charting it alongside the actual dated
    # periods would draw a misleading extra point that looks like it
    # comes after the most recent quarter.
    df = pd.DataFrame(
        {"TTM": [1000.0], "2026-06-30": [300.0], "2025-06-30": [100.0], "2025-12-31": [200.0]},
        index=["Total revenue"],
    )
    series = app_module._trend_series(df, "Total revenue", is_dollar_amount=False, dollar_divisor=1_000_000)
    assert "TTM" not in series.index
    assert list(series.index) == ["2025-06-30", "2025-12-31", "2026-06-30"]
    assert list(series.values) == [100.0, 200.0, 300.0]


# ---------------------------------------------------------------------------
# The widget itself, via AppTest -- just enough to confirm the chart
# actually renders and reacts to the metric picker, without decoding
# Streamlit's internal Vega-Lite/Arrow chart payload.
# ---------------------------------------------------------------------------

def _install_fakes(monkeypatch, fake_df):
    import sec_edgar

    monkeypatch.setattr(sec_edgar, "build_statement", lambda cik, statement, n_periods=4, period_type="quarterly": fake_df)
    monkeypatch.setattr(sec_edgar, "get_cik_for_ticker", lambda ticker: "0001326801")
    monkeypatch.setattr(sec_edgar, "company_name", lambda cik: "Meta Platforms, Inc.")


FAKE_TREND_DF = pd.DataFrame(
    {"2026-06-30": [60_801_000_000.0], "2026-03-31": [55_000_000_000.0]},
    index=["Total revenue"],
)


def test_metric_picker_lists_every_row_and_a_chart_renders_after_fetch(monkeypatch):
    _install_fakes(monkeypatch, FAKE_TREND_DF)
    at = AppTest.from_file(APP_PATH).run()
    [b for b in at.sidebar.button if b.label == "Fetch data"][0].click().run()
    assert not at.exception, at.exception

    trend_picker = [sb for sb in at.selectbox if sb.label == "Metric to chart"][0]
    assert trend_picker.value == "Total revenue"  # only row in the fake df -- the default
    assert len(at.get("vega_lite_chart")) == 1


def test_an_all_missing_metric_shows_a_caption_not_a_blank_chart(monkeypatch):
    empty_metric_df = pd.DataFrame(
        {"2026-06-30": [100.0, float("nan")]}, index=["Total revenue", "Goodwill"]
    )
    _install_fakes(monkeypatch, empty_metric_df)
    at = AppTest.from_file(APP_PATH).run()
    [b for b in at.sidebar.button if b.label == "Fetch data"][0].click().run()

    trend_picker = [sb for sb in at.selectbox if sb.label == "Metric to chart"][0]
    trend_picker.select("Goodwill").run()
    assert not at.exception, at.exception

    assert len(at.get("vega_lite_chart")) == 0
    assert any("No data to chart for Goodwill" in c.value for c in at.caption)
