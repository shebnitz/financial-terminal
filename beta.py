"""
beta.py
=======

Tier 6e: our own company-specific beta, a regression of the stock's returns
on the market's, so the Valuation tab doesn't depend on a third party's
undisclosed beta methodology (Finviz's number is kept as a cross-check).

    beta = cov(stock returns, market returns) / var(market returns)

Choices, and why:

* **Prices: Yahoo Finance's chart endpoint** (query1.finance.yahoo.com) --
  free, no key, ten years of daily history in one request. Like Finviz it's
  unofficial (no sanctioned API), so it's cached on disk for 12 hours and
  used sparingly. Yahoo refuses requests' default User-Agent (HTTP 429,
  verified 2026-12-27), so this module sends a generic browser-style one
  with no personal details.
* **Total returns on both sides.** The stock's *adjusted* close (dividends
  and splits folded in) against the S&P 500 Total Return index (^SP500TR),
  so dividends count the same on both sides. ^GSPC (price only) is the
  fallback if the TR index can't be fetched.
* **Window and frequency are the user's call.** Default 5 years of monthly
  returns -- the convention behind the betas Yahoo and Finviz show, so the
  raw number lines up with what the owner sees elsewhere. 2 years weekly is
  Bloomberg's default; daily is offered but is the noisiest.
* **Blume adjustment:** adjusted beta = 0.67 x raw + 0.33 x 1.0 (Bloomberg's
  "Adj Beta"). Betas drift toward 1 over time; this shrinks extremes
  (KO 0.26 -> 0.51, NVDA 2.32 -> 1.88) while staying company-specific.
* **Honesty about precision:** every estimate carries R-squared, the
  standard error and a 95% range. A low-R-squared beta (KO's is ~0.06) is
  barely determined by the data, and the Valuation tab says so.

Like sec_edgar.py and fred_data.py, this file knows nothing about Streamlit.

Try it:  python beta.py KO T MSFT
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import requests

import config


class BetaError(Exception):
    """A plain-English problem fetching prices or estimating a beta."""


YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
# Yahoo answers python-requests' default agent with HTTP 429; a generic
# browser-style agent works. No personal details, per CLAUDE.md section 8.
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; financial-terminal/1.0)"}
_HISTORY_RANGE = "10y"  # one request covers every window offered (max 5y)
_CACHE_TTL_SECONDS = config.CACHE_TTL_SECONDS
_MAX_HTTP_ATTEMPTS = 3
_BACKOFF_BASE_SECONDS = 2.0

MARKET_INDEX = ("^SP500TR", "S&P 500 Total Return")
FALLBACK_INDEX = ("^GSPC", "S&P 500 (price)")

# Resampling rules: the last price of each period. "ME" = month end.
FREQUENCIES = {"daily": None, "weekly": "W-FRI", "monthly": "ME"}
WINDOW_YEARS = (1, 2, 3, 5)
DEFAULT_YEARS = 5
DEFAULT_FREQUENCY = "monthly"

BLUME_WEIGHT = 0.67  # adjusted = 0.67 x raw + 0.33 x 1.0
MIN_OBSERVATIONS = 20
LOW_R_SQUARED = 0.10


# ---------------------------------------------------------------------------
# Prices
# ---------------------------------------------------------------------------

def yahoo_symbol(ticker: str) -> str:
    """SEC/Finviz style -> Yahoo style: class shares use a dash (BRK.B -> BRK-B)."""
    return ticker.strip().upper().replace(".", "-")


def _cache_path(symbol: str) -> str:
    os.makedirs(config.CACHE_DIR, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", symbol)
    return os.path.join(config.CACHE_DIR, f"yahoo_{safe}.json")


def _get_chart_json(symbol: str) -> dict:
    """Ten years of daily prices for one symbol, cached on disk for 12 hours.
    Retries a network error or a 429/5xx with backoff; every failure that
    reaches the caller is a BetaError."""
    path = _cache_path(symbol)
    if os.path.exists(path) and (time.time() - os.path.getmtime(path)) < _CACHE_TTL_SECONDS:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    url = YAHOO_CHART_URL.format(symbol=symbol)
    params = {"range": _HISTORY_RANGE, "interval": "1d", "events": "div,split"}
    last_error = ""
    for attempt in range(_MAX_HTTP_ATTEMPTS):
        is_last_attempt = attempt == _MAX_HTTP_ATTEMPTS - 1
        try:
            resp = requests.get(url, params=params, headers=_HEADERS, timeout=30)
        except requests.exceptions.RequestException as e:
            last_error = str(e)
            if not is_last_attempt:
                time.sleep(_BACKOFF_BASE_SECONDS * (2**attempt))
                continue
            raise BetaError(
                f"Couldn't reach Yahoo Finance for {symbol} prices after {_MAX_HTTP_ATTEMPTS} attempts. "
                f"Last error: {last_error}."
            ) from e
        if resp.status_code == 404:
            raise BetaError(f"Yahoo Finance has no price history for '{symbol}'.")
        if resp.status_code == 429 or resp.status_code >= 500:
            last_error = f"HTTP {resp.status_code}"
            if not is_last_attempt:
                time.sleep(_BACKOFF_BASE_SECONDS * (2**attempt))
                continue
            raise BetaError(f"Yahoo Finance kept refusing the {symbol} price request ({last_error}); try again later.")
        if not resp.ok:
            raise BetaError(f"Yahoo Finance returned HTTP {resp.status_code} for {symbol}.")
        try:
            payload = resp.json()
        except ValueError as e:
            raise BetaError(f"Yahoo Finance sent something other than JSON for {symbol}.") from e
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        return payload
    raise BetaError(f"Couldn't fetch {symbol} prices from Yahoo Finance.")  # pragma: no cover


def parse_chart_json(payload: dict, symbol: str = "") -> pd.Series:
    """Yahoo chart JSON -> daily closing prices indexed by trading date.
    Uses the adjusted close (dividends and splits folded in) when present,
    else the plain close (indices have no adjusted close of their own)."""
    chart = (payload or {}).get("chart") or {}
    if chart.get("error"):
        desc = chart["error"].get("description") or chart["error"]
        raise BetaError(f"Yahoo Finance: {desc} ({symbol}).")
    results = chart.get("result") or []
    if not results or not results[0].get("timestamp"):
        raise BetaError(f"Yahoo Finance returned no prices for '{symbol}'.")
    r = results[0]
    indicators = r.get("indicators") or {}
    closes = None
    adj = indicators.get("adjclose") or []
    if adj and adj[0].get("adjclose"):
        closes = adj[0]["adjclose"]
    else:
        quote = indicators.get("quote") or []
        if quote and quote[0].get("close"):
            closes = quote[0]["close"]
    if closes is None:
        raise BetaError(f"Yahoo Finance returned no closing prices for '{symbol}'.")
    dates = pd.to_datetime(r["timestamp"], unit="s").normalize()
    prices = pd.Series(closes, index=dates, dtype="float64").dropna()
    prices = prices[~prices.index.duplicated(keep="last")].sort_index()
    if prices.empty:
        raise BetaError(f"Yahoo Finance returned no prices for '{symbol}'.")
    return prices


def get_price_history(symbol: str) -> pd.Series:
    return parse_chart_json(_get_chart_json(symbol), symbol)


def get_market_history() -> tuple[pd.Series, str, str]:
    """The market index's prices, with its symbol and label. Falls back to
    the price-only S&P 500 if the Total Return index can't be fetched."""
    try:
        return get_price_history(MARKET_INDEX[0]), MARKET_INDEX[0], MARKET_INDEX[1]
    except BetaError:
        return get_price_history(FALLBACK_INDEX[0]), FALLBACK_INDEX[0], FALLBACK_INDEX[1]


