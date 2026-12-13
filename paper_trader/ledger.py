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
CREATE TABLE IF NOT EXISTS cash_flows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account TEXT NOT NULL REFERENCES accounts(name),
    ts TEXT NOT NULL,
    amount REAL NOT NULL,
    note TEXT
);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account TEXT NOT NULL REFERENCES accounts(name),
    created TEXT NOT NULL,
    ticker TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('BUY','SELL')),
    qty REAL NOT NULL CHECK (qty > 0),
    type TEXT NOT NULL CHECK (type IN ('limit','stop')),
    trigger REAL NOT NULL CHECK (trigger > 0),
    expires TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    trade_id INTEGER,
    note TEXT
);
CREATE TABLE IF NOT EXISTS watchlist (
    account TEXT NOT NULL REFERENCES accounts(name),
    ticker TEXT NOT NULL,
    PRIMARY KEY (account, ticker)
);
"""


class TradeError(Exception):
    pass


def default_db() -> Path:
    return Path(os.environ.get("PAPER_TRADER_DB", Path.home() / ".paper_trader.db"))


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def norm_ts(ts: str | None) -> str:
    """ISO timestamp in UTC. A bare date means that day's US close (21:00 UTC)."""
    if ts is None:
        return now()
    ts = str(ts).strip()
    try:
        if len(ts) == 10:
            datetime.strptime(ts, "%Y-%m-%d")  # validates
            return f"{ts}T21:00:00+00:00"
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        raise TradeError(f"bad date {ts!r}: use YYYY-MM-DD, e.g. 2026-03-14") from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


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
    def create_account(self, name: str, cash: float, fee: float = 0.0, created: str | None = None):
        if cash <= 0:
            raise TradeError("starting cash must be positive")
        try:
            with self.db:
                self.db.execute("INSERT INTO accounts VALUES (?,?,?,?)", (name, cash, fee, norm_ts(created)))
        except sqlite3.IntegrityError:
            raise TradeError(f"account {name!r} already exists") from None

    def account(self, name: str) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM accounts WHERE name=?", (name,)).fetchone()
        if row is None:
            raise TradeError(f"no account {name!r}; create one with: paper-trader init --cash 100000")
        return row

    def accounts(self) -> list[str]:
        return [r["name"] for r in self.db.execute("SELECT name FROM accounts ORDER BY name")]

    def delete_account(self, name: str):
        self.account(name)
        with self.db:
            for table in ("trades", "cash_flows", "orders", "snapshots", "watchlist"):
                self.db.execute(f"DELETE FROM {table} WHERE account=?", (name,))
            self.db.execute("DELETE FROM accounts WHERE name=?", (name,))

    # ----- deposits and withdrawals -----
    def cash_flow(self, name: str, amount: float, note: str | None = None, ts: str | None = None) -> int:
        """Deposit (positive) or withdraw (negative) cash."""
        self.account(name)
        if amount == 0:
            raise TradeError("amount must be non-zero")
        if amount < 0 and -amount > self.cash(name) + 1e-9:
            raise TradeError(f"cannot withdraw ${-amount:,.2f}: only ${self.cash(name):,.2f} cash")
        with self.db:
            cur = self.db.execute("INSERT INTO cash_flows (account, ts, amount, note) VALUES (?,?,?,?)",
                                  (name, norm_ts(ts), amount, note))
            self._validate(name)
        return cur.lastrowid

    def cash_flows(self, name: str) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM cash_flows WHERE account=? ORDER BY ts, id", (name,)).fetchall()

    def net_deposits(self, name: str) -> float:
        return self.account(name)["starting_cash"] + sum(f["amount"] for f in self.cash_flows(name))

    # ----- trades -----
    def trades(self, name: str) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM trades WHERE account=? ORDER BY ts, id", (name,)).fetchall()

    def cash(self, name: str) -> float:
        acct = self.account(name)
        row = self.db.execute(
            "SELECT COALESCE(SUM(CASE side WHEN 'BUY' THEN -(qty*price) ELSE qty*price END - fee), 0) "
            "FROM trades WHERE account=?", (name,)).fetchone()
        flows = self.db.execute("SELECT COALESCE(SUM(amount), 0) FROM cash_flows WHERE account=?", (name,)).fetchone()
        return acct["starting_cash"] + row[0] + flows[0]

    def positions(self, name: str, trades=None) -> dict[str, Position]:
        """Replay trades with FIFO lots to get open quantity, average cost and realized P&L."""
        lots: dict[str, deque] = defaultdict(deque)
        realized: dict[str, float] = defaultdict(float)
        for t in (self.trades(name) if trades is None else trades):
            q, px, tk = t["qty"], t["price"], t["ticker"]
            if t["side"] == "BUY":
                lots[tk].append([q, px + t["fee"] / q])  # fee folded into cost
            else:
                proceeds_px = px - t["fee"] / q
                left = q
                while left > 1e-12:
                    if not lots[tk]:
                        raise TradeError(f"sold more {tk} than held on {t['ts'][:10]} (no shorting)")
                    lot = lots[tk][0]
                    take = min(left, lot[0])
                    realized[tk] += take * (proceeds_px - lot[1])
                    lot[0] -= take
                    left -= take
                    if lot[0] <= 1e-12:
                        lots[tk].popleft()
        out = {}
        for tk in set(lots) | set(realized):
            qty = sum(lot[0] for lot in lots[tk])
            cost = sum(lot[0] * lot[1] for lot in lots[tk])
            out[tk] = Position(tk, qty, cost / qty if qty > 1e-12 else 0.0, realized[tk])
        return dict(sorted(out.items()))

    def _validate(self, name: str):
        """Replay the whole account in time order: cash and holdings may never go negative."""
        events = [(t["ts"], 1, t) for t in self.trades(name)] + [(f["ts"], 0, f) for f in self.cash_flows(name)]
        cash = self.account(name)["starting_cash"]
        held: dict[str, float] = defaultdict(float)
        for ts, kind, e in sorted(events, key=lambda x: (x[0], x[1])):
            if kind == 0:
                cash += e["amount"]
            elif e["side"] == "BUY":
                cash -= e["qty"] * e["price"] + e["fee"]
                held[e["ticker"]] += e["qty"]
            else:
                cash += e["qty"] * e["price"] - e["fee"]
                held[e["ticker"]] -= e["qty"]
                if held[e["ticker"]] < -1e-9:
                    raise TradeError(f"sold more {e['ticker']} than held on {ts[:10]} (no shorting)")
            if cash < -1e-6:
                raise TradeError(f"not enough cash on {ts[:10]}: balance would be ${cash:,.2f}")

    def trade(self, name: str, side: str, ticker: str, qty: float, price: float, note: str | None = None,
              ts: str | None = None, fee: float | None = None) -> int:
        """Record a fill. ``ts`` may be in the past (the whole history is re-checked)."""
        side, ticker = side.upper(), ticker.upper()
        acct = self.account(name)
        if qty <= 0 or price <= 0:
            raise TradeError("quantity and price must be positive")
        fee = acct["fee"] if fee is None else fee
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
                (name, norm_ts(ts), ticker, side, qty, price, fee, note))
            if ts is not None:
                self._validate(name)
        return cur.lastrowid

    def import_trades(self, name: str, rows: list[dict]) -> int:
        """Insert many (possibly backdated) trades in one transaction; nothing is kept if any is invalid.

        Rows with side DEPOSIT or WITHDRAW are cash flows: ``price`` holds the amount, ticker and qty are blank.
        """
        acct = self.account(name)
        try:
            for r in rows:
                side = str(r["side"]).upper()
                if side in ("DEPOSIT", "WITHDRAW"):
                    amount = float(r["price"])
                    if amount <= 0:
                        raise TradeError(f"bad row: {r}")
                    self.db.execute("INSERT INTO cash_flows (account, ts, amount, note) VALUES (?,?,?,?)",
                                    (name, norm_ts(r["date"]), amount if side == "DEPOSIT" else -amount,
                                     r.get("note") or None))
                    continue
                qty, price = float(r["qty"]), float(r["price"])
                if side not in ("BUY", "SELL") or qty <= 0 or price <= 0:
                    raise TradeError(f"bad row: {r}")
                fee = float(r["fee"]) if r.get("fee") not in (None, "") else acct["fee"]
                self.db.execute(
                    "INSERT INTO trades (account, ts, ticker, side, qty, price, fee, note) VALUES (?,?,?,?,?,?,?,?)",
                    (name, norm_ts(r["date"]), str(r["ticker"]).upper(), side, qty, price, fee, r.get("note") or None))
            self._validate(name)
        except Exception:
            self.db.rollback()
            raise
        self.db.commit()
        return len(rows)

    # ----- pending orders -----
    def place_order(self, name: str, side: str, ticker: str, qty: float, type_: str, trigger: float,
                    expires: str | None = None, note: str | None = None, created: str | None = None) -> int:
        self.account(name)
        side, type_ = side.upper(), type_.lower()
        if side not in ("BUY", "SELL") or type_ not in ("limit", "stop"):
            raise TradeError("orders are BUY/SELL and limit/stop")
        if qty <= 0 or trigger <= 0:
            raise TradeError("quantity and price must be positive")
        with self.db:
            cur = self.db.execute(
                "INSERT INTO orders (account, created, ticker, side, qty, type, trigger, expires, note) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (name, norm_ts(created), ticker.upper(), side, qty, type_, trigger,
                 norm_ts(expires) if expires else None, note))
        return cur.lastrowid

    def orders(self, name: str, status: str | None = "open") -> list[sqlite3.Row]:
        if status is None:
            return self.db.execute("SELECT * FROM orders WHERE account=? ORDER BY id", (name,)).fetchall()
        return self.db.execute("SELECT * FROM orders WHERE account=? AND status=? ORDER BY id",
                               (name, status)).fetchall()

    def set_order_status(self, order_id: int, status: str, trade_id: int | None = None):
        with self.db:
            n = self.db.execute("UPDATE orders SET status=?, trade_id=? WHERE id=? AND status='open'",
                                (status, trade_id, order_id)).rowcount
        if not n:
            raise TradeError(f"no open order #{order_id}")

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
        start = self.net_deposits(name)  # starting cash plus deposits minus withdrawals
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
