"""Performance analytics: closed round trips, daily equity rebuilt from the ledger, and a benchmark."""
from __future__ import annotations

from collections import defaultdict, deque

import numpy as np
import pandas as pd

from .ledger import Ledger
from .quotes import BENCHMARK


def _day(ts: str) -> pd.Timestamp:
    return pd.Timestamp(ts).tz_convert(None).normalize()


# ---------------------------------------------------------------- round trips
def round_trips(trades) -> pd.DataFrame:
    """Match sells to buys FIFO. One row per closed lot (or part of a lot)."""
    lots: dict[str, deque] = defaultdict(deque)
    rows = []
    for t in trades:
        q, px, tk = t["qty"], t["price"], t["ticker"]
        if t["side"] == "BUY":
            lots[tk].append([q, px + t["fee"] / q, t["ts"]])
            continue
        exit_px, left = px - t["fee"] / q, q
        while left > 1e-12 and lots[tk]:
            lot = lots[tk][0]
            take = min(left, lot[0])
            rows.append({"ticker": tk, "opened": _day(lot[2]), "closed": _day(t["ts"]), "qty": take,
                         "entry": lot[1], "exit": exit_px, "pnl": take * (exit_px - lot[1]),
                         "return": exit_px / lot[1] - 1})
            lot[0] -= take
            left -= take
            if lot[0] <= 1e-12:
                lots[tk].popleft()
    df = pd.DataFrame(rows, columns=["ticker", "opened", "closed", "qty", "entry", "exit", "pnl", "return"])
    df["days"] = (df["closed"] - df["opened"]).dt.days
    return df


def trade_stats(rt: pd.DataFrame) -> dict:
    """Win rate, profit factor, expectancy... over closed round trips, merged per sell."""
    if rt.empty:
        return {"trades": 0}
    # a sell that closes several lots is one decision: aggregate per (ticker, closed, exit)
    g = rt.groupby(["ticker", "closed", "exit"], as_index=False).agg(
        pnl=("pnl", "sum"), cost=("entry", lambda s: float((s * rt.loc[s.index, "qty"]).sum())),
        days=("days", "mean"))
    g["return"] = g["pnl"] / g["cost"]
    wins, losses = g[g["pnl"] > 0], g[g["pnl"] <= 0]
    gross_win, gross_loss = wins["pnl"].sum(), -losses["pnl"].sum()
    return {
        "trades": len(g), "wins": len(wins), "losses": len(losses), "win_rate": len(wins) / len(g),
        "avg_win": wins["pnl"].mean() if len(wins) else 0.0, "avg_loss": losses["pnl"].mean() if len(losses) else 0.0,
        "avg_win_pct": wins["return"].mean() if len(wins) else 0.0,
        "avg_loss_pct": losses["return"].mean() if len(losses) else 0.0,
        "profit_factor": gross_win / gross_loss if gross_loss > 0 else np.inf,
        "expectancy": g["pnl"].mean(), "total": g["pnl"].sum(),
        "best": g.loc[g["pnl"].idxmax()].to_dict(), "worst": g.loc[g["pnl"].idxmin()].to_dict(),
        "avg_days_winners": wins["days"].mean() if len(wins) else np.nan,
        "avg_days_losers": losses["days"].mean() if len(losses) else np.nan,
        "by_ticker": g.groupby("ticker")["pnl"].agg(["sum", "count"]).sort_values("sum", ascending=False),
    }


