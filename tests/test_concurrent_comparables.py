"""
Tests for Tier 5's concurrent/multithreaded peer fetching in
build_comparables_table(): each ticker's SEC/Finviz lookups
(_fetch_comparable_row) now run on its own worker thread instead of
one ticker at a time, bounded by MAX_COMPARABLES_WORKERS and paced by
the shared _throttle_http_request() rate limiter.

These tests don't touch SEC or Finviz -- they monkeypatch the same
functions test_comparables.py does, plus they use a small barrier/
timing trick to PROVE several tickers' fetches genuinely overlap in
time, rather than just trusting that ThreadPoolExecutor was used.

Run with:  python -m pytest tests/test_concurrent_comparables.py -v
"""

import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd  # noqa: E402
import sec_edgar  # noqa: E402


# ---------------------------------------------------------------------------
# Reuse the same tiny fake two-company shape test_comparables.py uses, but
# each fake here can be told to pause for a bit before answering, so we can
# measure whether several tickers' work actually overlapped in time.
# ---------------------------------------------------------------------------

def _income_df(sales, ebit, net_income, column):
    return pd.DataFrame({column: [sales, ebit, net_income]}, index=["Total revenue", "Operating income", "Net income"])


def _cash_flow_df(da, column):
    return pd.DataFrame({column: [da]}, index=["Depreciation and amortization"])


def _balance_df(total_debt, cash, column):
    return pd.DataFrame({column: [total_debt, cash]}, index=["Total debt", "Cash and cash equivalents"])


def _make_fake_build_statement(sleep_seconds=0.0):
    def _fake_build_statement(cik, statement, n_periods=4):
        if sleep_seconds:
            time.sleep(sleep_seconds)
        col = f"{cik}_COL"
        if statement == "Income Statement":
            return _income_df(100, 40, 30, col)
        if statement == "Cash Flow Statement":
            return _cash_flow_df(5, col)
        if statement == "Balance Sheet":
            return _balance_df(10, 5, col)
        raise sec_edgar.SecEdgarError(f"no fake data for {cik}/{statement}")

    return _fake_build_statement


def _install_fast_fakes(monkeypatch, sleep_seconds=0.0):
    monkeypatch.setattr(sec_edgar, "get_cik_for_ticker", lambda ticker: f"{ticker}_CIK")
    monkeypatch.setattr(sec_edgar, "company_name", lambda cik: f"{cik} Inc.")
    monkeypatch.setattr(sec_edgar, "_company_period_is_annual_only", lambda cik: False)
    monkeypatch.setattr(sec_edgar, "build_statement", _make_fake_build_statement(sleep_seconds))
    monkeypatch.setattr(
        sec_edgar,
        "get_market_data",
        lambda ticker: {"Price": 10.0, "Market Cap": 500.0, "Beta": 1.0, "P/E": None, "P/B": None, "P/S": None},
    )


def test_several_tickers_fetches_genuinely_overlap_in_time(monkeypatch):
    # Each fake build_statement call sleeps 0.2s, and there are 3 calls
    # per ticker (Income/Cash Flow/Balance Sheet) -- so one ticker alone
    # takes >= 0.6s. If build_comparables_table() still ran tickers one
    # at a time, 5 tickers would take >= 3.0s. Running concurrently
    # (MAX_COMPARABLES_WORKERS=4), they should finish in a small
    # multiple of one ticker's own time, not five times it.
    _install_fast_fakes(monkeypatch, sleep_seconds=0.2)
    tickers = [f"T{i}" for i in range(5)]

    start = time.monotonic()
    df, errors = sec_edgar.build_comparables_table(tickers)
    elapsed = time.monotonic() - start

    assert errors == {}
    assert len(df) == 5 + 2  # 5 companies + Average + Median
    # Generous upper bound: well under what 5 fully-sequential tickers
    # (>= 3.0s) would take, proving real overlap without being a flaky,
    # razor-thin timing assertion.
    assert elapsed < 2.0, f"expected concurrent fetching to be well under 2.0s, took {elapsed:.2f}s"


