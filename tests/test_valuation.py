"""
Tier 6c (v1.18): offline tests for valuation.py -- synthetic rating,
Cost of Debt build-up, Market Value of Debt from the SEC maturity
schedule (Plan A) or an assumed maturity (Plan B), and operating lease
capitalization. Plus the _ttm_sum double-count regression found while
building it. No network: SEC, FRED and Damodaran's site are all faked.

Run with:  python -m pytest tests/test_valuation.py -v
"""

import os
import sys

import pandas as pd
import pytest
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import fred_data  # noqa: E402
import sec_edgar  # noqa: E402
import valuation  # noqa: E402

B = 1_000_000_000
TABLE = valuation.SNAPSHOT_RATINGS


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CACHE_DIR", str(tmp_path))


# ---------------------------------------------------------------------------
# Damodaran table: parsing, fetching, lookup
# ---------------------------------------------------------------------------

def _page_html(rows_nonfin, rows_fin, as_of="January 2026"):
    """HTML shaped like his ratings.html: the two tables side by side, one
    <tr> holding a non-financial row and a financial row."""
    cells = []
    for (a, b, r, s), (c, d, r2, s2) in zip(rows_nonfin, rows_fin):
        vals = [a, b, r, f"{s * 100:.2f}%", c, d, r2, f"{s2 * 100:.2f}%"]
        cells.append("<tr>" + "".join(f"<td>{v}</td>" for v in vals) + "</tr>")
    return (
        f"<html><p>Date of Analysis : Data used is as of {as_of}</p>"
        "<table><tr><td>&gt;</td><td>&le; to</td><td>Rating is</td><td>Spread is</td></tr>"
        + "".join(cells)
        + "</table></html>"
    )


def test_parse_damodaran_page_reads_both_tables_and_date():
    page = _page_html(valuation._SNAPSHOT_NONFINANCIAL, valuation._SNAPSHOT_FINANCIAL, "January 2027")
    table = valuation.parse_damodaran_ratings(page)
    assert table.source == "live" and table.as_of == "January 2027"
    assert table.nonfinancial == valuation._SNAPSHOT_NONFINANCIAL
    assert table.financial[0] == (-100000, 0.049999, "D2/D", 0.19)


def test_parse_rejects_a_changed_layout():
    with pytest.raises(valuation.ValuationError):
        valuation.parse_damodaran_ratings("<html>Site redesigned</html>")


def test_get_ratings_falls_back_to_snapshot_when_site_unreachable(monkeypatch):
    def boom(*a, **k):
        raise requests.exceptions.ConnectionError("blocked")

    monkeypatch.setattr(valuation.requests, "get", boom)
    table = valuation.get_damodaran_ratings()
    assert table.source == "snapshot" and table.as_of == "January 2026"


def test_get_ratings_fetches_once_then_uses_cache(monkeypatch):
    calls = []
    page = _page_html(valuation._SNAPSHOT_NONFINANCIAL, valuation._SNAPSHOT_FINANCIAL)

    class Resp:
        text = page

        def raise_for_status(self):
            pass

    monkeypatch.setattr(valuation.requests, "get", lambda *a, **k: calls.append(1) or Resp())
    assert valuation.get_damodaran_ratings().source == "live"
    assert valuation.get_damodaran_ratings().source == "live"
    assert len(calls) == 1


@pytest.mark.parametrize(
    "coverage, rating",
    [
        (50.6, "Aaa/AAA"),  # MSFT
        (8.5, "Aaa/AAA"),  # lower bound of the top row
        (6.4, "A1/A+"),  # IBM
        (4.6, "A2/A"),  # ORCL
        (3.2, "A3/A-"),  # T
        (2.7, "Baa2/BBB"),
        (1.3, "B3/B-"),
        (-5.0, "D2/D"),  # negative EBIT
        (None, "Aaa/AAA"),  # no interest expense at all
        (1e9, "Aaa/AAA"),  # off the top of the table
        (0.1999995, "C2/C"),  # in a hairline gap between rows -> nearest row
    ],
)
def test_synthetic_rating_nonfinancial(coverage, rating):
    assert valuation.synthetic_rating(coverage, TABLE)[0] == rating