# ---------------------------------------------------------------------------
# Regression
# ---------------------------------------------------------------------------

def period_returns(stock: pd.Series, market: pd.Series, years: float, frequency: str) -> pd.DataFrame:
    """Aligned stock and market returns over the trailing `years`, at the
    chosen frequency. Columns: stock, market. Only dates both series trade
    on are used; each period's return runs from the last price of the
    previous period to the last price of this one."""
    if frequency not in FREQUENCIES:
        raise BetaError(f"Unknown return frequency '{frequency}' (choose {', '.join(FREQUENCIES)}).")
    prices = pd.concat([stock, market], axis=1, keys=["stock", "market"], sort=True).dropna()
    if prices.empty:
        raise BetaError("The stock and the market index have no trading dates in common.")
    end = prices.index[-1]
    start = end - pd.DateOffset(years=years)
    # Keep one period of slack before the window so its first return exists.
    prices = prices[prices.index >= start - pd.Timedelta(days=40)]
    rule = FREQUENCIES[frequency]
    if rule:
        prices = prices.resample(rule).last().dropna()
    returns = prices.pct_change().dropna()
    return returns[returns.index > start]


def blume_adjust(raw_beta: float) -> float:
    return BLUME_WEIGHT * raw_beta + (1 - BLUME_WEIGHT) * 1.0


