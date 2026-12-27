"""
Tier 6b: offline tests for fred_data.py -- no network. FRED's CSV download
is faked with hand-built text in exactly the shape FRED serves (verified
live 2026-12-27: header "observation_date,<ID>", blank value on market
holidays), and requests.get / time.sleep are swapped out so the retry
logic runs instantly.

Run with:  python -m pytest tests/test_fred_data.py -v
"""

import os
import sys

import pandas as pd
import pytest
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import fred_data  # noqa: E402

DGS10_CSV = """observation_date,DGS10
2026-12-18,4.98
2026-12-21,5.01
2026-12-22,5.02
2026-12-25,
"""


class _FakeResponse:
    def __init__(self, status_code=200, text=""):
        self.status_code = status_code
        self.text = text


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path, monkeypatch):
    # Every test gets its own empty cache folder and never really sleeps.
    monkeypatch.setattr(config, "CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(fred_data.time, "sleep", lambda s: None)


def _serve(monkeypatch, responses):
    """Make requests.get return the given responses in order (or raise an
    exception instance), and record how many calls were made."""
    calls = []
    queue = list(responses)

    def fake_get(url, headers=None, timeout=None):
        calls.append(url)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(fred_data.requests, "get", fake_get)
    return calls


def test_parse_drops_holiday_blanks_and_keeps_percent_units():
    series = fred_data.parse_fred_csv(DGS10_CSV, "DGS10")
    assert list(series.values) == [4.98, 5.01, 5.02]  # 12-25 blank dropped
    assert series.index[-1].strftime("%Y-%m-%d") == "2026-12-22"


def test_latest_value_is_a_decimal_with_its_as_of_date(monkeypatch):
    _serve(monkeypatch, [_FakeResponse(200, DGS10_CSV)])
    as_of, value = fred_data.latest_value("DGS10")
    assert as_of == "2026-12-22"
    assert value == pytest.approx(0.0502)


def test_risk_free_rate_reads_dgs10(monkeypatch):
    calls = _serve(monkeypatch, [_FakeResponse(200, DGS10_CSV)])
    assert fred_data.risk_free_rate() == ("2026-12-22", pytest.approx(0.0502))
    assert calls == ["https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10"]


def test_second_call_is_served_from_the_disk_cache(monkeypatch):
    calls = _serve(monkeypatch, [_FakeResponse(200, DGS10_CSV)])
    fred_data.get_series("DGS10")
    fred_data.get_series("DGS10")
    assert len(calls) == 1


def test_retries_a_server_error_then_succeeds(monkeypatch):
    calls = _serve(monkeypatch, [_FakeResponse(503), _FakeResponse(200, DGS10_CSV)])
    assert fred_data.latest_value("DGS10")[1] == pytest.approx(0.0502)
    assert len(calls) == 2


def test_retries_a_network_error_then_gives_up_plainly(monkeypatch):
    boom = requests.exceptions.ConnectionError("no route")
    calls = _serve(monkeypatch, [boom, boom, boom])
    with pytest.raises(fred_data.FredError, match="Couldn't reach FRED"):
        fred_data.get_series("DGS10")
    assert len(calls) == fred_data._MAX_HTTP_ATTEMPTS


def test_unknown_series_is_a_plain_error_and_not_retried(monkeypatch):
    calls = _serve(monkeypatch, [_FakeResponse(404)])
    with pytest.raises(fred_data.FredError, match="no series"):
        fred_data.get_series("NOPE")
    assert len(calls) == 1


def test_html_error_page_is_rejected_and_not_cached(monkeypatch):
    _serve(monkeypatch, [_FakeResponse(200, "<html>Error</html>")])
    with pytest.raises(fred_data.FredError, match="didn't return CSV"):
        fred_data.get_series("BAD")
    assert not os.path.exists(fred_data._cache_path("BAD"))


def test_credit_spreads_safest_first_in_decimals_and_isolates_failures(monkeypatch):
    def csv_for(series_id, value):
        return f"observation_date,{series_id}\n2026-12-23,{value}\n"

    values = {"BAMLC0A1CAAA": 0.47, "BAMLC0A2CAA": 0.68, "BAMLC0A3CA": 0.80, "BAMLC0A4CBBB": 1.21,
              "BAMLH0A1HYBB": 2.08, "BAMLH0A2HYB": 3.96}  # CCC deliberately missing -> 404

    def fake_get(url, headers=None, timeout=None):
        series_id = url.rsplit("=", 1)[1]
        if series_id in values:
            return _FakeResponse(200, csv_for(series_id, values[series_id]))
        return _FakeResponse(404)

    monkeypatch.setattr(fred_data.requests, "get", fake_get)
    table = fred_data.credit_spreads()

    assert list(table.index) == ["AAA", "AA", "A", "BBB", "BB", "B", "CCC & lower"]
    assert table.loc["BBB", "OAS"] == pytest.approx(0.0121)
    assert table.loc["BBB", "As of"] == "2026-12-23"
    # One failed rating leaves just that row blank -- the rest still load.
    assert pd.isna(table.loc["CCC & lower", "OAS"])
    assert table["OAS"].iloc[:6].is_monotonic_increasing