def test_synthetic_rating_financial_table_uses_its_own_thresholds():
    # 2.6x is only BBB for an industrial but AA for a financial firm.
    assert valuation.synthetic_rating(2.6, TABLE)[0] == "Baa2/BBB"
    assert valuation.synthetic_rating(2.6, TABLE, "financial") == ("Aa2/AA", 0.0055)


@pytest.mark.parametrize(
    "rating, bucket",
    [("Aaa/AAA", "AAA"), ("Aa2/AA", "AA"), ("A3/A-", "A"), ("A1/A+", "A"), ("Baa2/BBB", "BBB"),
     ("Ba1/BB+", "BB"), ("B3/B-", "B"), ("Caa/CCC", "CCC & lower"), ("D2/D", "CCC & lower")],
)
def test_rating_to_oas_bucket(rating, bucket):
    assert valuation.rating_to_oas_bucket(rating) == bucket


def test_credit_spread_matrix_builds_rf_plus_crp_plus_spread():
    oas = pd.DataFrame(
        {"OAS": [0.0047, 0.0068, 0.0080, 0.0121, 0.0208, 0.0396, 0.1332]},
        index=["AAA", "AA", "A", "BBB", "BB", "B", "CCC & lower"],
    )
    m = valuation.credit_spread_matrix(0.0502, oas, TABLE, country_risk_premium=0.01)
    assert m.index[0] == "Aaa/AAA" and m.index[-1] == "D2/D"
    assert m.loc["A3/A-", "OAS bucket"] == "A"
    assert m.loc["A3/A-", "Cost of Debt (OAS)"] == pytest.approx(0.0502 + 0.01 + 0.0080)
    assert m.loc["A3/A-", "Cost of Debt (Damodaran)"] == pytest.approx(0.0502 + 0.01 + 0.0089)


# ---------------------------------------------------------------------------
# Payment schedules and pricing
# ---------------------------------------------------------------------------

def test_thereafter_is_spread_at_the_year_one_to_five_pace():
    # ORCL leases, FY2026: ~3.6B a year, then 23.9B thereafter -> 7 more years.
    s = valuation.PaymentSchedule("2026-05-31", [3.71, 3.60, 3.55, 3.55, 3.52], 23.93)
    amounts = s.annual_amounts()
    assert len(amounts) == 12
    assert sum(amounts) == pytest.approx(s.face_total)
    assert amounts[5] == pytest.approx(23.93 / 7)


def test_thereafter_spreading_is_capped_and_handles_empty_first_five():
    big = valuation.PaymentSchedule("x", [0.1, 0, 0, 0, 0], 100.0)
    assert len(big.annual_amounts()) == 5 + valuation.MAX_THEREAFTER_YEARS
    lump_only = valuation.PaymentSchedule("x", [None] * 5, 50.0)
    assert len(lump_only.annual_amounts()) == 5 + valuation.MAX_THEREAFTER_YEARS


def test_weighted_average_maturity():
    s = valuation.PaymentSchedule("x", [100, 0, 0, 0, 100], None)
    assert s.weighted_average_maturity() == pytest.approx(3.0)
    assert valuation.PaymentSchedule("x", [0] * 5, None).weighted_average_maturity() is None


def test_bond_priced_at_its_own_coupon_is_worth_par():
    s = valuation.PaymentSchedule("x", [10, 10, 10, 10, 10], 50)
    assert valuation.market_value_ratio_from_schedule(s, 0.05, 0.05) == pytest.approx(1.0)
    # A low coupon in a higher-rate world trades below par.
    assert valuation.market_value_ratio_from_schedule(s, 0.02, 0.055) < 1.0


def test_level_coupon_market_value():
    assert valuation.level_coupon_market_value(100, 5, 0.05, 5) == pytest.approx(100)
    assert valuation.level_coupon_market_value(100, 5, 0.0, 5) == pytest.approx(125)
    assert valuation.level_coupon_market_value(100, 2, 0.05, 5) < 100


def _fact(end, val, form, filed=None, start=None):
    e = {"end": end, "val": val, "form": form, "filed": filed or end, "accn": "x", "fy": 2026, "fp": "FY"}
    if start:
        e["start"] = start
    return e


def _facts(tags):
    return {"entityName": "Fake Corp", "facts": {"us-gaap": {t: {"units": {"USD": v}} for t, v in tags.items()}}}


