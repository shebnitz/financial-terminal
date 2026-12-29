"""
app.py
======
The Streamlit GUI. This file is intentionally "thin" -- it just asks
sec_edgar.py for data and displays it. All the actual logic (talking to
SEC, matching tags, filtering quarters) lives in sec_edgar.py.

To run this app:
    streamlit run app.py

Streamlit re-runs this entire script top-to-bottom every time you
interact with a widget (type in a box, click a button, move a slider).
That feels strange coming from a normal script, but it's the whole
model: your script IS the page, and it just redraws itself. That's why
sec_edgar.py caches SEC's responses to disk -- otherwise every click
would re-download data you already have.
"""

import pandas as pd
import streamlit as st

import beta as beta_mod
import damodaran_industry
import consensus
import dcf
import excel_export
import fred_data
import sec_edgar
import valuation

st.set_page_config(page_title="Financial Terminal", layout="wide")

st.title("Financial Terminal")
st.caption("Free financial statement data straight from SEC EDGAR.")

ALL_STATEMENTS = list(sec_edgar.STATEMENTS.keys())
PRESET_LABELS = [preset.label for preset in sec_edgar.PRESETS]


TOTAL_ROW_STYLE = "background-color: rgba(128, 128, 128, 0.18); font-weight: bold"
PART_ROW_STYLE = "color: #9aa0a6"
MISSING_CELL_STYLE = "background-color: rgba(255, 170, 0, 0.28); color: #8a5a00"


def _breakdown_styler(df: pd.DataFrame, display_df: pd.DataFrame, statement: str, rows: list[str]):
    """The statement table with totals and their parts told apart (v1.26):
    a total row is shaded and bold, its parts are indented (↳) in grey
    beneath it, and a part missing in a period where other periods report
    it is flagged amber -- on the part and on the total it understates."""
    children = sec_edgar.child_rows(statement)
    names = sec_edgar.display_labels(statement)
    parents = set(children.values())
    notes = df.attrs.get(sec_edgar.DEBT_NOTES_KEY, {})
    missing = sec_edgar.missing_parts(statement, df.loc[rows])

    shown = display_df.loc[rows].copy()
    for label, cols in notes.items():
        for col in cols:
            if label in shown.index and col in shown.columns:
                shown.loc[label, col] = "in other line"
    flagged_totals = set()
    for label, col in missing:
        shown.loc[label, col] = "⚠ missing"
        flagged_totals.add((children[label], col))
    for label, col in flagged_totals:
        shown.loc[label, col] = f"⚠ {shown.loc[label, col]}"

    styles = pd.DataFrame("", index=shown.index, columns=shown.columns)
    for label in shown.index:
        if label in parents:
            styles.loc[label] = TOTAL_ROW_STYLE
        elif label in children:
            styles.loc[label] = PART_ROW_STYLE
    for label, col in missing | flagged_totals:
        styles.loc[label, col] = styles.loc[label, col] + "; " + MISSING_CELL_STYLE if styles.loc[label, col] else MISSING_CELL_STYLE

    pretty = {label: f"\u2003↳ {names[label]}" for label in shown.index if label in children}
    shown = shown.rename(index=pretty)
    styles = styles.rename(index=pretty)
    return shown.style.apply(lambda _: styles, axis=None)


def _checkbox_key(statement: str, label: str) -> str:
    """The st.session_state key one field's checkbox widget uses this
    run, e.g. 'chk__Balance Sheet__Total assets'. This key is NOT where
    toggle state actually lives long-term -- see field_toggles below
    for why."""
    return f"chk__{statement}__{label}"


def _trend_series(df: pd.DataFrame, label: str, is_dollar_amount: bool, dollar_divisor: float) -> pd.Series:
    """The values to hand st.line_chart() for one row of df (Tier 5's
    trend chart) -- a plain function, not a Streamlit widget, so it can
    be unit-tested directly without AppTest.

    Three things build_statement()'s df needs fixing up before it's
    chart-ready: its columns are sorted NEWEST period first (right for
    a table, backwards for a left-to-right trend line); missing
    periods are NaN gaps that would otherwise draw as a break straight
    through zero; and a "TTM" column (Tier 7), when the statement has
    one, isn't a real point in time at all -- it's a trailing-twelve-
    months SUMMARY of the other columns, so charting it as if it were
    the newest period would draw a misleading extra point that looks
    like "what comes after the latest quarter" rather than what it
    actually is. `is_dollar_amount`/`dollar_divisor` mirror
    format_value()'s own scaling exactly, so the chart's y-axis always
    agrees with whatever the table above it is showing -- not raw
    dollars while the table says millions.
    """
    series = df.loc[label].drop(labels=["TTM"], errors="ignore").sort_index()  # oldest period first, no TTM
    if is_dollar_amount:
        series = series / dollar_divisor
    return series.dropna()


def _growth_series(df: pd.DataFrame, label: str, periods_back: int) -> pd.Series:
    """The percent-change series for one row of df -- Tier 8's "Growth
    %" chart view, the toggle the owner asked for after seeing a Bloomberg-
    style chart that plotted YoY growth alongside the dollar amount.
    `periods_back` is 1 for QoQ (one quarter back) or 4 for YoY (four
    quarters back, i.e. the same quarter a year ago) in quarterly mode;
    app.py always passes 1 in Annual mode, where each column is
    already a full fiscal year, so "one period back" already means
    "one year ago" and a separate QoQ/YoY choice doesn't apply.

    Works from the RAW, unscaled values -- a percent change is scale-
    invariant ($ millions vs. $ billions gives the identical ratio), so
    unlike _trend_series() there's no dollar_divisor to apply. Same
    TTM-exclusion and chronological sort as _trend_series(), since
    "TTM" isn't a real period to compare against either.

    One honest limitation, the same trade-off _ttm_sum() already
    accepts in sec_edgar.py: this compares POSITIONS in the available
    series, not calendar-aligned periods. If SEC is missing a quarter
    in the middle of the data (a tag-coverage gap), "4 positions back"
    quietly stops meaning "four quarters ago" and starts meaning "four
    REPORTED periods ago" -- a different, unflagged calendar span.
    """
    series = df.loc[label].drop(labels=["TTM"], errors="ignore").sort_index()  # oldest period first, no TTM
    return series.pct_change(periods=periods_back).dropna()


