"""
Tests for the Tier 5 "$ millions / $ billions" dollar-unit toggle on the
Single Company tab: the new "Dollar units" radio in the sidebar, and
format_value()'s scaling logic inside app.py.

Like test_app.py, these use Streamlit's AppTest harness to run the real
app.py headlessly -- no browser, no real SEC network access.

Run with:  python -m pytest tests/test_dollar_units.py -v
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

APP_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")

# A small fake Income Statement with one of each kind of row this
# toggle has to treat differently: a plain USD amount (Total revenue),
# a derived USD amount (nothing extra needed here, Total revenue alone
# covers "should scale"), EPS (USD/shares -- must NOT scale), and a
# share count (shares -- must NOT scale). Values are realistic raw USD,
# the same magnitude build_statement() actually returns.
FAKE_INCOME_STATEMENT_DF = pd.DataFrame(
    {"2026-06-30": [60_801_000_000.0, 0.62, 2_614_000_000.0]},
    index=["Total revenue", "EPS, diluted", "Weighted avg. shares, diluted"],
)


def _install_fakes(monkeypatch, fake_df=FAKE_INCOME_STATEMENT_DF):
    import sec_edgar

    monkeypatch.setattr(sec_edgar, "build_statement", lambda cik, statement, n_periods=4, period_type="quarterly": fake_df)
    monkeypatch.setattr(sec_edgar, "get_cik_for_ticker", lambda ticker: "0001326801")
    monkeypatch.setattr(sec_edgar, "company_name", lambda cik: "Meta Platforms, Inc.")


def _fetch(at):
    _statement = [sb for sb in at.sidebar.selectbox if sb.label == "Statement"][0]
    _statement.select("Income Statement").run()
    [b for b in at.sidebar.button if b.label == "Fetch data"][0].click().run()
    return at


def test_dollar_units_defaults_to_millions_and_scales_total_revenue(monkeypatch):
    _install_fakes(monkeypatch)
    at = AppTest.from_file(APP_PATH).run()
    assert [r for r in at.sidebar.radio if r.label == "Dollar units"][0].value == "$ millions"

    _fetch(at)
    assert not at.exception, at.exception
    table_text = str(at.dataframe[0].value)
    assert "60,801" in table_text  # $60,801,000,000 / 1e6 = $60,801 million


def test_switching_to_billions_rescales_without_a_refetch(monkeypatch):
    _install_fakes(monkeypatch)
    at = AppTest.from_file(APP_PATH).run()
    _fetch(at)
    [r for r in at.sidebar.radio if r.label == "Dollar units"][0].set_value("$ billions").run()
    assert not at.exception, at.exception

    # No second "Fetch data" click -- toggling the scale is a pure
    # display change on data already fetched, same spirit as switching
    # which field checkboxes are on.
    table_text = str(at.dataframe[0].value)
    assert "60.8" in table_text  # $60,801,000,000 / 1e9 = $60.8 billion (1 decimal)
    assert "60,801" not in table_text


def test_eps_and_share_counts_are_never_scaled(monkeypatch):
    _install_fakes(monkeypatch)
    at = AppTest.from_file(APP_PATH).run()
    _fetch(at)
    assert not at.exception, at.exception

    table_text = str(at.dataframe[0].value)
    assert "0.62" in table_text  # EPS, diluted -- unchanged by $ millions scaling
    assert "2,614,000,000" in table_text  # share count -- also unchanged

    [r for r in at.sidebar.radio if r.label == "Dollar units"][0].set_value("$ billions").run()
    table_text = str(at.dataframe[0].value)
    assert "0.62" in table_text  # still unchanged after switching to $ billions too
    assert "2,614,000,000" in table_text


def test_caption_names_the_active_scale_and_its_exceptions(monkeypatch):
    _install_fakes(monkeypatch)
    at = AppTest.from_file(APP_PATH).run()
    _fetch(at)
    assert any("$ in millions" in c.value for c in at.caption)

    [r for r in at.sidebar.radio if r.label == "Dollar units"][0].set_value("$ billions").run()
    assert any("$ in billions" in c.value for c in at.caption)
