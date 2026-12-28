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
