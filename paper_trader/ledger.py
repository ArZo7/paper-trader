"""Accounts, trades and FIFO position accounting on top of SQLite."""
from __future__ import annotations

import os
import sqlite3
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    name TEXT PRIMARY KEY,
    starting_cash REAL NOT NULL,
    fee REAL NOT NULL DEFAULT 0,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account TEXT NOT NULL REFERENCES accounts(name),
    ts TEXT NOT NULL,
    ticker TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('BUY','SELL')),
    qty REAL NOT NULL CHECK (qty > 0),
    price REAL NOT NULL CHECK (price > 0),
    fee REAL NOT NULL DEFAULT 0,
    note TEXT
);
CREATE TABLE IF NOT EXISTS snapshots (
    account TEXT NOT NULL REFERENCES accounts(name),
    ts TEXT NOT NULL,
    equity REAL NOT NULL,
    cash REAL NOT NULL,
    PRIMARY KEY (account, ts)
);
CREATE TABLE IF NOT EXISTS watchlist (
    account TEXT NOT NULL REFERENCES accounts(name),
    ticker TEXT NOT NULL,
    PRIMARY KEY (account, ticker)
);
"""


def default_db() -> Path:
    return Path(os.environ.get("PAPER_TRADER_DB", Path.home() / ".paper_trader.db"))


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TradeError(Exception):
    pass


@dataclass
class Position:
    ticker: str
    qty: float
    avg_cost: float
    realized: float

    @property
    def cost_basis(self) -> float:
        return self.qty * self.avg_cost


class Ledger:
    def __init__(self, path: str | Path | None = None):
        self.path = str(path or default_db())
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # ----- accounts -----
    def create_account(self, name: str, cash: float, fee: float = 0.0):
        if cash <= 0:
            raise TradeError("starting cash must be positive")
        try:
            with self.db:
                self.db.execute("INSERT INTO accounts VALUES (?,?,?,?)", (name, cash, fee, now()))
        except sqlite3.IntegrityError:
            raise TradeError(f"account {name!r} already exists") from None

    def account(self, name: str) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM accounts WHERE name=?", (name,)).fetchone()
        if row is None:
            raise TradeError(f"no account {name!r}; create one with: paper-trader init --cash 100000")
        return row

    def accounts(self) -> list[str]:
        return [r["name"] for r in self.db.execute("SELECT name FROM accounts ORDER BY name")]

    # ----- trades -----
    def trades(self, name: str) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM trades WHERE account=? ORDER BY id", (name,)).fetchall()

    def cash(self, name: str) -> float:
        acct = self.account(name)
        row = self.db.execute(
            "SELECT COALESCE(SUM(CASE side WHEN 'BUY' THEN -(qty*price) ELSE qty*price END - fee), 0) "
            "FROM trades WHERE account=?", (name,)).fetchone()
        return acct["starting_cash"] + row[0]

    def positions(self, name: str) -> dict[str, Position]:
        """Replay trades with FIFO lots to get open quantity, average cost and realized P&L."""
        lots: dict[str, deque] = defaultdict(deque)
        realized: dict[str, float] = defaultdict(float)
        for t in self.trades(name):
            q, px, tk = t["qty"], t["price"], t["ticker"]
            if t["side"] == "BUY":
                lots[tk].append([q, px + t["fee"] / q])  # fee folded into cost
            else:
                proceeds_px = px - t["fee"] / q
                left = q
                while left > 1e-12:
                    lot = lots[tk][0]
                    take = min(left, lot[0])
                    realized[tk] += take * (proceeds_px - lot[1])
                    lot[0] -= take
                    left -= take
                    if lot[0] <= 1e-12:
                        lots[tk].popleft()
        out = {}
        for tk in set(lots) | set(realized):
            qty = sum(l[0] for l in lots[tk])
            cost = sum(l[0] * l[1] for l in lots[tk])
            out[tk] = Position(tk, qty, cost / qty if qty > 1e-12 else 0.0, realized[tk])
        return dict(sorted(out.items()))

    def trade(self, name: str, side: str, ticker: str, qty: float, price: float, note: str | None = None) -> int:
        side, ticker = side.upper(), ticker.upper()
        acct = self.account(name)
        if qty <= 0 or price <= 0:
            raise TradeError("quantity and price must be positive")
        fee = acct["fee"]
        if side == "BUY":
            need = qty * price + fee
            have = self.cash(name)
            if need > have + 1e-9:
                raise TradeError(f"not enough cash: need ${need:,.2f}, have ${have:,.2f}")
        elif side == "SELL":
            held = self.positions(name).get(ticker)
            if held is None or held.qty + 1e-9 < qty:
                raise TradeError(f"cannot sell {qty:g} {ticker}: you hold {held.qty if held else 0:g} (no shorting)")
        else:
            raise TradeError("side must be BUY or SELL")
        with self.db:
            cur = self.db.execute(
                "INSERT INTO trades (account, ts, ticker, side, qty, price, fee, note) VALUES (?,?,?,?,?,?,?,?)",
                (name, now(), ticker, side, qty, price, fee, note))
        return cur.lastrowid

    # ----- valuation -----
    def valuation(self, name: str, prices: dict[str, float]) -> dict:
        pos = {k: p for k, p in self.positions(name).items()}
        rows, mv_total, unreal_total = [], 0.0, 0.0
        for tk, p in pos.items():
            if p.qty <= 1e-12:
                continue
            px = prices.get(tk, p.avg_cost)
            mv = p.qty * px
            unreal = mv - p.cost_basis
            mv_total += mv
            unreal_total += unreal
            rows.append({"ticker": tk, "qty": p.qty, "avg_cost": p.avg_cost, "price": px, "value": mv,
                         "unrealized": unreal, "unrealized_pct": unreal / p.cost_basis if p.cost_basis else 0.0,
                         "priced": tk in prices})
        cash = self.cash(name)
        equity = cash + mv_total
        start = self.account(name)["starting_cash"]
        for r in rows:
            r["weight"] = r["value"] / equity if equity else 0.0
        return {"rows": rows, "cash": cash, "market_value": mv_total, "equity": equity,
                "unrealized": unreal_total, "realized": sum(p.realized for p in pos.values()),
                "total_return": equity / start - 1}

    def snapshot(self, name: str, equity: float, cash: float, ts: str | None = None):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO snapshots VALUES (?,?,?,?)", (name, ts or now(), equity, cash))

    def snapshots(self, name: str) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM snapshots WHERE account=? ORDER BY ts", (name,)).fetchall()

    # ----- watchlist -----
    def watch(self, name: str, tickers: list[str], remove: bool = False):
        self.account(name)
        with self.db:
            for t in tickers:
                if remove:
                    self.db.execute("DELETE FROM watchlist WHERE account=? AND ticker=?", (name, t.upper()))
                else:
                    self.db.execute("INSERT OR IGNORE INTO watchlist VALUES (?,?)", (name, t.upper()))

    def watchlist(self, name: str) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT ticker FROM watchlist WHERE account=? ORDER BY ticker", (name,))]