def _apply_preset():
    """Runs as the Preset selectbox's on_change callback -- which
    Streamlit calls BEFORE it reruns the script and redraws the
    checkboxes below. That ordering is what makes "picking a preset"
    actually check/uncheck boxes: whatever this writes to
    session_state now is what the checkboxes read as their value a
    moment later, when they're instantiated. Setting a widget's
    session_state key AFTER it's already been drawn in the SAME run
    raises an error -- a callback is exactly how you avoid that, since
    it always runs before that redraw.

    A preset can name fields from all three statements at once (e.g.
    Concise includes both Total revenue and Total assets), so this
    updates every statement's remembered toggle state, not just
    whichever one is on screen right now -- switching statements
    afterward still shows the preset applied.
    """
    chosen = st.session_state.preset_choice
    for stmt in sec_edgar.STATEMENTS:
        defaults = sec_edgar.preset_default_fields(chosen, stmt)
        stmt_toggles = st.session_state.field_toggles.setdefault(stmt, {})
        for label in sec_edgar.statement_field_labels(stmt):
            value = label in defaults
            stmt_toggles[label] = value
            # Also overwrite the LIVE widget key, when one already
            # exists, so a statement that's already on screen updates
            # immediately. Streamlit checkboxes always prefer an
            # existing session_state[key] over anything else -- if we
            # only updated field_toggles, a checkbox already drawn for
            # the current statement would keep showing its OLD value
            # until you switched statements and back.
            key = _checkbox_key(stmt, label)
            if key in st.session_state:
                st.session_state[key] = value


with st.sidebar:
    st.header("Look up a company")
    # A second "Fetch data" button, right up top -- functionally
    # identical to the one at the bottom of the sidebar (see
    # fetch_clicked below), just placed here so you don't have to
    # scroll past every field checkbox to re-fetch after changing the
    # ticker. Streamlit requires every widget to have a unique key once
    # there's more than one with the same label, hence key="fetch_top"
    # here and key="fetch_bottom" further down.
    fetch_clicked_top = st.button("Fetch data", type="primary", key="fetch_top")
    ticker = st.text_input("Ticker", value="META").strip().upper()
    statement = st.selectbox("Statement", ALL_STATEMENTS)

    # Tier 4: Annual (10-K) vs. Quarterly (10-Q) -- a straight choice
    # between reported fiscal quarters (the app's original behavior)
    # and reported full fiscal years, not a computed TTM or anything
    # else. sec_edgar.build_statement()'s period_type param does the
    # real work; this radio just picks which string to pass it.
    period_type_choice = st.radio(
        "Period type", ["Quarterly (10-Q)", "Annual (10-K)"], horizontal=True
    )
    period_type = "annual" if period_type_choice.startswith("Annual") else "quarterly"
    n_periods_label = "How many recent fiscal years?" if period_type == "annual" else "How many recent quarters?"
    n_periods = st.slider(n_periods_label, min_value=1, max_value=8, value=4)

    # Tier 5: $ millions vs. $ billions -- purely a DISPLAY/export scale,
    # not a different SEC query (unlike Period type above, this never
    # touches sec_edgar.build_statement() at all). Every dollar AMOUNT
    # gets divided by the chosen number before formatting -- but not
    # every "dollar"-formatted row: EPS and share counts are tagged
    # 'dollar'/'dollar'-ish by field_formats() too, yet dividing EPS by
    # a million makes no sense (it's dollars PER SHARE already), so
    # sec_edgar.field_units() is what tells format_value() which rows
    # are actual USD amounts vs. everything else that just happens to
    # not be a percent or a ratio.
    dollar_unit_choice = st.radio(
        "Dollar units", ["$ millions", "$ billions"], horizontal=True, key="dollar_unit_choice"
    )
    dollar_divisor = 1_000_000 if dollar_unit_choice == "$ millions" else 1_000_000_000

    st.header("Fields to show")
    if "preset_choice" not in st.session_state:
        st.session_state.preset_choice = "Full"  # show everything until the user picks otherwise
    if "field_toggles" not in st.session_state:
        # {statement: {label: bool}} -- the DURABLE record of which
        # fields are checked, independent of any single checkbox
        # widget. This matters because Streamlit quietly forgets a
        # widget's session_state value once that widget isn't drawn
        # for a run (e.g. you switch from Balance Sheet to Income
        # Statement, so Balance Sheet's checkboxes don't get created
        # that run) -- without a separate place to remember it, a
        # manual toggle would be lost the moment you looked away from
        # that statement. Every checkbox below reads its default from
        # here and writes back into it immediately after being drawn.
        st.session_state.field_toggles = {}
    st.selectbox("Preset", PRESET_LABELS, key="preset_choice", on_change=_apply_preset)
    st.caption("Pick individual fields below to fine-tune -- switching presets resets them.")

    # Grouped checkboxes, one subheading per category (Assets /
    # Liabilities / Equity for the Balance Sheet, and so on) -- this
    # replaces the old flat "Line items to include" multiselect now
    # that there are ~20-30 fields per statement instead of a handful.
    stmt_toggles = st.session_state.field_toggles.setdefault(statement, {})
    for category, labels in sec_edgar.statement_categories(statement).items():
        st.subheader(category)
        for label in labels:
            key = _checkbox_key(statement, label)
            if key not in st.session_state:
                # First time this widget is being created THIS visit to
                # this statement -- seed it from what we remember for
                # this field (a past manual toggle, or a preset
                # applied while this statement was off screen), falling
                # back to the active preset if we've never seen this
                # field/statement combo before at all.
                remembered = stmt_toggles.get(label)
                if remembered is None:
                    remembered = label in sec_edgar.preset_default_fields(
                        st.session_state.preset_choice, statement
                    )
                st.session_state[key] = remembered
            checked = st.checkbox(label, key=key)
            stmt_toggles[label] = checked  # keep the durable record current

    fetch_clicked_bottom = st.button("Fetch data", type="primary", key="fetch_bottom")
    # Either button firing this run should trigger the same fetch below.
    fetch_clicked = fetch_clicked_top or fetch_clicked_bottom

if "df" not in st.session_state:
    st.session_state.df = None
    st.session_state.company = None

# Two tabs share this one page: Single Company (everything above, driven
# by the sidebar) and Comparables Analysis (Tier 3 -- its own ticker
# list and controls live in its own tab body, not the sidebar, since
# it isn't tied to the single "Ticker" box above at all).
# Tier 6d adds a third, Valuation, with its own controls too.
tab_single, tab_comparables, tab_valuation, tab_dcf = st.tabs(
    ["Single Company", "Comparables Analysis", "Valuation", "DCF"]
)

