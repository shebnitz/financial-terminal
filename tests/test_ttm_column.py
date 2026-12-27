"""
Tests for Tier 7's TTM (trailing-twelve-months) column: build_statement()
now adds a "TTM" column, built from the same company_facts data as
everything else, to the two duration statements (Income Statement, Cash
Flow Statement) in quarterly mode. Balance Sheet (a point-in-time
snapshot) and annual mode (each column is already a full fiscal year)
never get one.

Same approach as test_sec_edgar.py: a small fake "company facts" blob by
hand, handed straight to build_statement() -- no network, no monkeypatch
of build_statement itself, since the whole point is to exercise the real
TTM math.

Run with:  python -m pytest tests/test_ttm_column.py -v
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd  # noqa: E402
import sec_edgar  # noqa: E402


def _duration(start, end, val, form="10-Q"):
    return {"start": start, "end": end, "val": val, "form": form, "filed": end, "accn": "x", "fy": 2026, "fp": "Q2"}


def _instant(end, val, form="10-Q"):
    return {"end": end, "val": val, "form": form, "filed": end, "accn": "x", "fy": 2026, "fp": "Q2"}


# Four consecutive real quarters, deliberately with UNEVEN margins so a
# ratio-of-sums TTM margin and an average-of-quarterly-margins TTM
# margin give different answers -- proving build_statement() does the
# former, not the latter. Revenue: 100/200/300/400 (TTM 1000). Operating
# income: 10/50/30/110 (TTM 200). TTM margin = 200/1000 = 20.0% exactly.
# A naive average of the four quarterly margins (10%, 25%, 10%, 27.5%)
# would instead give 18.125% -- a different, wrong number if that's what
# got computed.
_QUARTERS = [
    ("2025-07-01", "2025-09-30"),  # oldest of the four
    ("2025-10-01", "2025-12-31"),
    ("2026-01-01", "2026-03-31"),
    ("2026-04-01", "2026-06-30"),  # most recent
]
_REVENUE = [100, 200, 300, 400]
_OP_INCOME = [10, 50, 30, 110]
_OCF = [20, 40, 60, 80]  # Net cash from operating activities, TTM = 200
_CAPEX = [5, 5, 5, 5]  # Capital expenditures, TTM = 20 -- TTM FCF = 180

FOUR_QUARTER_FACTS = {
    "entityName": "Four Quarter Corp",
    "facts": {
        "us-gaap": {
            "RevenueFromContractWithCustomerExcludingAssessedTax": {
                "units": {"USD": [_duration(s, e, v) for (s, e), v in zip(_QUARTERS, _REVENUE)]}
            },
            "OperatingIncomeLoss": {
                "units": {"USD": [_duration(s, e, v) for (s, e), v in zip(_QUARTERS, _OP_INCOME)]}
            },
            "NetCashProvidedByUsedInOperatingActivities": {
                "units": {"USD": [_duration(s, e, v) for (s, e), v in zip(_QUARTERS, _OCF)]}
            },
            "PaymentsToAcquirePropertyPlantAndEquipment": {
                "units": {"USD": [_duration(s, e, v) for (s, e), v in zip(_QUARTERS, _CAPEX)]}
            },
            "Assets": {"units": {"USD": [_instant("2026-06-30", 9999)]}},
        }
    },
}


def test_ttm_column_sums_the_four_most_recent_quarters_for_a_raw_line_item(monkeypatch):
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: FOUR_QUARTER_FACTS)
    df = sec_edgar.build_statement("0000000000", "Income Statement", n_periods=4)
    assert "TTM" in df.columns
    assert df.loc["Total revenue", "TTM"] == 1000
    assert df.loc["Operating income", "TTM"] == 200


def test_ttm_derived_metric_is_a_ratio_of_ttm_sums_not_an_average_of_quarterly_ratios(monkeypatch):
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: FOUR_QUARTER_FACTS)
    df = sec_edgar.build_statement("0000000000", "Income Statement", n_periods=4)
    assert list(df.columns)[0] == "TTM"  # leftmost, ahead of the actual dated periods
    # 200 / 1000 = 0.20 exactly. A wrong average-of-quarterly-margins
    # implementation would land on 0.18125 instead -- this pins down
    # which one build_statement() actually does.
    assert df.loc["Operating margin %", "TTM"] == 200 / 1000


def test_ttm_column_on_cash_flow_statement_recomputes_free_cash_flow_from_ttm_sums(monkeypatch):
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: FOUR_QUARTER_FACTS)
    df = sec_edgar.build_statement("0000000000", "Cash Flow Statement", n_periods=4)
    assert df.loc["Net cash from operating activities", "TTM"] == 200
    assert df.loc["Capital expenditures", "TTM"] == 20
    assert df.loc["Free cash flow", "TTM"] == 180  # 200 - 20, from the TTM sums, not re-derived oddly


def test_no_ttm_column_on_balance_sheet(monkeypatch):
    # Balance Sheet is a point-in-time snapshot -- "TTM Total assets"
    # isn't a meaningful concept the way "TTM revenue" is.
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: FOUR_QUARTER_FACTS)
    df = sec_edgar.build_statement("0000000000", "Balance Sheet", n_periods=1)
    assert "TTM" not in df.columns


def test_no_ttm_column_in_annual_mode(monkeypatch):
    # Each column in annual mode is already a full fiscal year -- there's
    # nothing left for "trailing twelve months" to mean there.
    annual_facts = {
        "entityName": "Annual Corp",
        "facts": {
            "us-gaap": {
                "RevenueFromContractWithCustomerExcludingAssessedTax": {
                    "units": {
                        "USD": [
                            _duration("2025-01-01", "2025-12-31", 900, form="10-K"),
                            _duration("2024-01-01", "2024-12-31", 800, form="10-K"),
                        ]
                    }
                },
            }
        },
    }
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: annual_facts)
    df = sec_edgar.build_statement("0000000000", "Income Statement", n_periods=2, period_type="annual")
    assert "TTM" not in df.columns


def test_ttm_column_sums_whatever_is_available_when_fewer_than_four_quarters_exist(monkeypatch):
    # A recent IPO (or a tag-coverage gap) with only two quarters of
    # history should still get an honest PARTIAL TTM -- the sum of what
    # exists, not padded with a guess, not withheld entirely.
    two_quarter_facts = {
        "entityName": "New Co",
        "facts": {
            "us-gaap": {
                "RevenueFromContractWithCustomerExcludingAssessedTax": {
                    "units": {
                        "USD": [
                            _duration("2026-01-01", "2026-03-31", 40),
                            _duration("2026-04-01", "2026-06-30", 60),
                        ]
                    }
                },
            }
        },
    }
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: two_quarter_facts)
    df = sec_edgar.build_statement("0000000000", "Income Statement", n_periods=4)
    assert df.loc["Total revenue", "TTM"] == 100  # 40 + 60, not padded to a false 4-quarter figure


def test_ttm_window_uses_full_history_even_when_display_shows_fewer_periods(monkeypatch):
    # The "how many periods to show" slider (n_periods) is purely a
    # DISPLAY choice -- TTM should still reflect the real trailing four
    # quarters, not get truncated to whatever's visible on screen.
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: FOUR_QUARTER_FACTS)
    df = sec_edgar.build_statement("0000000000", "Income Statement", n_periods=1)
    assert list(df.columns) == ["TTM", "2026-06-30"]  # just one real period shown...
    assert df.loc["Total revenue", "TTM"] == 1000  # ...but a full four-quarter TTM regardless


def test_ttm_column_derives_the_undisclosed_q4_from_the_10k_full_year_total_not_double_counted(monkeypatch):
    """The real-world case the owner asked about directly: most companies
    (MSFT included -- fiscal year ending 6/30) never separately disclose
    a discrete Q4 line item. The 10-K only reports the FULL FISCAL YEAR
    cumulative total (here, a ~365-day entry ending 6/30, filed as a
    10-K) -- there is no standalone ~90-day Q4 fact anywhere in SEC's
    data for most companies. _quarterly_points() already derives the
    standalone Q4 by subtracting the prior 9-month year-to-date
    cumulative total from that full-year figure (this predates Tier 7 --
    see test_sec_edgar.py's own coverage of the same derivation, built
    for Meta's cumulative-only cash-flow tags), and the TTM column just
    sums whatever _quarterly_points() produced for the 4 most recent
    period ends. This pins down that the TTM sum ends up EXACTLY equal
    to the real annual total -- never inflated to ~15 months by
    accidentally summing a 12-month entry in as if it were a fourth
    quarter."""
    msft_shaped_facts = {
        "entityName": "Fiscal June Corp",
        "facts": {
            "us-gaap": {
                "RevenueFromContractWithCustomerExcludingAssessedTax": {
                    "units": {
                        "USD": [
                            _duration("2025-07-01", "2025-09-30", 100, form="10-Q"),  # Q1, genuine standalone
                            _duration("2025-07-01", "2025-12-31", 220, form="10-Q"),  # 6-month YTD cumulative
                            _duration("2025-07-01", "2026-03-31", 360, form="10-Q"),  # 9-month YTD cumulative
                            _duration("2025-07-01", "2026-06-30", 500, form="10-K"),  # FULL FISCAL YEAR -- Q4 is never disclosed on its own
                        ]
                    }
                },
            }
        },
    }
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: msft_shaped_facts)
    df = sec_edgar.build_statement("0000000000", "Income Statement", n_periods=4)
    # Q4 was derived as 500 - 360 = 140, not stored as the raw 500 FY total.
    assert df.loc["Total revenue", "2026-06-30"] == 140
    # TTM = Q1(100) + Q2-derived(120) + Q3-derived(140) + Q4-derived(140) = 500,
    # which is exactly the real annual figure -- never ~15 months' worth.
    assert df.loc["Total revenue", "TTM"] == 500


def test_ttm_column_correct_against_msfts_real_fy2026_revenue_facts(monkeypatch):
    """The owner caught this one by hand: the previous version of this very
    test file (same name's predecessor) used a synthetic fixture where
    every quarter shared one cumulative chain -- it never exercised the
    real-world case where a company ALSO tags a discrete standalone
    quarter (a different start date) for the SAME end as a cumulative
    entry. MSFT does exactly that for Q2 and Q3, and that collision
    broke the old Q4 derivation (see
    test_sec_edgar.py's
    test_quarterly_points_q4_derivation_survives_a_colliding_discrete_quarter_at_q2_or_q3
    for the _quarterly_points()-level version of this same proof). This
    is the same real MSFT FY2026 numbers (fetched live from
    data.sec.gov), one level up, through the actual build_statement()
    TTM path the owner was looking at on screen."""
    msft_real_facts = {
        "entityName": "Microsoft Corporation",
        "facts": {
            "us-gaap": {
                "RevenueFromContractWithCustomerExcludingAssessedTax": {
                    "units": {
                        "USD": [
                            _duration("2025-07-01", "2025-09-30", 77_673_000_000, form="10-Q"),  # Q1 discrete
                            _duration("2025-07-01", "2025-12-31", 158_946_000_000, form="10-Q"),  # H1 cumulative
                            _duration("2025-10-01", "2025-12-31", 81_273_000_000, form="10-Q"),  # Q2 discrete
                            _duration("2025-07-01", "2026-03-31", 241_832_000_000, form="10-Q"),  # 9mo cumulative
                            _duration("2026-01-01", "2026-03-31", 82_886_000_000, form="10-Q"),  # Q3 discrete
                            _duration("2025-07-01", "2026-06-30", 331_839_000_000, form="10-K"),  # FY total
                        ]
                    }
                },
            }
        },
    }
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: msft_real_facts)
    df = sec_edgar.build_statement("0000000000", "Income Statement", n_periods=4)
    assert df.loc["Total revenue", "2025-09-30"] == 77_673_000_000
    assert df.loc["Total revenue", "2025-12-31"] == 81_273_000_000
    assert df.loc["Total revenue", "2026-03-31"] == 82_886_000_000
    assert df.loc["Total revenue", "2026-06-30"] == 90_007_000_000  # the derived Q4, not ~$249B
    # TTM = Q1 + Q2 + Q3 + Q4 = 331,839M -- exactly the real FY total,
    # confirming nothing was double- or over-counted along the way.
    assert df.loc["Total revenue", "TTM"] == 331_839_000_000


def test_ttm_column_excludes_a_fiscal_year_total_with_no_quarterly_baseline_to_derive_from(monkeypatch):
    """The genuine edge case _company_period_is_annual_only() exists to
    flag elsewhere (Comparables Analysis' star-marking): a company whose
    only filing so far is a 10-K with no 10-Q ever filed for that fiscal
    year yet (a first-time filer). There's no earlier cumulative point
    to subtract from, so _quarterly_points() can't derive a standalone
    quarter -- and, correctly, it does NOT fall back to treating the
    full year as if it were one quarter. That period is simply absent
    from the Income Statement table in quarterly mode, so
    build_statement() has nothing to put a TTM column on top of here,
    rather than a wrong one built from a 12-month "quarter"."""
    annual_only_facts = {
        "entityName": "Brand New Filer Corp",
        "facts": {
            "us-gaap": {
                "RevenueFromContractWithCustomerExcludingAssessedTax": {
                    "units": {
                        "USD": [
                            _duration("2025-01-01", "2025-12-31", 900, form="10-K"),
                        ]
                    }
                },
            }
        },
    }
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: annual_only_facts)
    df = sec_edgar.build_statement("0000000000", "Income Statement", n_periods=4)
    assert df.loc["Total revenue"].dropna().empty  # the lone FY total never made it in
    assert "TTM" not in df.columns  # nothing to sum -- all_period_ends came back empty


if __name__ == "__main__":
    print("Every test in this file needs pytest's monkeypatch fixture -- run `pytest tests/test_ttm_column.py -v`.")