def ols_beta(stock_returns: pd.Series, market_returns: pd.Series) -> dict:
    """Ordinary least squares of stock on market returns: beta (slope),
    alpha (intercept, per period), R-squared and beta's standard error."""
    x = np.asarray(market_returns, dtype="float64")
    y = np.asarray(stock_returns, dtype="float64")
    n = len(x)
    if n < 3:
        raise BetaError("Need at least 3 return observations for a regression.")
    x_dev = x - x.mean()
    sxx = float((x_dev**2).sum())
    if sxx == 0:
        raise BetaError("The market returns don't vary, so beta is undefined.")
    beta = float((x_dev * (y - y.mean())).sum() / sxx)
    alpha = float(y.mean() - beta * x.mean())
    resid = y - (alpha + beta * x)
    ss_res = float((resid**2).sum())
    ss_tot = float(((y - y.mean()) ** 2).sum())
    r_squared = 1 - ss_res / ss_tot if ss_tot > 0 else 0.0
    std_error = math.sqrt(ss_res / (n - 2) / sxx)
    return {"beta": beta, "alpha": alpha, "r_squared": r_squared, "std_error": std_error, "n": n}


@dataclass
class BetaEstimate:
    ticker: str
    index_symbol: str
    index_label: str
    years: float
    frequency: str
    start: str  # first return period in the window, YYYY-MM-DD
    end: str
    observations: int
    raw_beta: float
    adjusted_beta: float
    alpha: float  # per period
    r_squared: float
    std_error: float
    # The aligned period returns the regression ran on (columns: stock,
    # market) -- kept so the Excel export can rerun it with SLOPE/RSQ/LINEST.
    returns: pd.DataFrame | None = field(default=None, repr=False)

    @property
    def ci95(self) -> tuple[float, float]:
        """Approximate 95% range for the raw beta (+/- 1.96 standard errors)."""
        return self.raw_beta - 1.96 * self.std_error, self.raw_beta + 1.96 * self.std_error

    @property
    def window_label(self) -> str:
        return f"{self.years:g}Y {self.frequency}"

    @property
    def is_weak(self) -> bool:
        return self.r_squared < LOW_R_SQUARED


def estimate_from_prices(
    ticker: str,
    stock: pd.Series,
    market: pd.Series,
    years: float = DEFAULT_YEARS,
    frequency: str = DEFAULT_FREQUENCY,
    index_symbol: str = MARKET_INDEX[0],
    index_label: str = MARKET_INDEX[1],
) -> BetaEstimate:
    """The regression on prices already in hand -- the offline-testable core."""
    returns = period_returns(stock, market, years, frequency)
    if len(returns) < MIN_OBSERVATIONS:
        raise BetaError(
            f"{ticker}: only {len(returns)} {frequency} returns in the last {years:g} years "
            f"(need {MIN_OBSERVATIONS}); try a longer window or a higher frequency."
        )
    fit = ols_beta(returns["stock"], returns["market"])
    return BetaEstimate(
        ticker=ticker,
        index_symbol=index_symbol,
        index_label=index_label,
        years=years,
        frequency=frequency,
        start=returns.index[0].strftime("%Y-%m-%d"),
        end=returns.index[-1].strftime("%Y-%m-%d"),
        observations=fit["n"],
        raw_beta=fit["beta"],
        adjusted_beta=blume_adjust(fit["beta"]),
        alpha=fit["alpha"],
        r_squared=fit["r_squared"],
        std_error=fit["std_error"],
        returns=returns,
    )


def estimate_beta(ticker: str, years: float = DEFAULT_YEARS, frequency: str = DEFAULT_FREQUENCY) -> BetaEstimate:
    """Fetch prices and regress one ticker against the S&P 500 (Total Return)."""
    ticker = ticker.strip().upper()
    stock = get_price_history(yahoo_symbol(ticker))
    market, symbol, label = get_market_history()
    return estimate_from_prices(ticker, stock, market, years, frequency, symbol, label)


if __name__ == "__main__":
    for t in sys.argv[1:] or ["MSFT"]:
        for yrs, freq in [(5, "monthly"), (2, "weekly")]:
            try:
                b = estimate_beta(t, yrs, freq)
            except BetaError as e:
                print(f"{t}: {e}")
                continue
            lo, hi = b.ci95
            print(
                f"{t:6} {b.window_label:10} raw {b.raw_beta:5.2f}  adjusted {b.adjusted_beta:5.2f}  "
                f"R2 {b.r_squared:4.2f}  95% {lo:5.2f}..{hi:5.2f}  n={b.observations}  vs {b.index_label}"
            )
