"""Prices: live quotes, daily history (cached) and a synthetic offline source.

Everything that needs prices goes through :class:`Prices`, so tests and ``--offline`` runs can swap the
source without touching the network.
"""
from __future__ import annotations

import hashlib
import os
import zlib
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

CACHE = Path(os.environ.get("PAPER_TRADER_CACHE", Path.home() / ".cache" / "paper-trader"))
BENCHMARK = "SPY"


def last_prices(tickers: list[str]) -> dict[str, float]:
    """Latest price per ticker. Tickers without data are left out."""
    if not tickers:
        return {}
    try:
        import yfinance as yf
    except ImportError:
        return {}
    out = {}
    try:
        data = yf.download(sorted(set(tickers)), period="5d", auto_adjust=False, progress=False)
    except Exception:  # network problems shouldn't crash the CLI
        return {}
    if data.empty:
        return {}
    close = data["Close"]
    if hasattr(close, "columns"):
        for t in close.columns:
            s = close[t].dropna()
            if len(s):
                out[str(t)] = float(s.iloc[-1])
    else:
        s = close.dropna()
        if len(s):
            out[tickers[0].upper()] = float(s.iloc[-1])
    return out


def day_change(tickers: list[str]) -> dict[str, tuple[float, float]]:
    """(last price, % change vs previous close) for a watchlist."""
    try:
        import yfinance as yf

        data = yf.download(sorted(set(tickers)), period="5d", progress=False)["Close"]
    except Exception:
        return {}
    if not hasattr(data, "columns"):
        data = data.to_frame(tickers[0].upper())
    out = {}
    for t in data.columns:
        s = data[t].dropna()
        if len(s) >= 2:
            out[str(t)] = (float(s.iloc[-1]), float(s.iloc[-1] / s.iloc[-2] - 1))
    return out


def _download_ohlc(tickers: list[str], start: date) -> dict[str, pd.DataFrame]:
    """Daily OHLC (split/dividend adjusted closes are *not* used: fills happen at traded prices)."""
    key = hashlib.sha1(f"{sorted(tickers)}{start}{date.today()}".encode()).hexdigest()[:16]
    path = CACHE / f"ohlc_{key}.pkl"
    if path.exists():
        return pd.read_pickle(path)
    import yfinance as yf

    raw = yf.download(sorted(set(tickers)), start=str(start - timedelta(days=7)), auto_adjust=False,
                      progress=False, group_by="ticker")
    out = {}
    for t in tickers:
        try:
            df = raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw
        except KeyError:
            continue
        df = df[["Open", "High", "Low", "Close"]].dropna()
        if len(df):
            df.index = pd.DatetimeIndex(df.index).tz_localize(None)
            out[t] = df
    try:
        CACHE.mkdir(parents=True, exist_ok=True)
        pd.to_pickle(out, path)
    except OSError:
        pass
    return out


def synthetic_ohlc(tickers: list[str], start: date, end: date | None = None) -> dict[str, pd.DataFrame]:
    """Deterministic made-up daily bars per ticker (same ticker -> same path), for offline use and tests."""
    # anchored to a fixed calendar so the same day always gets the same bar, whatever the requested range
    days = pd.bdate_range("2015-01-01", pd.Timestamp(end or date.today()))
    market = np.random.default_rng(0).normal(0.10 / 252, 0.16 / np.sqrt(252), len(days))
    out = {}
    for t in tickers:
        rng = np.random.default_rng(zlib.crc32(t.encode()))
        if t == BENCHMARK:
            r, vol = market - 0.16**2 / 504, 0.16
        else:
            beta, idio = rng.uniform(0.7, 1.5), rng.uniform(0.15, 0.35)
            vol = float(np.hypot(beta * 0.16, idio))
            alpha = rng.uniform(-0.08, 0.15) / 252
            r = alpha + beta * market + rng.normal(0, idio / np.sqrt(252), len(days)) - vol**2 / 504
        close = rng.uniform(40, 400) * np.exp(np.cumsum(r))
        gap = rng.normal(0, vol / np.sqrt(252) / 3, len(days))
        open_ = np.r_[close[0], close[:-1]] * np.exp(gap)
        span = np.abs(rng.normal(0, vol / np.sqrt(252) / 1.5, len(days)))
        high = np.maximum(open_, close) * np.exp(span)
        low = np.minimum(open_, close) * np.exp(-span)
        df = pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close}, index=days).round(2)
        out[t] = df.loc[pd.Timestamp(start) - pd.Timedelta(days=7):]
    return out


class Prices:
    """Price source. ``offline=True`` uses synthetic bars and never touches the network."""

    def __init__(self, offline: bool = False):
        self.offline = offline
        self._ohlc: dict[str, pd.DataFrame] = {}
        self._start: date | None = None

    def ohlc(self, tickers, start) -> dict[str, pd.DataFrame]:
        start = pd.Timestamp(start).date()
        tickers = sorted({t.upper() for t in tickers})
        missing = [t for t in tickers if t not in self._ohlc] if (self._start and start >= self._start) else tickers
        if missing:
            fetch = synthetic_ohlc if self.offline else _download_ohlc
            try:
                got = fetch(missing, start)
            except Exception:
                got = {}
            self._ohlc.update(got)
            self._start = min(start, self._start) if self._start else start
        return {t: self._ohlc[t] for t in tickers if t in self._ohlc}

    def closes(self, tickers, start) -> pd.DataFrame:
        data = self.ohlc(tickers, start)
        if not data:
            return pd.DataFrame()
        return pd.DataFrame({t: d["Close"] for t, d in data.items()}).sort_index()

    def last(self, tickers) -> dict[str, float]:
        if not tickers:
            return {}
        if self.offline:
            c = self.closes(tickers, date.today() - timedelta(days=10))
            return {t: float(c[t].dropna().iloc[-1]) for t in c.columns if c[t].notna().any()}
        return last_prices(list(tickers))