def test_payment_schedule_uses_latest_10k_and_prefers_restated_value():
    names = valuation.DEBT_MATURITY_TAGS
    tags = {name: [_fact("2025-12-31", 5 * B, "10-K"), _fact("2024-12-31", 9 * B, "10-K")] for name in names}
    tags[names[0]].append(_fact("2025-12-31", 6 * B, "10-K/A", filed="2026-03-01"))  # restatement
    tags[names[0]].append(_fact("2026-09-30", 1 * B, "10-Q"))  # quarterly: ignored
    tags[valuation.DEBT_MATURITY_AFTER_TAG] = [_fact("2025-12-31", 20 * B, "10-K")]
    s = valuation.debt_maturity_schedule(_facts(tags))
    assert s.as_of == "2025-12-31"
    assert s.years_one_to_five == [6 * B, 5 * B, 5 * B, 5 * B, 5 * B]
    assert s.thereafter == 20 * B and not s.thereafter_derived


def test_missing_thereafter_is_backed_out_of_the_total():
    # KO tags years 1-5 but no "after year five" bucket.
    tags = {name: [_fact("2025-12-31", 3 * B, "10-K")] for name in valuation.DEBT_MATURITY_TAGS}
    tags["LongTermDebt"] = [_fact("2025-12-31", 40 * B, "10-K")]
    s = valuation.debt_maturity_schedule(_facts(tags))
    assert s.thereafter == 25 * B and s.thereafter_derived
    assert s.notes


def test_no_schedule_tagged_returns_none():
    assert valuation.debt_maturity_schedule(_facts({"Assets": [_fact("2025-12-31", 1, "10-K")]})) is None


# ---------------------------------------------------------------------------
# End to end, on a fake company
# ---------------------------------------------------------------------------

QUARTERS = [("2025-10-01", "2025-12-31"), ("2026-01-01", "2026-03-31"),
            ("2026-04-01", "2026-06-30"), ("2026-07-01", "2026-09-30")]
BS = "2026-09-30"
FY = "2025-12-31"


def _company(with_schedule=True, with_interest=True):
    q = lambda per_q: [_fact(e, per_q, "10-Q", start=s) for s, e in QUARTERS]  # noqa: E731
    tags = {
        "OperatingIncomeLoss": q(1.15 * B),  # 4.6B TTM
        "LongTermDebtNoncurrent": [_fact(BS, 90 * B, "10-Q")],
        "LongTermDebtCurrent": [_fact(BS, 10 * B, "10-Q")],
        "FinanceLeaseLiability": [_fact(BS, 5 * B, "10-Q")],
        "OperatingLeaseLiability": [_fact(BS, 12 * B, "10-Q"), _fact(FY, 10 * B, "10-K")],
        "LongTermDebtFairValue": [_fact(BS, 88 * B, "10-Q")],
    }
    if with_interest:
        tags["InterestExpenseNonoperating"] = q(0.25 * B)  # 1.0B TTM -> 4.6x coverage
    for i, name in enumerate(valuation.OPERATING_LEASE_PAYMENT_TAGS):
        tags[name] = [_fact(FY, 2 * B, "10-K")]
    tags[valuation.OPERATING_LEASE_AFTER_TAG] = [_fact(FY, 2 * B, "10-K")]
    if with_schedule:
        for name in valuation.DEBT_MATURITY_TAGS:
            tags[name] = [_fact(FY, 10 * B, "10-K")]
        tags[valuation.DEBT_MATURITY_AFTER_TAG] = [_fact(FY, 50 * B, "10-K")]
    return _facts(tags)


@pytest.fixture
def fake_world(monkeypatch):
    def install(**kw):
        monkeypatch.setattr(sec_edgar, "get_cik_for_ticker", lambda t: "0000000001")
        monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: _company(**kw))
        monkeypatch.setattr(valuation, "get_damodaran_ratings", lambda: TABLE)
        monkeypatch.setattr(fred_data, "risk_free_rate", lambda: ("2026-12-22", 0.05))
        monkeypatch.setattr(fred_data, "latest_value", lambda sid: ("2026-12-23", 0.008))
    return install


