"""A reproducible demo account: a year of rules-based trades on real (or synthetic) prices."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .ledger import Ledger, TradeError
from .orders import check_orders

UNIVERSE = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "JPM", "XOM", "COST", "LLY", "AVGO", "V"]


def build_demo(ledger: Ledger, prices, account: str = "demo", days: int = 365, seed: int = 7) -> dict:
    """Create ``account`` with deposits, ~40 trades, a filled limit order and open orders.

    Rules: every two weeks, buy the strongest name by 3-month return that isn't held, with ~15% of
    equity (max 7 holdings, 8% cash reserve); take profit at +30%, cut losses at -12%.
    Simple, transparent, and good for showing every feature. Whether it beats SPY is up to the market.
    """
    if account in ledger.accounts():
        ledger.delete_account(account)
    end = pd.Timestamp.now().normalize()
    start = end - pd.Timedelta(days=days)
    hist = prices.closes(UNIVERSE, start - pd.Timedelta(days=120))
    momentum = hist / hist.shift(63) - 1
    closes = hist.loc[start:]
    if closes.empty:
        raise TradeError("no price data for the demo (try --offline)")
    closes = closes.dropna(axis=1, how="all").ffill()
    momentum = momentum.reindex(columns=closes.columns)
    first = closes.index[0]
    ledger.create_account(account, 100_000, fee=1.0, created=first.strftime("%Y-%m-%d"))
    rng = np.random.default_rng(seed)
    held: dict[str, float] = {}
    entry: dict[str, float] = {}
    for i, day in enumerate(closes.index):
        row, ds = closes.loc[day], day.strftime("%Y-%m-%d")
        if i == len(closes) // 2:
            ledger.cash_flow(account, 10_000, "monthly savings", ts=ds)
        if i == int(len(closes) * 0.8):
            ledger.cash_flow(account, -min(5_000.0, round(ledger.cash(account), 2)), "holiday", ts=ds)
        for tk in list(held):
            ch = row[tk] / entry[tk] - 1
            if ch >= 0.30 or ch <= -0.12:
                ledger.trade(account, "SELL", tk, held.pop(tk), round(row[tk], 2),
                             "take profit" if ch > 0 else "stop loss", ts=ds)
        if i % 10 == 0 and len(held) < 7 and i < len(closes) - 5:
            mom = momentum.loc[day].drop(list(held), errors="ignore").dropna()
            if mom.empty:
                continue
            # strongest name, with a little noise so ties and near-ties don't always go the same way
            tk = str((mom + rng.normal(0, 0.02, len(mom))).idxmax())
            cash = ledger.cash(account)
            equity = cash + sum(q * row[t] for t, q in held.items())
            qty = int(min(0.15 * equity, cash - 0.08 * equity) // row[tk])
            if qty > 0:
                ledger.trade(account, "BUY", tk, qty, round(row[tk], 2), "rotation buy", ts=ds)
                held[tk], entry[tk] = qty, row[tk]
    # a limit order placed two months ago that the order engine fills from daily bars
    mid = closes.index[-42]
    target = next((t for t in closes.columns if t not in held), closes.columns[0])
    ledger.place_order(account, "BUY", target, 10, "limit", round(closes.loc[mid, target] * 0.99, 2),
                       note="buy the dip", created=mid.strftime("%Y-%m-%d"))
    check_orders(ledger, account, prices)
    # open orders for the dashboard
    last = closes.iloc[-1]
    if held:
        tk = max(held, key=lambda t: held[t] * last[t])
        ledger.place_order(account, "SELL", tk, held[tk], "stop", round(last[tk] * 0.92, 2), note="protective stop")
    spare = next((t for t in closes.columns if t not in held and t != target), None)
    if spare:
        ledger.place_order(account, "BUY", spare, 5, "limit", round(last[spare] * 0.95, 2), note="add on pullback")
    ledger.watch(account, ["SPY", "QQQ", "TLT", "GLD", "BTC-USD"])
    return {"trades": len(ledger.trades(account)), "start": first}
