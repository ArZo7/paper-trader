"""Live quotes via yfinance (optional dependency)."""
from __future__ import annotations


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