with tab_single:
    if fetch_clicked:
        with st.spinner(f"Looking up {ticker} on SEC EDGAR..."):
            try:
                cik = sec_edgar.get_cik_for_ticker(ticker)
                name = sec_edgar.company_name(cik)
                df = sec_edgar.build_statement(cik, statement, n_periods=n_periods, period_type=period_type)
                if df.empty or len(df.columns) == 0:
                    # Most likely: Annual was picked for a company with
                    # no 10-K data under any of this statement's tags
                    # (a very recent IPO, say) -- a blank table with no
                    # explanation would look like a bug, not a "there's
                    # genuinely nothing here" result.
                    st.session_state.df = None
                    period_word = "annual (10-K)" if period_type == "annual" else "quarterly (10-Q)"
                    st.warning(
                        f"No {period_word} data found for {ticker} in {statement}. "
                        + ("Try Quarterly instead." if period_type == "annual" else "Try Annual instead.")
                    )
                else:
                    st.session_state.df = df
                    st.session_state.company = f"{name} ({ticker}) -- CIK {cik}"
                    st.session_state.statement = statement
                    st.session_state.ticker = ticker
                    st.session_state.period_type = period_type
            except sec_edgar.SecEdgarError as e:
                st.session_state.df = None
                st.error(str(e))

    if st.session_state.df is not None:
        df = st.session_state.df
        shown_statement = st.session_state.statement
        shown_period_type = st.session_state.get("period_type", "quarterly")
        period_suffix = " (Annual, 10-K)" if shown_period_type == "annual" else ""
        st.subheader(f"{shown_statement} -- {st.session_state.company}{period_suffix}")

        # Format each row according to what kind of number it holds --
        # dollar figures get comma separators, margins print as a percent,
        # and ratios (like Debt/equity) print as a plain decimal. Without
        # this, a 34.5% margin would get squashed to "0" by the old
        # dollar-only formatting (f"{0.345:,.0f}" rounds to "0"). Always use
        # shown_statement (the statement THIS data was fetched for) here,
        # not the live sidebar dropdown -- if you've since switched
        # statements without re-fetching, those would disagree and every
        # format would silently fall back to "dollar".
        formats = sec_edgar.field_formats(shown_statement)
        units = sec_edgar.field_units(shown_statement)

        def _is_dollar_amount(label: str) -> bool:
            # "dollar"-formatted AND actually denominated in whole USD --
            # excludes EPS ("USD/shares") and share counts ("shares"),
            # which field_formats() also tags "dollar" (it only knows
            # dollar/pct/ratio) but which $mm/$bn scaling would distort.
            return formats.get(label, "dollar") == "dollar" and units.get(label) == "USD"

        def format_value(label: str, v: float) -> str:
            if pd.isnull(v):
                return "—"
            kind = formats.get(label, "dollar")
            if kind == "pct":
                return f"{v:.1%}"
            if kind == "ratio":
                return f"{v:.2f}"
            if _is_dollar_amount(label):
                v = v / dollar_divisor
                # Billions warrants a decimal place (450.0 vs. 449.6 is
                # a real difference at that scale) -- millions doesn't,
                # matching the whole-number convention Comparables
                # Analysis already uses.
                return f"{v:,.1f}" if dollar_divisor == 1_000_000_000 else f"{v:,.0f}"
            if units.get(label) == "USD/shares":
                # EPS -- never touched by the $mm/$bn toggle (wrong
                # unit for that), but it still needs real decimal
                # places: formatting it like a whole-dollar amount
                # (the old, pre-Tier-5 behavior for EVERY "dollar"-kind
                # row) rounds $0.62 to "1", silently destroying EPS.
                return f"{v:,.2f}"
            return f"{v:,.0f}"  # share counts, and anything else plain

        display_df = df.astype(object)
        for label in display_df.index:
            for col in display_df.columns:
                display_df.loc[label, col] = format_value(label, df.loc[label, col])

        dollar_unit_word = "millions" if dollar_divisor == 1_000_000 else "billions"
        st.caption(f"$ in {dollar_unit_word}, except per-share figures and ratios.")

        # Which rows to show/export comes from field_toggles for
        # shown_statement -- the durable record, not a live checkbox
        # widget key, for the same reason formats above uses
        # shown_statement: if you've switched the sidebar to a different
        # statement without re-fetching, shown_statement's checkboxes
        # might not even be on screen (or drawn) this run.
        shown_toggles = st.session_state.field_toggles.get(shown_statement, {})
        # Sub-rows (v1.26: Total debt's parts) have no checkbox -- they're
        # shown, indented, whenever their parent row is.
        selected_rows = sec_edgar.rows_to_show(shown_statement, df.index, shown_toggles)

        if not selected_rows:
            st.warning("Every field is unchecked in the sidebar -- check at least one to see the table.")
        else:
            st.dataframe(_breakdown_styler(df, display_df, shown_statement, selected_rows), use_container_width=True)
            if any(label in sec_edgar.child_rows(shown_statement) for label in selected_rows):
                st.caption(
                    "Indented rows (↳) are the parts of the total above them and add up to it. "
                    "⚠ amber: a part reported in other periods is missing this period, so the total "
                    "is understated there (shown as reported, never filled in). "
                    "\"in other line\": reported, but already inside another debt line, so not added again."
                )

            # The export matches the screen -- same $mm/$bn scale --
            # rather than always being raw dollars, since the whole
            # point of the toggle is picking the scale you want to work
            # with. Unlike display_df above, this stays numeric (not
            # string-formatted) so the CSV is still usable for further
            # math, not just reading.
            export_df = df.loc[selected_rows].copy()
            for label in export_df.index:
                if _is_dollar_amount(label):
                    export_df.loc[label] = export_df.loc[label] / dollar_divisor

            csv_bytes = export_df.to_csv().encode("utf-8")
            st.download_button(
                label=f"Export selected rows to CSV (${dollar_unit_word})",
                data=csv_bytes,
                file_name=f"{st.session_state.ticker}_{shown_statement.replace(' ', '_').lower()}_{dollar_unit_word}.csv",
                mime="text/csv",
            )

        # Tier 5: a simple trend chart for ONE metric at a time, picked
        # independently of the field checkboxes above -- charting is an
        # exploratory look, not an export selection, so it offers every
        # row build_statement() returned for this statement, not just
        # the ones currently checked. Keyed per-statement (same reason
        # the checkboxes are) so switching statements doesn't try to
        # reuse a metric name that statement doesn't have.
        st.subheader("Trend")
        trend_metric = st.selectbox(
            "Metric to chart", df.index.tolist(), key=f"trend_metric__{shown_statement}"
        )

        # Tier 8: a "Growth %" view alongside the plain "Value" view,
        # toggled rather than always-on -- the owner's own words were
        # "growth rate is just as important as the dollar amount...
        # add it as a toggle-able option, not standard in every chart".
        # QoQ vs. YoY only makes sense as a separate choice in
        # Quarterly mode; in Annual mode every column IS already a
        # full fiscal year, so "one period back" already means "one
        # year ago" and there's nothing for a QoQ/YoY picker to do.
        chart_view = st.radio(
            "Chart view", ["Value", "Growth %"], horizontal=True, key=f"trend_view__{shown_statement}"
        )
        growth_basis = None
        if chart_view == "Growth %":
            if shown_period_type == "annual":
                growth_basis = "YoY"
                periods_back = 1
            else:
                growth_basis = st.radio(
                    "Growth basis", ["QoQ", "YoY"], horizontal=True, key=f"trend_growth_basis__{shown_statement}"
                )
                periods_back = 1 if growth_basis == "QoQ" else 4
            trend_data = _growth_series(df, trend_metric, periods_back)
        else:
            trend_data = _trend_series(df, trend_metric, _is_dollar_amount(trend_metric), dollar_divisor)

        if trend_data.empty:
            if chart_view == "Growth %":
                # A likely, non-obvious cause: fewer periods are
                # fetched (the "How many recent quarters?" slider)
                # than YoY needs to find even one prior-year quarter
                # to compare against -- worth calling out explicitly
                # rather than leaving it at a generic "no data".
                non_ttm_periods = len([c for c in df.columns if c != "TTM"])
                if growth_basis == "YoY" and non_ttm_periods <= periods_back:
                    st.caption(
                        f"No YoY growth to chart for {trend_metric} -- that needs at least "
                        f"{periods_back + 1} quarters fetched to find even one same-quarter-last-year "
                        f"comparison. Try raising \"How many recent quarters?\" in the sidebar."
                    )
                else:
                    st.caption(
                        f"No {growth_basis} growth to chart for {trend_metric} -- every "
                        f"period-over-period comparison came back empty."
                    )
            else:
                st.caption(f"No data to chart for {trend_metric} -- every period came back empty.")
        else:
            st.line_chart(trend_data)
            if chart_view == "Growth %":
                st.caption(
                    f"{growth_basis} percent change in {trend_metric}'s own value, period to "
                    f"period -- not a percentage-point change, even for a row already shown as "
                    f"a percent (e.g. a margin going from 20% to 25% shows here as +25% growth, "
                    f"not +5)."
                )
            elif _is_dollar_amount(trend_metric):
                st.caption(f"$ in {dollar_unit_word}.")
            elif formats.get(trend_metric, "dollar") == "pct":
                st.caption("Shown as a fraction (0.30 = 30%), not a percent -- matplotlib/Vega axes don't know about format_value()'s %-string formatting.")
    else:
        st.info("Enter a ticker in the sidebar and click **Fetch data** to get started. Try META, AAPL, or MSFT.")