def test_cost_of_debt_end_to_end(fake_world):
    fake_world()
    r = valuation.build_cost_of_debt("fake")
    assert r.interest_coverage == pytest.approx(4.6)
    assert r.rating == "A2/A" and r.oas_bucket == "A"
    assert r.pre_tax_cost_of_debt == pytest.approx(0.05 + 0.008)  # rf + CRP 0 + A OAS
    assert r.book_total_debt == pytest.approx(105 * B)
    assert r.book_debt_ex_leases == pytest.approx(100 * B)
    assert r.finance_leases == pytest.approx(5 * B)
    assert r.effective_coupon == pytest.approx(1.0 / 105)
    assert r.market_value_method == "maturity schedule"
    # Coupon (~0.95%) far below Kd (5.8%) -> debt trades well below book.
    assert r.market_value_debt_ex_leases < 100 * B
    assert r.market_value_of_debt == pytest.approx(r.market_value_debt_ex_leases + 5 * B)
    assert r.reported_fair_value_of_debt == 88 * B
    # Leases: PV/liability ratio at the 10-K, applied to today's 12B liability.
    pv_then = valuation.present_value([2 * B] * 6, r.pre_tax_cost_of_debt)
    assert r.operating_lease_pv == pytest.approx(pv_then / (10 * B) * 12 * B)
    assert r.market_value_of_debt_with_operating_leases == pytest.approx(r.market_value_of_debt + r.operating_lease_pv)


def test_plan_b_assumed_maturity_when_no_schedule(fake_world):
    fake_world(with_schedule=False)
    r = valuation.build_cost_of_debt("fake", assumed_maturity_years=7)
    assert r.market_value_method == "assumed maturity"
    assert r.weighted_average_maturity == 7
    expected = valuation.level_coupon_market_value(100 * B, 1.0 * B, r.pre_tax_cost_of_debt, 7)
    assert r.market_value_debt_ex_leases == pytest.approx(expected)
    assert any("Plan B" in n for n in r.notes)


def test_no_interest_expense_rates_top_and_prices_debt_at_book(fake_world):
    fake_world(with_interest=False)  # AAPL: no interest expense tagged since FY2023
    r = valuation.build_cost_of_debt("fake")
    assert r.interest_coverage is None and r.rating == "Aaa/AAA"
    assert r.market_value_debt_ex_leases == pytest.approx(100 * B, rel=0.03)
    assert any("No interest expense" in n for n in r.notes)


def test_damodaran_spread_option(fake_world):
    fake_world()
    r = valuation.build_cost_of_debt("fake", spread_source="damodaran", country_risk_premium=0.02)
    assert r.spread_source == "damodaran"
    assert r.pre_tax_cost_of_debt == pytest.approx(0.05 + 0.02 + 0.0078)


def test_bad_arguments_are_plain_errors():
    with pytest.raises(valuation.ValuationError):
        valuation.build_cost_of_debt("X", spread_source="bloomberg")
    with pytest.raises(valuation.ValuationError):
        valuation.build_cost_of_debt("X", firm_type="bank")


# ---------------------------------------------------------------------------
# Regression: _ttm_sum must not double-count the TTM column (v1.18)
# ---------------------------------------------------------------------------

def test_ttm_sum_uses_the_ttm_column_instead_of_adding_it_to_the_quarters():
    # MSFT revenue, live 2026-12-27: quarters sum to 346.4B; before the fix
    # _ttm_sum returned 692.9B (quarters + the TTM column itself).
    df = pd.DataFrame(
        {"TTM": [346.445], "2026-09-30": [92.279], "2026-06-30": [90.007],
         "2026-03-31": [82.886], "2025-12-31": [81.273]},
        index=["Total revenue"],
    )
    assert sec_edgar._ttm_sum(df, "Total revenue") == pytest.approx(346.445)
    assert sec_edgar._ttm_sum(df.drop(columns="TTM"), "Total revenue") == pytest.approx(346.445)


def test_quarterly_build_statement_ttm_matches_ttm_sum(monkeypatch):
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: _company())
    df = sec_edgar.build_statement("0000000001", "Income Statement", n_periods=4)
    assert "TTM" in df.columns
    assert sec_edgar._ttm_sum(df, "Operating income") == pytest.approx(4.6 * B)


def test_build_statement_exposes_tag_sources(monkeypatch):
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: _company())
    df = sec_edgar.build_statement("0000000001", "Balance Sheet", n_periods=1)
    sources = df.attrs[sec_edgar.SOURCES_KEY][BS]
    assert sources["Long-term debt"] == "LongTermDebtNoncurrent"
    assert sources["Finance lease liabilities, total"] == "FinanceLeaseLiability"