# ---------------------------------------------------------------- equity history
def equity_history(ledger: Ledger, account: str, prices, end: pd.Timestamp | None = None) -> pd.DataFrame:
    """Rebuild daily equity from trades, cash flows and historical closes (no snapshots needed).

    Columns: equity, cash, invested, flow (external cash in/out that day), bench (same flows put into SPY).
    """
    acct = ledger.account(account)
    trades, flows = ledger.trades(account), ledger.cash_flows(account)
    start = min([_day(acct["created"])] + [_day(t["ts"]) for t in trades] + [_day(f["ts"]) for f in flows])
    tickers = sorted({t["ticker"] for t in trades})
    closes = prices.closes(tickers + [BENCHMARK], start)
    end = (end or pd.Timestamp.now()).normalize()
    idx = pd.bdate_range(start, end)
    if not closes.empty:
        idx = idx.union(closes.index[(closes.index >= start) & (closes.index <= end)])
    closes = closes.reindex(closes.index.union(idx)).sort_index().ffill().reindex(idx)

    qty = pd.DataFrame(0.0, index=idx, columns=tickers)
    cash = pd.Series(0.0, index=idx)
    flow = pd.Series(0.0, index=idx)
    cash.iloc[0] += acct["starting_cash"]
    flow.iloc[0] += acct["starting_cash"]
    last_px: dict[str, float] = {}

    def at(ts):
        d = _day(ts)
        pos = idx.searchsorted(d)
        return idx[min(pos, len(idx) - 1)]

    for t in trades:
        d = at(t["ts"])
        sign = 1 if t["side"] == "BUY" else -1
        qty.loc[d, t["ticker"]] += sign * t["qty"]
        cash[d] -= sign * t["qty"] * t["price"] + t["fee"]
        last_px[t["ticker"]] = t["price"]
    for f in flows:
        d = at(f["ts"])
        cash[d] += f["amount"]
        flow[d] += f["amount"]
    qty, cash = qty.cumsum(), cash.cumsum()

    # value holdings at the close; before the first close (or with no data) use the trade price
    px = closes.reindex(columns=tickers) if tickers else pd.DataFrame(index=idx)
    for t in tickers:
        if px[t].isna().all():
            px[t] = last_px[t]
        px[t] = px[t].bfill()
    invested = (qty * px).sum(axis=1) if tickers else pd.Series(0.0, index=idx)
    out = pd.DataFrame({"equity": cash + invested, "cash": cash, "invested": invested, "flow": flow})

    # benchmark: every external dollar goes into SPY on the same day, withdrawals sell SPY
    if BENCHMARK in closes and closes[BENCHMARK].notna().any():
        spy = closes[BENCHMARK].bfill()
        units = (flow / spy).cumsum()
        out["bench"] = units * spy
    return out


def twr_index(eq: pd.DataFrame, col: str = "equity") -> pd.Series:
    """Time-weighted growth of $1: deposits and withdrawals don't count as performance."""
    v, f = eq[col], eq["flow"]
    prev = v.shift(1)
    r = ((v - f) / prev - 1).where(prev > 0, 0.0)
    r.iloc[0] = 0.0
    return (1 + r.fillna(0)).cumprod()


def metrics(index: pd.Series) -> dict:
    r = index.pct_change().dropna()
    years = max((index.index[-1] - index.index[0]).days / 365.25, 1e-9)
    total = index.iloc[-1] / index.iloc[0] - 1
    dd = index / index.cummax() - 1
    vol = r.std() * np.sqrt(252) if len(r) > 2 else np.nan
    return {"total": total, "cagr": (1 + total) ** (1 / years) - 1 if years >= 0.95 else np.nan,
            "vol": vol, "sharpe": (r.mean() * 252) / vol if vol and vol > 0 else np.nan,
            "max_dd": dd.min(), "best_day": r.max() if len(r) else np.nan, "worst_day": r.min() if len(r) else np.nan,
            "days": len(index)}


def performance(eq: pd.DataFrame) -> dict:
    mine = twr_index(eq)
    out = {"mine": metrics(mine), "index": mine}
    if "bench" in eq:
        bench = twr_index(eq, "bench")
        out["bench"] = metrics(bench)
        out["bench_index"] = bench
        a, b = mine.pct_change().dropna(), bench.pct_change().dropna()
        if len(a) > 10 and b.var() > 0:
            beta = a.cov(b) / b.var()
            out["beta"] = beta
            out["corr"] = a.corr(b)
            out["alpha"] = (a.mean() - beta * b.mean()) * 252
            active = a - b
            out["info_ratio"] = active.mean() / active.std() * np.sqrt(252) if active.std() > 0 else np.nan
    return out


def monthly_returns(index: pd.Series) -> pd.DataFrame:
    m = index.resample("ME").last()
    m = pd.concat([index.iloc[:1], m]).pct_change().dropna()
    m = m[~m.index.duplicated(keep="last")]
    t = pd.DataFrame({"year": m.index.year, "month": m.index.month, "r": m.values})
    return t.pivot_table(index="year", columns="month", values="r")