with tab_comparables:
    st.subheader("Comparables Analysis")
    st.caption(
        "Price, Market Cap and Beta come from Finviz (finvizfinance) -- an unofficial, "
        "free source, since SEC EDGAR only has filed financial statements, not live "
        "market data. Sales / EBITDA / EBIT / Earnings are trailing-twelve-months (TTM), "
        "the sum of each company's own most recently reported four quarters."
    )

    comps_tickers_input = st.text_input(
        "Tickers (comma-separated, up to 10)",
        value="KO, PEP, KDP, MNST, FIZZ",
        key="comps_tickers_input",
    )
    run_comps_clicked = st.button("Run Comparables Analysis", type="primary")

    if "comps_df" not in st.session_state:
        st.session_state.comps_df = None
        st.session_state.comps_errors = {}

    if run_comps_clicked:
        requested_tickers = [t.strip().upper() for t in comps_tickers_input.split(",") if t.strip()]
        if len(requested_tickers) > sec_edgar.MAX_COMPARABLES_TICKERS:
            st.error(
                f"That's {len(requested_tickers)} tickers -- Comparables Analysis supports at "
                f"most {sec_edgar.MAX_COMPARABLES_TICKERS} at a time. Trim the list and try again."
            )
        elif not requested_tickers:
            st.error("Enter at least one ticker.")
        else:
            # Concurrent fetch (Tier 5) with a progress bar -- each ticker
            # still means several SEC EDGAR calls plus one Finviz lookup,
            # but build_comparables_table() now runs several tickers' worth
            # of those calls at once on their own worker threads instead of
            # one ticker at a time, so a ten-ticker run is much closer to
            # one ticker's own time than ten times it.
            progress = st.progress(0.0, text="Starting...")
            comps_df, comps_errors = None, {}
            try:
                # The bar still only advances in two steps (start, done)
                # rather than per-ticker -- now BECAUSE of the concurrency,
                # not despite it: Streamlit widgets aren't safe to update
                # from a worker thread, so a real per-ticker bar would need
                # the worker threads reporting progress back through a
                # thread-safe queue the main thread polls, rather than a
                # simple callback. Not worth the added complexity unless
                # ten-ticker runs still feel slow enough to want it.
                progress.progress(0.2, text=f"Looking up {len(requested_tickers)} tickers...")
                comps_df, comps_errors = sec_edgar.build_comparables_table(requested_tickers)
                progress.progress(1.0, text="Done.")
            except sec_edgar.SecEdgarError as e:
                st.error(str(e))
            finally:
                progress.empty()
            st.session_state.comps_df = comps_df
            st.session_state.comps_errors = comps_errors

    if st.session_state.comps_errors:
        for bad_ticker, reason in st.session_state.comps_errors.items():
            st.warning(f"Skipped **{bad_ticker}**: {reason}")

    if st.session_state.comps_df is not None and not st.session_state.comps_df.empty:
        comps_df = st.session_state.comps_df
        comps_formats = sec_edgar.comparables_field_formats()

        def format_comps_value(kind: str, v: float) -> str:
            if pd.isnull(v):
                return "—"
            if kind == "price":
                return f"${v:,.2f}"
            if kind == "dollar_m":
                return f"{v / 1_000_000:,.0f}"
            if kind == "beta":
                return f"{v:.2f}"
            if kind == "multiple":
                return f"{v:.1f}x"
            return f"{v:,.0f}"

        comps_display = comps_df.astype(object)
        for col in comps_display.columns:
            kind = comps_formats.get(col, "dollar_m")
            for label in comps_display.index:
                comps_display.loc[label, col] = format_comps_value(kind, comps_df.loc[label, col])

        st.dataframe(comps_display, use_container_width=True)
        st.caption(
            "$ in millions except Price and per-share figures. "
            "* = most recently reported period is a full fiscal year (10-K), not a single quarter -- "
            "see TAG_COVERAGE_GUIDE.md / Charter Section 5. "
            "† = EV uses the latest balance sheet that reports long-term debt, not the newest quarter "
            "(the newest one tags it only under a company-specific tag SEC's free data doesn't carry). "
            "EBIT = operating income; where none is tagged (e.g. oil majors), pre-tax income + interest expense."
        )

        csv_bytes = comps_df.to_csv().encode("utf-8")
        st.download_button(
            label="Export comparables table to CSV",
            data=csv_bytes,
            file_name="comparables_analysis.csv",
            mime="text/csv",
        )
    elif run_comps_clicked and not st.session_state.comps_errors:
        st.warning("No data came back for any of those tickers.")


