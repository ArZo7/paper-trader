"""Pending limit/stop orders, filled against daily bars the way a broker would.

* buy limit   fills when the low trades at or below the limit; at the open if it gapped below
* sell limit  fills when the high reaches the limit; at the open if it gapped above
* buy stop    triggers when the high reaches the stop; at the open if it gapped above
* sell stop   triggers when the low reaches the stop; at the open if it gapped below (slippage!)

Orders are only checked against bars *after* the day they were placed.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .ledger import Ledger, TradeError


@dataclass
class Fill:
    order_id: int
    ticker: str
    side: str
    qty: float
    price: float
    day: pd.Timestamp
    trade_id: int | None = None
    error: str | None = None


def fill_price(side: str, type_: str, trigger: float, bar) -> float | None:
    o, h, lo = float(bar["Open"]), float(bar["High"]), float(bar["Low"])
    if (side, type_) == ("BUY", "limit"):
        return o if o <= trigger else (trigger if lo <= trigger else None)
    if (side, type_) == ("SELL", "limit"):
        return o if o >= trigger else (trigger if h >= trigger else None)
    if (side, type_) == ("BUY", "stop"):
        return o if o >= trigger else (trigger if h >= trigger else None)
    if (side, type_) == ("SELL", "stop"):
        return o if o <= trigger else (trigger if lo <= trigger else None)
    raise ValueError(f"unknown order {side} {type_}")


def check_orders(ledger: Ledger, account: str, prices, today: pd.Timestamp | None = None) -> list[Fill]:
    """Fill or expire every open order. Returns the fills (including ones that were rejected)."""
    open_orders = ledger.orders(account)
    if not open_orders:
        return []
    start = min(pd.Timestamp(o["created"]).tz_convert(None).normalize() for o in open_orders)
    bars = prices.ohlc({o["ticker"] for o in open_orders}, start)
    today = (today or pd.Timestamp.now()).normalize()
    fills = []
    for o in open_orders:
        placed = pd.Timestamp(o["created"]).tz_convert(None).normalize()
        expires = pd.Timestamp(o["expires"]).tz_convert(None).normalize() if o["expires"] else None
        df = bars.get(o["ticker"])
        hit = None
        if df is not None:
            window = df[(df.index > placed) & ((df.index <= expires) if expires is not None else True)]
            for day, bar in window.iterrows():
                px = fill_price(o["side"], o["type"], o["trigger"], bar)
                if px is not None:
                    hit = (day, round(px, 4))
                    break
        if hit:
            day, px = hit
            f = Fill(o["id"], o["ticker"], o["side"], o["qty"], px, day)
            try:
                f.trade_id = ledger.trade(account, o["side"], o["ticker"], o["qty"], px,
                                          note=f"{o['type']} order #{o['id']}", ts=day.strftime("%Y-%m-%d"))
                ledger.set_order_status(o["id"], "filled", f.trade_id)
            except TradeError as e:
                f.error = str(e)
                ledger.set_order_status(o["id"], "rejected")
            fills.append(f)
        elif expires is not None and expires < today:
            ledger.set_order_status(o["id"], "expired")
    return fills
