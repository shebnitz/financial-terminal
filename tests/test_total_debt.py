"""
Tier 6a (v1.16): Total debt expansion -- Short-term borrowings and Finance
lease liabilities folded into Total debt, without double-counting debt a
company already bundles into a combined tag -- plus the ORCL non-current
debt tag and the GOOGL/AMZN purchases-of-investments tag fixes.

Every fixture below is shaped like (and uses the real numbers from) a
specific company's live SEC filing data, checked 2026-12-27, so each test
pins down a real-world tagging pattern rather than an invented one.
All offline -- no network.

Run with:  python -m pytest tests/test_total_debt.py -v
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd  # noqa: E402

import sec_edgar  # noqa: E402

END = "2026-09-30"
M = 1_000_000  # values below are in $ millions, like the comments


def _instant(end, val, form="10-Q"):
    return {"end": end, "val": val, "form": form, "filed": end, "accn": "x", "fy": 2026, "fp": "Q3"}


def _duration(start, end, val, form="10-Q"):
    return {"start": start, "end": end, "val": val, "form": form, "filed": end, "accn": "x", "fy": 2026, "fp": "Q3"}


def _facts(tags: dict[str, float], end: str = END) -> dict:
    """A fake company-facts blob with one balance-sheet value per tag."""
    return {
        "entityName": "Fake Corp",
        "facts": {"us-gaap": {tag: {"units": {"USD": [_instant(end, val * M)]}} for tag, val in tags.items()}},
    }


def _balance_sheet(monkeypatch, tags: dict[str, float], end: str = END):
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: _facts(tags, end))
    return sec_edgar.build_statement("0000000000", "Balance Sheet", n_periods=1)


def _total_debt(df, end: str = END):
    value = df.loc["Total debt", end]
    return None if value != value else value / M  # NaN -> None


def test_amzn_shape_adds_short_term_borrowings_and_finance_lease_split(monkeypatch):
    # AMZN, 2026-09-30: finance leases sit outside its debt line, in
    # accrued/other liabilities -- so they belong in Total debt.
    df = _balance_sheet(
        monkeypatch,
        {
            "ShortTermBorrowings": 380,
            "LongTermDebtCurrent": 6_827,
            "LongTermDebtNoncurrent": 173_125,
            "FinanceLeaseLiabilityCurrent": 1_866,
            "FinanceLeaseLiabilityNoncurrent": 12_629,
            "FinanceLeaseLiability": 14_495,
        },
    )
    assert df.loc["Short-term borrowings", END] == 380 * M
    assert df.loc["Finance lease liabilities, current", END] == 1_866 * M
    assert df.loc["Finance lease liabilities, non-current", END] == 12_629 * M
    # The split is used -- not the split AND the total (that would double).
    assert _total_debt(df) == 380 + 6_827 + 173_125 + 1_866 + 12_629


def test_msft_shape_uses_finance_lease_total_when_no_split_is_reported(monkeypatch):
    # MSFT reports only FinanceLeaseLiability -- $70,973M at 2026-09-30,
    # bigger than its notes. Leaving it out would understate debt ~3x.
    df = _balance_sheet(
        monkeypatch,
        {"LongTermDebtCurrent": 4_391, "LongTermDebtNoncurrent": 31_090, "FinanceLeaseLiability": 70_973},
    )
    assert _total_debt(df) == 4_391 + 31_090 + 70_973


def test_finance_lease_total_falls_back_to_current_plus_noncurrent(monkeypatch):
    df = _balance_sheet(
        monkeypatch,
        {"LongTermDebtNoncurrent": 100, "FinanceLeaseLiabilityCurrent": 10, "FinanceLeaseLiabilityNoncurrent": 40},
    )
    assert df.loc["Finance lease liabilities, total", END] == 50 * M


def test_orcl_noncurrent_debt_comes_from_long_term_notes_and_loans(monkeypatch):
    # The v1.15 open gap: none of LongTermDebtNoncurrent / LongTermDebt has
    # ORCL data. Its real tags are LongTermNotesAndLoans (every quarter)
    # and LongTermNotesPayable (fiscal year-ends only).
    df = _balance_sheet(
        monkeypatch,
        {
            "NotesPayableCurrent": 9_924,
            "LongTermNotesAndLoans": 124_927,
            "FinanceLeaseLiabilityCurrent": 826,
            "FinanceLeaseLiabilityNoncurrent": 9_689,
        },
        end="2026-11-30",
    )
    assert df.loc["Long-term debt", "2026-11-30"] == 124_927 * M
    assert _total_debt(df, "2026-11-30") == 9_924 + 124_927 + 826 + 9_689


def test_orcl_fiscal_year_end_long_term_notes_payable(monkeypatch):
    df = _balance_sheet(monkeypatch, {"LongTermNotesPayable": 122_342}, end="2026-05-31")
    assert df.loc["Long-term debt", "2026-05-31"] == 122_342 * M


def test_t_shape_lease_inclusive_tags_do_not_add_finance_leases_again(monkeypatch):
    # AT&T, FY2025: LongTermDebtAndCapitalLeaseObligations ($127,089M) +
    # DebtCurrent ($9,011M) already include its finance leases -- they equal
    # its LongTermDebt total ($134,718M) + FinanceLeaseLiability ($1,382M)
    # exactly. Adding the lease rows on top would double-count them.
    df = _balance_sheet(
        monkeypatch,
        {
            "DebtCurrent": 9_011,
            "LongTermDebtAndCapitalLeaseObligations": 127_089,
            "LongTermDebt": 134_718,
            "FinanceLeaseLiabilityCurrent": 190,
            "FinanceLeaseLiabilityNoncurrent": 1_192,
            "FinanceLeaseLiability": 1_382,
        },
        end="2025-12-31",
    )
    # The combined tag is preferred over LongTermDebt, which for AT&T is the
    # TOTAL including the current portion.
    assert df.loc["Long-term debt", "2025-12-31"] == 127_089 * M
    assert _total_debt(df, "2025-12-31") == 134_718 + 1_382


def test_debt_current_already_includes_short_term_borrowings(monkeypatch):
    # DebtCurrent is ALL current debt, so a separately-tagged short-term
    # borrowings figure must not be added on top of it.
    df = _balance_sheet(
        monkeypatch, {"DebtCurrent": 1_311, "ShortTermBorrowings": 500, "LongTermDebt": 7_956}
    )
    assert _total_debt(df) == 1_311 + 7_956


def test_ko_shape_commercial_paper_plus_combined_current_maturities(monkeypatch):
    # KO, FY2025: commercial paper ($1,495M) and current maturities
    # ($1,822M, combined tag) are two different debts -- both count.
    df = _balance_sheet(
        monkeypatch,
        {
            "CommercialPaper": 1_495,
            "LongTermDebtAndCapitalLeaseObligationsCurrent": 1_822,
            "LongTermDebtAndCapitalLeaseObligations": 42_119,
        },
        end="2025-12-31",
    )
    assert _total_debt(df, "2025-12-31") == 1_495 + 1_822 + 42_119


def test_ibm_shape_one_short_term_figure_tagged_twice_counts_once(monkeypatch):
    # IBM, FY2024: its single "Short-term debt" line is tagged both as
    # ShortTermBorrowings ($5,089M) and as the combined current tag
    # ($5,059M) -- one balance reported twice, not two debts.
    df = _balance_sheet(
        monkeypatch,
        {
            "ShortTermBorrowings": 5_089,
            "LongTermDebtAndCapitalLeaseObligationsCurrent": 5_059,
            "LongTermDebtNoncurrent": 49_884,
        },
        end="2024-12-31",
    )
    assert _total_debt(df, "2024-12-31") == 5_059 + 49_884


def test_total_debt_is_blank_when_only_leases_are_reported():
    # No debt line at all this period -> blank, not a lease-only "Total debt".
    assert sec_edgar._total_debt({"Finance lease liabilities, total": 100}) is None


def test_total_debt_without_source_info_still_sums_plainly():
    # A caller that doesn't pass _sources (e.g. a hand-built dict) gets the
    # straightforward sum -- no tag is treated as lease-inclusive.
    r = {
        "Short-term borrowings": 1,
        "Long-term debt, current portion": 2,
        "Long-term debt": 3,
        "Finance lease liabilities, current": 4,
        "Finance lease liabilities, non-current": 5,
    }
    assert sec_edgar._total_debt(r) == 15


def test_same_figure_helper():
    assert sec_edgar._same_figure(5_089, 5_059)
    assert not sec_edgar._same_figure(1_495, 1_822)
    assert not sec_edgar._same_figure(None, 5)
    assert not sec_edgar._same_figure(0, 0)


def test_purchases_of_investments_prefers_marketable_securities_over_afs_note_figure(monkeypatch):
    # AMZN, FY2025: its cash-flow line is PaymentsToAcquireMarketableSecurities
    # ($54,770M); the AFS tag carries a small note-level figure ($1,400M)
    # that used to win and understate purchases ~40x.
    start, end = "2025-01-01", "2025-12-31"
    facts = {
        "entityName": "AMZN-shaped Corp",
        "facts": {
            "us-gaap": {
                "PaymentsToAcquireMarketableSecurities": {
                    "units": {"USD": [_duration(start, end, 54_770 * M, form="10-K")]}
                },
                "PaymentsToAcquireAvailableForSaleSecuritiesDebt": {
                    "units": {"USD": [_duration(start, end, 1_400 * M, form="10-K")]}
                },
            }
        },
    }
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: facts)
    df = sec_edgar.build_statement("0000000000", "Cash Flow Statement", n_periods=1, period_type="annual")
    assert df.loc["Purchases of investments", end] == 54_770 * M


# ---------------------------------------------------------------------------
# v1.25: Total debt incl. operating leases
# ---------------------------------------------------------------------------

def _row(df, label, end: str = END):
    value = df.loc[label, end]
    return None if value != value else value / M


def test_total_debt_incl_operating_leases_prefers_the_total_tag(monkeypatch):
    # MSFT shape: the total ($27,546M) is tagged, the current part isn't --
    # current + non-current alone would miss ~$5.8B.
    df = _balance_sheet(
        monkeypatch,
        {"LongTermDebtCurrent": 4_391, "LongTermDebtNoncurrent": 31_090, "FinanceLeaseLiability": 70_973,
         "OperatingLeaseLiability": 27_546, "OperatingLeaseLiabilityNoncurrent": 21_700},
    )
    assert _row(df, "Operating lease liabilities, total") == 27_546
    assert _row(df, "Total debt incl. operating leases") == 4_391 + 31_090 + 70_973 + 27_546
    assert _total_debt(df) == 4_391 + 31_090 + 70_973  # Total debt itself unchanged


def test_operating_lease_total_falls_back_to_current_plus_noncurrent(monkeypatch):
    df = _balance_sheet(
        monkeypatch,
        {"LongTermDebtNoncurrent": 100, "OperatingLeaseLiabilityCurrent": 5, "OperatingLeaseLiabilityNoncurrent": 20},
    )
    assert _row(df, "Operating lease liabilities, total") == 25
    assert _row(df, "Total debt incl. operating leases") == 125


def test_total_debt_incl_operating_leases_needs_debt_and_tolerates_no_leases(monkeypatch):
    df = _balance_sheet(monkeypatch, {"LongTermDebtNoncurrent": 100})
    assert _row(df, "Total debt incl. operating leases") == 100
    df = _balance_sheet(monkeypatch, {"OperatingLeaseLiability": 50})
    assert _row(df, "Total debt incl. operating leases") is None


def test_leverage_preset_shows_the_new_row():
    assert "Total debt incl. operating leases" in sec_edgar.PRESETS_BY_LABEL["Leverage Mode"].fields


# ---------------------------------------------------------------------------
# v1.26: Total debt broken out into its parts (sub-rows under the total)
# ---------------------------------------------------------------------------

FY_END, Q_END = "2025-09-27", "2025-12-27"


def _two_period_facts(fy_tags: dict[str, float], q_tags: dict[str, float]) -> dict:
    """AAPL-shaped: a fiscal year-end (10-K) and the next quarter (10-Q)."""
    tags: dict[str, list] = {}
    for end, form, vals in ((FY_END, "10-K", fy_tags), (Q_END, "10-Q", q_tags)):
        for tag, val in vals.items():
            tags.setdefault(tag, []).append(_instant(end, val * M, form))
    return {"entityName": "Fake Corp", "facts": {"us-gaap": {t: {"units": {"USD": v}} for t, v in tags.items()}}}


AAPL_FY = {"CommercialPaper": 7_979, "LongTermDebtCurrent": 12_350, "LongTermDebtNoncurrent": 78_328,
           "FinanceLeaseLiabilityCurrent": 600, "FinanceLeaseLiabilityNoncurrent": 900,
           "OperatingLeaseLiability": 12_000}
AAPL_Q = {"CommercialPaper": 1_997, "LongTermDebtCurrent": 9_906, "LongTermDebtNoncurrent": 68_208}


def _aapl_sheet(monkeypatch):
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: _two_period_facts(AAPL_FY, AAPL_Q))
    return sec_edgar.build_statement("0000000000", "Balance Sheet", n_periods=2)


def test_parts_add_up_to_total_debt_in_every_period(monkeypatch):
    df = _aapl_sheet(monkeypatch)
    for end in (FY_END, Q_END):
        parts = df.loc[list(sec_edgar.DEBT_PARTS), end].fillna(0).sum()
        assert parts == df.loc["Total debt", end]
    assert _row(df, sec_edgar.DEBT_PART_FINANCE_LEASES, FY_END) == 1_500
    assert _row(df, sec_edgar.DEBT_PART_FINANCE_LEASES, Q_END) is None
    assert _row(df, sec_edgar.DEBT_PART_OPERATING_LEASES, FY_END) == 12_000


def test_missing_parts_flags_a_part_reported_in_another_period(monkeypatch):
    df = _aapl_sheet(monkeypatch)
    flagged = sec_edgar.missing_parts("Balance Sheet", df)
    assert flagged == {(sec_edgar.DEBT_PART_FINANCE_LEASES, Q_END), (sec_edgar.DEBT_PART_OPERATING_LEASES, Q_END)}


def test_missing_parts_ignores_parts_never_reported_or_only_zero():
    labels = ["Total debt", sec_edgar.DEBT_PART_SHORT_TERM, sec_edgar.DEBT_PART_FINANCE_LEASES]
    df = pd.DataFrame({"a": [100.0, 0.0, None], "b": [90.0, None, None]}, index=labels)
    assert sec_edgar.missing_parts("Balance Sheet", df) == set()


def test_lease_inclusive_tags_note_why_finance_leases_add_nothing(monkeypatch):
    # T shape: the debt lines are lease-inclusive tags, so the separately
    # tagged finance leases contribute nothing -- and the table says why.
    df = _balance_sheet(
        monkeypatch,
        {"DebtCurrent": 9_000, "LongTermDebtAndCapitalLeaseObligations": 127_000, "FinanceLeaseLiability": 1_400},
    )
    assert _row(df, sec_edgar.DEBT_PART_FINANCE_LEASES) is None
    assert "lease-inclusive" in df.attrs[sec_edgar.DEBT_NOTES_KEY][sec_edgar.DEBT_PART_FINANCE_LEASES][END]
    flagged = sec_edgar.missing_parts("Balance Sheet", df)
    assert (sec_edgar.DEBT_PART_FINANCE_LEASES, END) not in flagged


def test_short_term_notes_for_debt_current_and_one_balance_tagged_twice():
    srcs = {"Long-term debt, current portion": "DebtCurrent"}
    parts = sec_edgar.debt_components({"Short-term borrowings": 5, "Long-term debt, current portion": 20,
                                       sec_edgar.SOURCES_KEY: srcs})
    assert parts[sec_edgar.DEBT_PART_SHORT_TERM] == (None, "included in current portion (DebtCurrent)")
    parts = sec_edgar.debt_components({"Short-term borrowings": 5_089, "Long-term debt, current portion": 5_059,
                                       sec_edgar.SOURCES_KEY: {"Short-term borrowings": "ShortTermBorrowings"}})
    assert parts[sec_edgar.DEBT_PART_SHORT_TERM][0] is None
    assert "tagged twice" in parts[sec_edgar.DEBT_PART_SHORT_TERM][1]


def test_sub_rows_follow_their_parent_and_have_no_checkbox():
    assert sec_edgar.DEBT_PART_SHORT_TERM not in sec_edgar.statement_field_labels("Balance Sheet")
    grouped = [label for g in sec_edgar.statement_categories("Balance Sheet").values() for label in g]
    assert not set(grouped) & set(sec_edgar.child_rows("Balance Sheet"))
    labels = ["Total assets", "Total debt", sec_edgar.DEBT_PART_CURRENT,
              "Total debt incl. operating leases", sec_edgar.DEBT_PART_OPERATING_LEASES]
    shown = sec_edgar.rows_to_show("Balance Sheet", labels, {"Total debt": True,
                                                            "Total debt incl. operating leases": False})
    assert shown == ["Total assets", "Total debt", sec_edgar.DEBT_PART_CURRENT]
    assert sec_edgar.display_labels("Balance Sheet")[sec_edgar.DEBT_PART_CURRENT] == "Current portion of long-term debt"


def test_app_shows_parts_indented_with_missing_flags(monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: _two_period_facts(AAPL_FY, AAPL_Q))
    monkeypatch.setattr(sec_edgar, "get_cik_for_ticker", lambda ticker: "0000320193")
    monkeypatch.setattr(sec_edgar, "company_name", lambda cik: "Fake Corp")
    app_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")
    at = AppTest.from_file(app_path, default_timeout=30).run()
    [sb for sb in at.sidebar.selectbox if sb.label == "Statement"][0].select("Balance Sheet").run()
    [b for b in at.sidebar.button if b.label == "Fetch data"][0].click().run()
    assert not at.exception, at.exception
    table = at.dataframe[0].value
    assert "\u2003↳ Finance lease liabilities" in table.index
    assert table.loc["\u2003↳ Finance lease liabilities", Q_END] == "⚠ missing"
    assert table.loc["Total debt", Q_END].startswith("⚠ ")
    assert table.loc["Total debt", FY_END] == f"{7_979 + 12_350 + 78_328 + 1_500:,}"


# ---------------------------------------------------------------------------
# v1.27: gaps the itemized view surfaced (GOOGL, KO, META)
# ---------------------------------------------------------------------------

def test_commercial_paper_close_to_current_maturities_is_not_a_duplicate(monkeypatch):
    # GOOGL, 2024-09-30: $1,000M commercial paper, $999M current maturities --
    # within 2%, but commercial paper can't hide current maturities.
    df = _balance_sheet(
        monkeypatch, {"CommercialPaper": 1_000, "LongTermDebtCurrent": 999, "LongTermDebtNoncurrent": 12_297}
    )
    assert _row(df, sec_edgar.DEBT_PART_SHORT_TERM) == 1_000
    assert _total_debt(df) == 1_000 + 999 + 12_297


def test_ko_loans_and_notes_payable_beats_commercial_paper(monkeypatch):
    # KO FY2025: "Loans and notes payable" $1,551M = commercial paper $1,495M + other $56M.
    df = _balance_sheet(
        monkeypatch,
        {"NotesAndLoansPayable": 1_551, "CommercialPaper": 1_495, "OtherShortTermBorrowings": 56,
         "LongTermDebtAndCapitalLeaseObligationsCurrent": 1_822, "LongTermDebtAndCapitalLeaseObligations": 42_119},
    )
    assert _row(df, "Short-term borrowings") == 1_551
    assert _total_debt(df) == 1_551 + 1_822 + 42_119


def test_a_gap_between_zeros_is_not_flagged_but_one_next_to_a_value_is():
    # Columns newest first, META-shaped current portion: 2,747 / blank / blank / 0 / blank / blank.
    cols = ["q6", "q5", "q4", "q3", "q2", "q1"]
    df = pd.DataFrame(
        [[100.0] * 6, [2_747.0, None, None, 0.0, None, None]],
        index=["Total debt", sec_edgar.DEBT_PART_CURRENT], columns=cols,
    )
    flagged = sec_edgar.missing_parts("Balance Sheet", df)
    assert flagged == {(sec_edgar.DEBT_PART_CURRENT, "q5"), (sec_edgar.DEBT_PART_CURRENT, "q4")}


# ---------------------------------------------------------------------------
# v1.28: JNJ -- current maturities inside short-term borrowings; stray dates
# ---------------------------------------------------------------------------

def test_jnj_short_term_line_already_holds_current_maturities(monkeypatch):
    # JNJ FY2025: "Loans and notes payable" $8,495M (ShortTermBorrowings) is
    # all its current debt (DebtCurrent $8,500M) -- the $2,000M of current
    # maturities it also tags is inside it, so it must not be added again.
    df = _balance_sheet(
        monkeypatch,
        {"ShortTermBorrowings": 8_495, "DebtCurrent": 8_500, "LongTermDebtCurrent": 2_000,
         "LongTermDebtNoncurrent": 39_438},
    )
    assert _row(df, "Current debt, total") == 8_500
    assert _row(df, sec_edgar.DEBT_PART_CURRENT) is None
    assert "included in short-term" in df.attrs[sec_edgar.DEBT_NOTES_KEY][sec_edgar.DEBT_PART_CURRENT][END]
    assert _total_debt(df) == 8_495 + 39_438


def test_separate_short_term_and_current_maturities_both_count_when_debt_current_differs(monkeypatch):
    # PEP-like: short-term borrowings and current maturities are distinct,
    # and DebtCurrent (their sum) doesn't match short-term alone.
    df = _balance_sheet(
        monkeypatch,
        {"ShortTermBorrowings": 4_000, "DebtCurrent": 6_000, "LongTermDebtCurrent": 2_000,
         "LongTermDebtNoncurrent": 30_000},
    )
    assert _total_debt(df) == 4_000 + 2_000 + 30_000


def test_balance_sheet_ignores_point_in_time_facts_off_its_period_ends(monkeypatch):
    # JNJ tagged commercial paper issued on 2024-05-15 (mid-quarter), and
    # companies tag opening balances the day after year-end when adopting a
    # standard (2019-01-01). Neither is a balance-sheet date.
    def facts(cik):
        usd = lambda end, val, form="10-Q": _instant(end, val * M, form)
        return {"entityName": "Fake", "facts": {"us-gaap": {
            "Assets": {"units": {"USD": [usd("2024-03-31", 900), usd("2024-06-30", 950)]}},
            "StockholdersEquity": {"units": {"USD": [usd("2024-09-30", 400)]}},
            "CommercialPaper": {"units": {"USD": [usd("2024-03-31", 1), usd("2024-05-15", 3_600),
                                                  usd("2024-06-30", 2), usd("2019-01-01", 7)]}},
        }}}
    monkeypatch.setattr(sec_edgar, "get_company_facts", facts)
    df = sec_edgar.build_statement("0000000000", "Balance Sheet", n_periods=10)
    assert list(df.columns) == ["2024-09-30", "2024-06-30", "2024-03-31"]  # equity-only date kept


def test_balance_sheet_dates_include_reporting_period_ends():
    facts = {"facts": {"us-gaap": {"NetIncomeLoss": {"units": {"USD": [
        _duration("2025-01-01", "2025-03-31", 1), _duration("2025-01-01", "2025-12-31", 4, "10-K"),
        _duration("2025-05-01", "2025-05-15", 9),  # a two-week window isn't a reporting period
    ]}}}}}
    assert sec_edgar._balance_sheet_dates(facts) == {"2025-03-31", "2025-12-31"}


# ---------------------------------------------------------------------------
# v1.29: CVX -- valuation falls back to the latest balance sheet with
# long-term debt; pre-tax income and cash fallback tags
# ---------------------------------------------------------------------------

def _cvx_facts(cik):
    usd = lambda end, val, form="10-Q": _instant(end, val * M, form)
    return {"entityName": "Fake", "facts": {"us-gaap": {
        "Assets": {"units": {"USD": [usd("2025-12-31", 324_012, "10-K"), usd("2026-09-30", 333_786)]}},
        "ShortTermBorrowings": {"units": {"USD": [usd("2025-12-31", 977, "10-K"), usd("2026-09-30", 731)]}},
        "DebtCurrent": {"units": {"USD": [usd("2025-12-31", 10_918, "10-K")]}},
        "LongTermDebtAndCapitalLeaseObligations": {"units": {"USD": [usd("2025-12-31", 39_781, "10-K")]}},
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents": {"units": {"USD": [
            usd("2025-12-31", 7_285, "10-K"), usd("2026-09-30", 13_919)]}},
    }}}


def test_valuation_uses_latest_balance_sheet_that_reports_long_term_debt(monkeypatch):
    # CVX: its 10-Q long-term debt sits under a company-specific tag SEC's
    # companyfacts doesn't carry -- the newest quarter shows short-term only.
    monkeypatch.setattr(sec_edgar, "get_company_facts", _cvx_facts)
    df, note = sec_edgar.valuation_balance_sheet("0000093410")
    assert list(df.columns) == ["2025-12-31"]
    assert "as of 2025-12-31" in note and "2026-09-30" in note
    assert df.attrs[sec_edgar.SOURCES_KEY]["2025-12-31"]["Long-term debt"] == "LongTermDebtAndCapitalLeaseObligations"
    assert df.loc["Cash and cash equivalents", "2025-12-31"] == 7_285 * M  # restricted-cash fallback


def test_valuation_balance_sheet_is_the_newest_when_it_reports_long_term_debt(monkeypatch):
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: _facts({"LongTermDebtNoncurrent": 100}))
    out, note = sec_edgar.valuation_balance_sheet("0")
    assert note is None and list(out.columns) == [END]


def test_valuation_balance_sheet_without_any_long_term_debt_stays_on_newest(monkeypatch):
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: _facts({"ShortTermBorrowings": 10}))
    out, note = sec_edgar.valuation_balance_sheet("0")
    assert note is None and list(out.columns) == [END]


def test_pre_tax_income_falls_back_to_the_equity_method_variant(monkeypatch):
    tag = "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"
    facts = {"entityName": "Fake", "facts": {"us-gaap": {
        tag: {"units": {"USD": [_duration("2026-07-01", "2026-09-30", 13_625 * M)]}},
    }}}
    monkeypatch.setattr(sec_edgar, "get_company_facts", lambda cik: facts)
    df = sec_edgar.build_statement("0", "Income Statement", n_periods=1)
    assert df.loc["Income before taxes", "2026-09-30"] == 13_625 * M