def _format_valuation_value(kind: str, v) -> str:
    """Display text for one build-up row (valuation.Wacc.build_up())."""
    if v is None or (not isinstance(v, str) and pd.isnull(v)):
        return "—"
    if kind == "rate":
        return f"{v:.2%}"
    if kind == "dollar":
        return f"${v / 1e9:,.1f}B"
    if kind == "multiple":
        return f"{v:,.1f}x"
    if kind == "number":
        return f"{v:.2f}"
    return str(v)


with tab_valuation:
    st.subheader("Valuation: Cost of Equity, Cost of Debt, WACC")
    st.caption(
        "Risk-free rate and credit spreads from FRED; synthetic rating, equity risk premium and "
        "country risk from Aswath Damodaran's published tables; beta from our own regression on "
        "Yahoo Finance prices (Finviz's shown for comparison); market cap from Finviz; everything else "
        "from SEC EDGAR filings."
    )

    val_cols = st.columns(3)
    with val_cols[0]:
        val_ticker = st.text_input("Ticker", value="MSFT", key="val_ticker").strip().upper()
        val_country = st.selectbox(
            "Country of operations (for country risk)", valuation.country_names(), key="val_country"
        )
        INDUSTRY_AUTO = "(auto: Damodaran's company list)"
        val_industry = st.selectbox(
            "Industry (Damodaran)", [INDUSTRY_AUTO] + damodaran_industry.industry_names(), key="val_industry",
            help="Aswath Damodaran's industry classification, used for the industry comparison and the "
                 "bottom-up beta. Auto looks the ticker up in his list of ~6,000 US companies.",
        )
    with val_cols[1]:
        val_spread = st.radio(
            "Credit spread",
            ["ICE BofA OAS (live, FRED)", "Damodaran's rating spread"],
            key="val_spread",
        )
        val_leases = st.checkbox("Count capitalized operating leases as debt", value=True, key="val_leases")
        val_financial = st.checkbox("Financial-services firm (rating table)", value=False, key="val_financial")
    with val_cols[2]:
        val_tax_override = st.checkbox("Override marginal tax rate", key="val_tax_override")
        val_tax = st.number_input("Tax rate (%)", min_value=0.0, max_value=60.0, value=25.0, step=0.5,
                                  key="val_tax", disabled=not val_tax_override)
        val_maturity = st.number_input(
            "Assumed debt maturity, years (only if no SEC maturity schedule)",
            min_value=1.0, max_value=30.0, value=float(valuation.DEFAULT_ASSUMED_MATURITY_YEARS), step=1.0,
            key="val_maturity",
        )

    BETA_CHOICES = {
        "Regression, Blume-adjusted": "adjusted",
        "Regression, raw": "raw",
        "Finviz": "finviz",
        "Industry bottom-up": "industry",
        "Your own": "override",
    }
    beta_cols = st.columns([2, 1, 1, 1])
    with beta_cols[0]:
        val_beta_choice = st.radio(
            "Beta used in the cost of equity", list(BETA_CHOICES), horizontal=True, key="val_beta_choice",
            help="Regression = this company's returns vs the S&P 500 Total Return index, from Yahoo Finance "
                 "prices. Blume-adjusted = 0.67 x raw + 0.33 (Bloomberg's adjusted beta), which pulls "
                 "extreme betas toward 1. Industry bottom-up = Damodaran's unlevered beta for the industry "
                 "(cash-corrected), relevered at this company's debt/equity: βu × (1 + (1 − t) × D/E).",
        )
    with beta_cols[1]:
        val_beta_years = st.selectbox("Regression window (years)", list(beta_mod.WINDOW_YEARS),
                                      index=list(beta_mod.WINDOW_YEARS).index(beta_mod.DEFAULT_YEARS),
                                      key="val_beta_years")
    with beta_cols[2]:
        val_beta_freq = st.selectbox("Return frequency", list(beta_mod.FREQUENCIES),
                                     index=list(beta_mod.FREQUENCIES).index(beta_mod.DEFAULT_FREQUENCY),
                                     key="val_beta_freq",
                                     help="5Y monthly is the convention behind Yahoo's and Finviz's betas; "
                                          "2Y weekly is Bloomberg's default.")
    with beta_cols[3]:
        val_beta_own = BETA_CHOICES[val_beta_choice] == "override"
        val_beta = st.number_input("Your beta", min_value=-1.0, max_value=5.0, value=1.0, step=0.05,
                                   key="val_beta", disabled=not val_beta_own)

    run_val_clicked = st.button("Run Valuation", type="primary")
    if "val_result" not in st.session_state:
        st.session_state.val_result = None

    if run_val_clicked:
        if not val_ticker:
            st.error("Enter a ticker.")
        else:
            with st.spinner(f"Building {val_ticker}'s cost of capital..."):
                try:
                    st.session_state.val_result = valuation.build_wacc(
                        val_ticker,
                        country=val_country,
                        beta=val_beta if val_beta_own else None,
                        beta_choice="adjusted" if val_beta_own else BETA_CHOICES[val_beta_choice],
                        beta_years=val_beta_years,
                        beta_frequency=val_beta_freq,
                        tax_rate=val_tax / 100 if val_tax_override else None,
                        spread_source="oas" if val_spread.startswith("ICE") else "damodaran",
                        include_operating_leases=val_leases,
                        firm_type="financial" if val_financial else "nonfinancial",
                        assumed_maturity_years=val_maturity,
                        industry=None if val_industry == INDUSTRY_AUTO else val_industry,
                    )
                except (valuation.ValuationError, sec_edgar.SecEdgarError, fred_data.FredError) as e:
                    st.session_state.val_result = None
                    st.error(str(e))
            st.session_state.val_industry_cmp = None
            st.session_state.val_industry_error = None
            res = st.session_state.val_result
            if res is not None:
                if res.industry is None:
                    st.session_state.val_industry_error = (
                        f"{res.ticker} isn't in Damodaran's US company list (or it couldn't be downloaded); "
                        "pick an industry above for the industry comparison and bottom-up beta."
                    )
                else:
                    try:
                        st.session_state.val_industry_cmp = damodaran_industry.build_industry_comparison(
                            res.ticker, industry=res.industry, wacc=res, industry_source=res.industry_source)
                    except (damodaran_industry.IndustryDataError, sec_edgar.SecEdgarError) as e:
                        st.session_state.val_industry_error = str(e)

    result = st.session_state.val_result
    if result is not None:
        st.markdown(f"#### {result.ticker}")
        m = st.columns(4)
        m[0].metric("Cost of equity", f"{result.cost_of_equity:.2%}")
        m[1].metric("Pre-tax cost of debt", f"{result.debt.pre_tax_cost_of_debt:.2%}",
                    help=f"Synthetic rating {result.debt.rating}")
        m[2].metric("After-tax cost of debt", f"{result.after_tax_cost_of_debt:.2%}")
        m[3].metric("WACC", f"{result.wacc:.2%}")

        def _musd(v):
            return "—" if v is None else f"${v / 1e6:,.0f}M"

        e = st.columns(4)
        e[0].metric("NOPAT = EBIT × (1 − t)", _musd(result.nopat), help="TTM EBIT from SEC × (1 − marginal tax rate)")
        e[1].metric("Invested capital", _musd(result.invested_capital), help="Book equity + book debt (incl. finance leases)")
        e[2].metric("ROIC", "—" if result.roic is None else f"{result.roic:.2%}",
                    delta=None if result.roic is None else f"{result.roic - result.wacc:+.2%} vs WACC")
        e[3].metric("EVA", _musd(result.eva), help="Economic Value Added = NOPAT − WACC × invested capital (Bloomberg)")

        for note in result.notes:
            st.warning(note)

        st.markdown("##### Beta")
        betas = result.beta_comparison()
        betas["Used"] = betas["Used"].map(lambda used: "✓" if used else "")
        betas["Value"] = betas["Value"].map(lambda v: f"{v:.2f}")
        st.dataframe(betas[["Used", "Beta", "Value", "Detail"]], use_container_width=True, hide_index=True)

        cmp_ = st.session_state.get("val_industry_cmp")
        st.markdown("##### Industry comparison (Damodaran)")
        if cmp_ is None:
            if st.session_state.get("val_industry_error"):
                st.info(st.session_state.val_industry_error)
        else:
            firms = cmp_.table.value(cmp_.industry, "firms")
            st.caption(
                f"{result.ticker} in **{cmp_.industry}** ({cmp_.industry_source}; "
                f"{0 if firms is None else int(firms):,} US firms). Damodaran's industry averages as of "
                f"{cmp_.table.as_of} ({cmp_.table.source}); company figures from SEC EDGAR on his definitions. "
                "Industry figures aggregate across the industry's firms."
            )
            for note in cmp_.notes:
                st.warning(note)
            frame = cmp_.frame()
            shown = frame[["Metric"]].copy()
            for col in ["Company", "Industry", "Total market"]:
                shown[col] = [
                    "—" if pd.isna(v) else f"{v:.2f}x" if k == "multiple" else _format_valuation_value(k, v)
                    for k, v in zip(frame["Format"], frame[col])
                ]
            shown["Company figure"] = frame["Company figure"]
            st.dataframe(shown, use_container_width=True, hide_index=True, height=36 * (len(shown) + 1) + 4)

        st.markdown("##### Build-up")
        build_up = result.build_up()
        display = build_up[["Section", "Item", "Source"]].copy()
        display.insert(2, "Value", [_format_valuation_value(k, v) for k, v in zip(build_up["Format"], build_up["Value"])])
        st.dataframe(display, use_container_width=True, hide_index=True, height=36 * (len(display) + 1) + 4)

        with st.expander("Credit spread sensitivity (cost of debt at every rating)"):
            matrix = result.credit_matrix.copy()
            for col in ["OAS", "Cost of Debt (OAS)", "Damodaran spread", "Cost of Debt (Damodaran)"]:
                matrix[col] = matrix[col].map(lambda v: "—" if v is None or pd.isnull(v) else f"{v:.2%}")
            st.caption(f"{result.ticker} rates {result.debt.rating} at "
                       f"{_format_valuation_value('multiple', result.debt.interest_coverage)} interest coverage.")
            st.dataframe(matrix, use_container_width=True)

        st.caption(
            "Tip: select cells in any table above and press Ctrl+C to paste them into Excel. "
            "The Excel export rebuilds every figure as a live formula you can trace."
        )
        dl = st.columns(3)
        dl[0].download_button(
            label="Export to Excel (live formulas)",
            data=excel_export.build_valuation_workbook(result, st.session_state.get("val_industry_cmp")),
            file_name=f"valuation_{result.ticker}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            type="primary",
        )
        dl[1].download_button(
            label="Export valuation build-up to CSV",
            data=build_up.drop(columns="Format").to_csv(index=False).encode("utf-8"),
            file_name=f"valuation_{result.ticker}.csv",
            mime="text/csv",
        )
        if cmp_ is not None:
            dl[2].download_button(
                label="Export industry comparison to CSV",
                data=cmp_.frame().drop(columns="Format").to_csv(index=False).encode("utf-8"),
                file_name=f"industry_{result.ticker}.csv",
                mime="text/csv",
            )


