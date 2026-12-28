# Financial Terminal

A small Python + Streamlit app that pulls real financial statement data
(Balance Sheet, Income Statement, Cash Flow Statement) straight from
**SEC EDGAR** -- the SEC's free, public, no-API-key-required data feed
-- and lets you view and export it as CSV.

If you're following along as a Python beginner, start with
**[SETUP_GUIDE.md](SETUP_GUIDE.md)** instead of this file -- it walks
through installing everything, running this app for the first time, and
getting it onto GitHub, step by step.

## What's here

```
financial-terminal/
├── app.py              <- the Streamlit GUI: Single Company, Comparables, Valuation tabs
├── sec_edgar.py         <- the data layer: talks to SEC, builds tables
├── fred_data.py          <- risk-free rate + credit spreads from FRED (no key needed)
├── valuation.py          <- cost of debt, cost of equity, WACC (Valuation tab)
├── beta.py               <- company beta: our regression on Yahoo Finance prices
├── excel_export.py       <- Valuation tab as an Excel workbook of live formulas
├── damodaran_industry.py <- Damodaran industry averages, bottom-up beta, comparison
├── dcf.py               <- Damodaran FCFF valuation (the DCF tab)
├── consensus.py         <- analyst consensus (FMP, manual entry, Finviz)
├── damodaran_snapshot.py <- offline fallback copies of Damodaran's tables
├── config.py             <- reads your contact info from .env
├── tests/
│   └── test_sec_edgar.py  <- offline tests for the tricky parsing logic
├── requirements.txt      <- the Python packages this project needs
├── .env.example           <- template for your local contact info
└── .gitignore
```

**Why split `app.py` and `sec_edgar.py`?** This is a habit worth
building early: keep "get the data" separate from "show the data."
`sec_edgar.py` doesn't know Streamlit exists. That means you can test it
on its own (`python sec_edgar.py META` or the pytest suite), and if you
ever want a different GUI, a command-line report, or a script that
emails you a daily update, you'd write a new thin file on top of the
same `sec_edgar.py` -- no data logic to redo.

## Running it

```bash
streamlit run app.py
```

Then open the local URL it prints (usually `http://localhost:8501`).
Enter a ticker (try `META`, `AAPL`, or `MSFT`), pick a statement, and
click **Fetch data**.

## How the data actually works

- SEC EDGAR assigns every public company a **CIK** (Central Index Key).
  `sec_edgar.get_cik_for_ticker("META")` looks that up from SEC's own
  ticker list.
- SEC's **company facts API** returns every number a company has ever
  reported, tagged with a standardized accounting concept from the
  **US-GAAP XBRL taxonomy** -- e.g. `Assets`, `NetIncomeLoss`,
  `Revenues`. That's what makes this work identically for any ticker.
- `sec_edgar.STATEMENTS` maps each statement's line items to their
  US-GAAP tag(s) (with fallback tags, since not every company tags
  things identically) and builds a table of the most recent quarters.
- Responses are cached on disk in `.cache/` for 12 hours, both to keep
  the app snappy and to be a polite, low-volume user of a free public
  service.

## Extending it

Adding a new line item to an existing statement, or a whole new one, is
just editing the `STATEMENTS` dictionary near the top of `sec_edgar.py`
-- no other code changes needed. For example, to add "Inventory" to the
balance sheet:

```python
LineItem("Inventory", ["InventoryNet"], "instant"),
```

Good next steps once the basics feel comfortable: annual (10-K) vs.
quarterly (10-Q) toggle, comparing two companies side by side, or a
simple line chart of a metric over time (Streamlit's `st.line_chart`
takes a DataFrame directly).

SCREENSHOT (v1.4)
<img width="3786" height="1797" alt="V1 4" src="https://github.com/user-attachments/assets/6e0eabf5-97b0-4e50-9747-2c0666307eaa" />
<img width="2240" height="2400" alt="valuation_eva" src="https://github.com/user-attachments/assets/800efc47-29f0-41a5-b0f8-1fa143843476" />