def test_concurrent_fetch_still_isolates_one_failing_ticker_from_the_rest(monkeypatch):
    # Same error-isolation guarantee the old sequential loop had, now
    # under concurrency: a failure in one worker thread must not sink
    # the batch or get attributed to the wrong ticker.
    _install_fast_fakes(monkeypatch)

    def _flaky_market_data(ticker):
        if ticker == "BADCO":
            raise sec_edgar.MarketDataError(f"no fake market data for {ticker}")
        return {"Price": 10.0, "Market Cap": 500.0, "Beta": 1.0, "P/E": None, "P/B": None, "P/S": None}

    monkeypatch.setattr(sec_edgar, "get_market_data", _flaky_market_data)

    tickers = ["GOODCO1", "BADCO", "GOODCO2", "GOODCO3"]
    df, errors = sec_edgar.build_comparables_table(tickers)

    assert set(errors.keys()) == {"BADCO"}
    assert "GOODCO1_CIK Inc." in df.index
    assert "GOODCO2_CIK Inc." in df.index
    assert "GOODCO3_CIK Inc." in df.index
    assert len(df) == 3 + 2  # 3 good companies + Average + Median


def test_concurrent_fetch_preserves_input_order_regardless_of_completion_order(monkeypatch):
    # Tickers finish in whatever order their worker threads happen to
    # complete, but the resulting table should still list rows in the
    # order the user typed them -- exactly like the old sequential
    # loop always did.
    def _variable_sleep_build_statement(cik, statement, n_periods=4):
        # The FIRST ticker takes the longest, so if row order just
        # reflected completion order, it would land last instead of
        # first.
        if cik == "SLOW_CIK":
            time.sleep(0.3)
        col = f"{cik}_COL"
        if statement == "Income Statement":
            return _income_df(100, 40, 30, col)
        if statement == "Cash Flow Statement":
            return _cash_flow_df(5, col)
        return _balance_df(10, 5, col)

    monkeypatch.setattr(sec_edgar, "get_cik_for_ticker", lambda ticker: f"{ticker}_CIK" if ticker != "SLOW" else "SLOW_CIK")
    monkeypatch.setattr(sec_edgar, "company_name", lambda cik: f"{cik} Inc.")
    monkeypatch.setattr(sec_edgar, "_company_period_is_annual_only", lambda cik: False)
    monkeypatch.setattr(sec_edgar, "build_statement", _variable_sleep_build_statement)
    monkeypatch.setattr(
        sec_edgar,
        "get_market_data",
        lambda ticker: {"Price": 10.0, "Market Cap": 500.0, "Beta": 1.0, "P/E": None, "P/B": None, "P/S": None},
    )

    df, errors = sec_edgar.build_comparables_table(["SLOW", "FAST1", "FAST2"])
    assert errors == {}
    company_rows = [name for name in df.index if name not in ("Average", "Median")]
    assert company_rows == ["SLOW_CIK Inc.", "FAST1_CIK Inc.", "FAST2_CIK Inc."]


def test_empty_ticker_list_short_circuits_without_touching_the_thread_pool(monkeypatch):
    # A defensive check: build_comparables_table([]) (or an input that
    # strips down to nothing) should return a clean empty result, not
    # try to spin up a zero-worker ThreadPoolExecutor.
    df, errors = sec_edgar.build_comparables_table([])
    assert df.empty
    assert errors == {}


def test_throttle_http_request_enforces_a_minimum_gap_across_threads():
    # Unit-level check of the rate limiter itself, independent of
    # build_comparables_table: call it back-to-back from several
    # threads at once and confirm the total time taken is at least
    # (n - 1) * the minimum gap -- i.e. the gate is genuinely shared
    # across threads, not a no-op or a per-thread limiter that would
    # let concurrent callers all through at once.
    n_calls = 5
    original_last = sec_edgar._last_http_request_at
    try:
        sec_edgar._last_http_request_at = 0.0
        start = time.monotonic()
        threads = [threading.Thread(target=sec_edgar._throttle_http_request) for _ in range(n_calls)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        elapsed = time.monotonic() - start
        min_expected = (n_calls - 1) * sec_edgar._MIN_SECONDS_BETWEEN_HTTP_REQUESTS
        assert elapsed >= min_expected * 0.8, (
            f"expected at least ~{min_expected:.2f}s of total pacing across {n_calls} threads, "
            f"took {elapsed:.2f}s -- the rate limiter may not be shared across threads"
        )
    finally:
        sec_edgar._last_http_request_at = original_last


if __name__ == "__main__":
    print("Running test_concurrent_comparables.py manually (prefer `pytest tests/` normally)...")
    test_empty_ticker_list_short_circuits_without_touching_the_thread_pool(None)
    print("Manual (non-monkeypatch) check passed -- run pytest for the full suite.")