# ---------------------------------------------------------------------------
# DCF tab (Tier 9c): Damodaran's FCFF model, prefilled and overridable
# ---------------------------------------------------------------------------

DCF_MONEY_FIELDS = [  # (field, label) -- entered in $ millions
    ("debt", "Debt ($M)"),
    ("minority_interests", "Minority interests ($M)"),
    ("cash", "Cash + short-term investments ($M)"),
    ("non_operating_assets", "Non-operating assets ($M)"),
    ("options_value", "Value of employee options ($M)"),
]
DCF_STORY_GROUPS = ["Growth", "Profitability", "Growth efficiency", "Risk", "Failure"]


def _dcf_widget_value(key: str, fmt: str, value):
    """Model value -> widget value (rates shown in %)."""
    return round(value * 100, 4) if fmt == "rate" else value


def _load_dcf_defaults(inputs: "dcf.DcfInputs") -> None:
    st.session_state.dcf_base = inputs
    for key, (_, _, fmt) in dcf.INPUT_LABELS.items():
        v = getattr(inputs, key)
        st.session_state[f"dcf_{key}"] = int(v) if fmt == "year" else float(_dcf_widget_value(key, fmt, v))
    for key, _ in DCF_MONEY_FIELDS:
        st.session_state[f"dcf_{key}"] = float(getattr(inputs, key) / 1e6)
    st.session_state.dcf_shares = float(inputs.shares / 1e6)
    for g in DCF_STORY_GROUPS:
        st.session_state[f"dcf_story_{g}"] = ""


def _reload_dcf_defaults() -> None:
    """Rebuild every DCF input from the loaded company, with or without the
    analyst consensus (also the checkbox's on_change callback)."""
    cons = st.session_state.get("dcf_consensus") if st.session_state.get("dcf_use_consensus") else None
    _load_dcf_defaults(dcf.default_inputs(st.session_state.dcf_w, st.session_state.dcf_comp, cons))


def _apply_manual_consensus() -> None:
    w = st.session_state.dcf_w
    revs = []
    for k in range(1, 6):
        v = st.session_state.get(f"dcf_manual_rev_{k}") or 0.0
        revs.append(v * 1e6 if v > 0 else None)
    ebit = st.session_state.get("dcf_manual_ebit") or 0.0
    try:
        st.session_state.dcf_consensus = consensus.manual_consensus(
            w.ticker, revs, ebit_final=(ebit * 1e6 if ebit else None),
            analysts=int(st.session_state.get("dcf_manual_analysts") or 0) or None,
            source=st.session_state.get("dcf_manual_source") or "Manual entry")
        st.session_state.dcf_consensus_error = None
        st.session_state.dcf_use_consensus = True
        _reload_dcf_defaults()
    except (consensus.ConsensusError, sec_edgar.SecEdgarError) as e:
        st.session_state.dcf_consensus_error = str(e)


def _fmt_consensus_frame(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy().astype(object)
    for col in ("Revenue", "Revenue low", "Revenue high", "EBIT"):
        out[col] = [("" if v is None or pd.isnull(v) else f"{v / 1e6:,.0f}") for v in frame[col]]
    for col in ("Growth", "Operating margin"):
        out[col] = [("" if v is None or pd.isnull(v) else f"{v:.2%}") for v in frame[col]]
    out["EPS"] = [("" if v is None or pd.isnull(v) else f"{v:.2f}") for v in frame["EPS"]]
    out["Analysts (revenue)"] = [("" if v is None or pd.isnull(v) else f"{int(v)}")
                                 for v in frame["Analysts (revenue)"]]
    return out.rename(columns={"Revenue": "Revenue ($M)", "Revenue low": "Low ($M)",
                               "Revenue high": "High ($M)", "EBIT": "EBIT ($M)"})


def _consensus_panel() -> None:
    w = st.session_state.dcf_w
    cons = st.session_state.get("dcf_consensus")
    st.markdown("#### Analyst consensus (financial drivers, not ratings)")
    if cons is not None and cons.ticker == w.ticker:
        st.caption(f"Source: {cons.source}, as of {cons.as_of}. FY0 = last 10-K (fiscal year ending "
                   f"{cons.fy0_end}), from SEC EDGAR; estimates lined up by fiscal year end. $ millions.")
        st.dataframe(_fmt_consensus_frame(cons.frame()), use_container_width=True, hide_index=True)
        summ = cons.summary()
        summ["Value"] = [("—" if v is None or pd.isnull(v) else f"{v:.2%}") for v in summ["Value"]]
        summ["Analysts"] = [("" if v is None or pd.isnull(v) else f"{int(v)}") for v in summ["Analysts"]]
        st.dataframe(summ, use_container_width=True, hide_index=True)
        for note in cons.notes:
            st.info(note)
        st.checkbox("Use the consensus for growth and target margin (resets the inputs below)",
                    key="dcf_use_consensus", on_change=_reload_dcf_defaults)
        hist = consensus.history(w.ticker)
        if len(hist) >= 2:
            st.caption("Estimate revisions (one point per saved snapshot)")
            st.line_chart(hist.set_index("date")[["revenue_cagr", "target_operating_margin"]])
    elif st.session_state.get("dcf_consensus_error"):
        st.warning(st.session_state.dcf_consensus_error)
    with st.expander("Enter the consensus by hand (e.g. Koyfin)", expanded=cons is None):
        st.caption("Revenue for each future fiscal year and EBIT for the last one, in $ millions. Leave later "
                   "years at 0 if you only have a few. FY0 is the last 10-K, from SEC.")
        cols = st.columns(5)
        for k, col in enumerate(cols, start=1):
            col.number_input(f"Revenue FY+{k} ($M)", min_value=0.0, step=1000.0, format="%.0f",
                             key=f"dcf_manual_rev_{k}")
        cols = st.columns(3)
        cols[0].number_input("EBIT, last year entered ($M)", min_value=0.0, step=100.0, format="%.0f",
                             key="dcf_manual_ebit")
        cols[1].number_input("Number of analysts", min_value=0, step=1, key="dcf_manual_analysts")
        cols[2].text_input("Source", value="Koyfin (manual entry)", key="dcf_manual_source")
        st.button("Use these numbers", key="dcf_manual_apply", on_click=_apply_manual_consensus)


def _fmt_dcf_cell(row: str, v) -> str:
    if v is None or pd.isnull(v):
        return ""
    if row in ("Revenue growth", "Operating margin", "Tax rate", "Cost of capital"):
        return f"{v:.2%}"
    if row == "Sales to capital":
        return f"{v:.2f}x"
    if row == "Cumulative discount factor":
        return f"{v:.4f}"
    return f"{v / 1e6:,.0f}"


with tab_dcf:
    st.subheader("Discounted cash flow (Damodaran's FCFF model)")
    st.caption(
        "A replica of Aswath Damodaran's free-cash-flow-to-the-firm valuation. The base year comes from SEC "
        "EDGAR (trailing twelve months), the cost of capital from the Valuation tab, comparisons from his "
        "industry data. Every input is prefilled and can be changed — write the story behind each number."
    )
    dcf_cols = st.columns([1, 1, 3])
    dcf_ticker = dcf_cols[0].text_input("Ticker", value="MSFT", key="dcf_ticker").strip().upper()
    dcf_cols[1].markdown("&nbsp;")
    load_clicked = dcf_cols[1].button("Load company", type="primary", key="dcf_load")
    dcf_cols[2].caption(
        "Uses the Valuation tab's last result for the same ticker (with its beta, lease and spread choices); "
        "otherwise runs it with default settings."
    )
    if load_clicked and dcf_ticker:
        with st.spinner(f"Building {dcf_ticker}'s base year..."):
            try:
                w = st.session_state.get("val_result")
                if w is None or w.ticker != dcf_ticker:
                    w = valuation.build_wacc(dcf_ticker)
                comp = st.session_state.get("val_industry_cmp")
                if comp is None or comp.ticker != dcf_ticker:
                    comp = None
                    if w.industry:
                        try:
                            comp = damodaran_industry.build_industry_comparison(
                                dcf_ticker, industry=w.industry, wacc=w, industry_source=w.industry_source)
                        except damodaran_industry.IndustryDataError:
                            comp = None
                st.session_state.dcf_w, st.session_state.dcf_comp = w, comp
                st.session_state.dcf_consensus, st.session_state.dcf_consensus_error = None, None
                try:
                    st.session_state.dcf_consensus = consensus.fmp_consensus(dcf_ticker)
                except (consensus.ConsensusError, sec_edgar.SecEdgarError) as e:
                    st.session_state.dcf_consensus_error = str(e)
                st.session_state.dcf_use_consensus = st.session_state.dcf_consensus is not None
                _reload_dcf_defaults()
            except (valuation.ValuationError, sec_edgar.SecEdgarError, fred_data.FredError, dcf.DcfError) as e:
                st.error(str(e))

    if st.session_state.get("dcf_base") is not None and st.session_state.get("dcf_w") is not None:
        _consensus_panel()

    base = st.session_state.get("dcf_base")
    if base is not None:
        st.markdown(f"#### {base.ticker}: inputs")
        st.caption(
            f"Base year (TTM): revenue ${base.revenue / 1e6:,.0f}M, EBIT ${base.ebit / 1e6:,.0f}M "
            f"({base.ebit / base.revenue:.2%} margin). Rates in %. The source of each default is in the table below."
        )
        overrides = {}
        for group in DCF_STORY_GROUPS + ["Taxes", "Stable growth"]:
            keys = [k for k, (g, _, _) in dcf.INPUT_LABELS.items() if g == group]
            if not keys:
                continue
            st.markdown(f"**{group}**")
            cols = st.columns(len(keys) + (1 if group in DCF_STORY_GROUPS else 0))
            for col, key in zip(cols, keys):
                _, label, fmt = dcf.INPUT_LABELS[key]
                if fmt == "year":
                    overrides[key] = col.number_input(label, min_value=1, max_value=10, step=1, key=f"dcf_{key}")
                elif fmt == "rate":
                    overrides[key] = col.number_input(f"{label} (%)", step=0.1, format="%.2f", key=f"dcf_{key}") / 100
                else:
                    overrides[key] = col.number_input(label, min_value=0.01, step=0.05, format="%.2f",
                                                      key=f"dcf_{key}")
            if group in DCF_STORY_GROUPS:
                cols[-1].text_area(f"{group} story", key=f"dcf_story_{group}", height=68,
                                   placeholder="Why this number? (goes into the Excel export)")
        st.markdown("**From operating assets to value per share**")
        cols = st.columns(len(DCF_MONEY_FIELDS) + 1)
        for col, (key, label) in zip(cols, DCF_MONEY_FIELDS):
            overrides[key] = col.number_input(label, step=100.0, format="%.0f", key=f"dcf_{key}") * 1e6
        overrides["shares"] = cols[-1].number_input("Shares (millions)", min_value=0.001, step=1.0, format="%.1f",
                                                    key="dcf_shares") * 1e6
        overrides["stories"] = {g: st.session_state.get(f"dcf_story_{g}", "") for g in DCF_STORY_GROUPS}
        inputs = base.with_overrides(**overrides)
        changed = {k for k in overrides if k != "stories"
                   and abs(overrides[k] - getattr(base, k)) > 1e-6 * max(1.0, abs(getattr(base, k)))}
        if changed:
            inputs.sources = {**base.sources, **{k: "your override" for k in changed}}

        try:
            res = dcf.run_dcf(inputs)
        except dcf.DcfError as e:
            st.error(str(e))
            res = None
        if res is not None:
            st.markdown(f"#### {base.ticker}: value")
            m = st.columns(4)
            m[0].metric("Estimated value per share", f"${res.value_per_share:,.2f}")
            m[1].metric("Price (Finviz)", "—" if not res.price else f"${res.price:,.2f}")
            m[2].metric("Value / price − 1", "—" if res.upside is None else f"{res.upside:+.1%}",
                        help="Positive = undervalued on these assumptions")
            m[3].metric("Value of operating assets", f"${res.value_of_operating_assets / 1e9:,.1f}B")
            for note in res.notes:
                st.warning(note)

            st.markdown("##### Year by year ($ millions)")
            table = res.table.copy().astype(object)
            for row in table.index:
                table.loc[row] = [_fmt_dcf_cell(row, v) for v in res.table.loc[row]]
            st.dataframe(table, use_container_width=True, height=36 * (len(table) + 1) + 4)

            b1, b2 = st.columns([1, 1])
            with b1:
                st.markdown("##### Valuation bridge")
                bridge = res.bridge()
                shown = bridge.copy()
                shown["Value"] = [
                    "—" if v is None or pd.isnull(v)
                    else f"{v:.2%}" if item in ("Probability of failure", "Value / price - 1")
                    else f"${v:,.2f}" if item in ("Estimated value per share", "Price")
                    else f"{v / 1e6:,.1f}M" if item == "Shares outstanding"
                    else ("−" if v < -0.5e6 else "") + f"${abs(v) / 1e6:,.0f}M"
                    for item, v in zip(bridge["Item"], bridge["Value"])
                ]
                st.dataframe(shown, use_container_width=True, hide_index=True)
            with b2:
                st.markdown("##### Base year and comparison")
                frame = dcf.inputs_frame(inputs)
                cmp_shown = frame[["Driver", "Input"]].copy()
                for col in ["Value", "Company today", "Industry", "Total market"]:
                    cmp_shown[col] = [
                        "" if v is None or pd.isnull(v) else f"{v:.0f}" if k == "year"
                        else f"{v:.2f}x" if k == "multiple" else f"{v:.2%}"
                        for k, v in zip(frame["Format"], frame[col])
                    ]
                cmp_shown["Source"] = frame["Source"]
                st.dataframe(cmp_shown, use_container_width=True, hide_index=True)

            dl = st.columns(2)
            dl[0].download_button(
                label="Export DCF to Excel (live formulas)",
                data=excel_export.build_dcf_workbook(
                    res, st.session_state.get("dcf_consensus") if st.session_state.get("dcf_use_consensus") else None),
                file_name=f"dcf_{base.ticker}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
            )
            csv = pd.concat([res.table, res.bridge().set_index("Item")[["Value"]]], axis=0)
            dl[1].download_button(
                label="Export DCF to CSV",
                data=csv.to_csv().encode("utf-8"),
                file_name=f"dcf_{base.ticker}.csv",
                mime="text/csv",
            )
