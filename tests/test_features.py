import csv

import numpy as np
import pandas as pd
import pytest

from paper_trader import analytics as an
from paper_trader import cli
from paper_trader.ledger import Ledger, TradeError, norm_ts
from paper_trader.orders import check_orders, fill_price
from paper_trader.quotes import Prices, synthetic_ohlc


@pytest.fixture
def L(tmp_path):
    led = Ledger(tmp_path / "t.db")
    led.create_account("main", 10_000, fee=1.0, created="2026-01-02")
    return led


class FakePrices:
    """Hand-made bars so fills are exact."""
    offline = True

    def __init__(self, bars):
        self.bars = bars

    def ohlc(self, tickers, start):
        return {t: self.bars[t] for t in tickers if t in self.bars}

    def closes(self, tickers, start):
        return pd.DataFrame({t: self.bars[t]["Close"] for t in tickers if t in self.bars})

    def last(self, tickers):
        return {t: float(self.bars[t]["Close"].iloc[-1]) for t in tickers if t in self.bars}


def bars(rows, start="2026-01-05"):
    idx = pd.bdate_range(start, periods=len(rows))
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx)


def test_norm_ts():
    assert norm_ts("2026-03-04") == "2026-03-04T21:00:00+00:00"
    assert norm_ts("2026-03-04T10:00:00-05:00") == "2026-03-04T15:00:00+00:00"
    for bad in ("2026-13-01", "2026/12/01", "yesterday"):
        with pytest.raises(TradeError, match="bad date"):
            norm_ts(bad)


def test_cash_flows_count_in_cash_and_deposits(L):
    L.cash_flow("main", 5_000, ts="2026-02-01")
    L.cash_flow("main", -2_000, ts="2026-03-01")
    assert L.cash("main") == pytest.approx(13_000)
    assert L.net_deposits("main") == pytest.approx(13_000)
    with pytest.raises(TradeError, match="cannot withdraw"):
        L.cash_flow("main", -50_000)


def test_backdated_trades_are_checked_against_history(L):
    L.trade("main", "BUY", "A", 10, 100, ts="2026-02-01")
    L.trade("main", "SELL", "A", 10, 110, ts="2026-03-01")
    # inserting a sell *before* the buy would mean shorting at that time
    with pytest.raises(TradeError, match="no shorting"):
        L.trade("main", "SELL", "A", 5, 90, ts="2026-01-15")
    assert len(L.trades("main")) == 2  # rolled back
    # a backdated buy that would have overdrawn cash on that day
    with pytest.raises(TradeError, match="not enough cash"):
        L.trade("main", "BUY", "B", 100, 100, ts="2026-01-10")


@pytest.mark.parametrize("side,type_,trigger,bar,expected", [
    ("BUY", "limit", 95, (100, 101, 94, 98), 95),     # traded down through the limit
    ("BUY", "limit", 95, (93, 96, 92, 94), 93),       # gapped below: better price at the open
    ("BUY", "limit", 95, (100, 101, 96, 98), None),
    ("SELL", "limit", 105, (100, 106, 99, 104), 105),
    ("SELL", "stop", 95, (100, 101, 94, 96), 95),
    ("SELL", "stop", 95, (90, 92, 88, 91), 90),       # gap through a stop = slippage
    ("BUY", "stop", 105, (100, 106, 99, 104), 105),
])
def test_fill_price(side, type_, trigger, bar, expected):
    got = fill_price(side, type_, trigger, dict(zip(["Open", "High", "Low", "Close"], bar, strict=True)))
    assert got == expected


def test_check_orders_fills_after_placement_and_expires(L):
    px = FakePrices({"A": bars([(100, 101, 90, 95), (100, 101, 99, 100), (99, 100, 94, 96), (96, 97, 95, 96)])})
    # placed on day 1: the 90 low on that same day must not count
    o1 = L.place_order("main", "BUY", "A", 10, "limit", 95, created="2026-01-05")
    o2 = L.place_order("main", "BUY", "A", 1, "limit", 50, created="2026-01-05", expires="2026-01-07")
    fills = check_orders(L, "main", px, today=pd.Timestamp("2026-01-09"))
    assert [(f.order_id, f.price, f.day.day) for f in fills] == [(o1, 95, 7)]
    assert {o["id"]: o["status"] for o in L.orders("main", None)} == {o1: "filled", o2: "expired"}
    assert L.positions("main")["A"].qty == 10


def test_rejected_fill_when_cash_is_gone(L):
    px = FakePrices({"A": bars([(100, 100, 100, 100), (90, 90, 80, 85)])})
    L.place_order("main", "BUY", "A", 200, "limit", 95, created="2026-01-05")
    (f,) = check_orders(L, "main", px)
    assert f.error and "not enough cash" in f.error
    assert L.orders("main", None)[0]["status"] == "rejected"


def test_round_trips_and_stats(L):
    for side, q, p, d in [("BUY", 10, 100, "2026-01-05"), ("BUY", 10, 110, "2026-01-06"),
                          ("SELL", 15, 120, "2026-01-20"), ("BUY", 5, 50, "2026-02-01"), ("SELL", 5, 40, "2026-02-10")]:
        L.trade("main", side, "A" if p > 60 else "B", q, p, ts=d, fee=0)
    with pytest.raises(TradeError):
        L.trade("main", "SELL", "B", 1, 40, ts="2026-02-11", fee=0)  # B is already fully sold
    rt = an.round_trips(L.trades("main"))
    assert rt["qty"].sum() == pytest.approx(20)
    st = an.trade_stats(rt)
    assert (st["trades"], st["wins"], st["losses"]) == (2, 1, 1)
    assert st["profit_factor"] == pytest.approx(250 / 50)
    assert rt.loc[rt.ticker == "A", "pnl"].sum() == pytest.approx(10 * 20 + 5 * 10)


def test_equity_history_and_twr_ignore_deposits(L):
    px = FakePrices({"A": bars([(100,) * 4] * 5), "SPY": bars([(400,) * 4] * 5)})
    L.trade("main", "BUY", "A", 50, 100, ts="2026-01-05", fee=0)
    L.cash_flow("main", 10_000, ts="2026-01-07")
    eq = an.equity_history(L, "main", px, end=pd.Timestamp("2026-01-09"))
    assert eq["equity"].iloc[-1] == pytest.approx(20_000)
    assert an.twr_index(eq).iloc[-1] == pytest.approx(1.0)  # flat prices: a deposit is not a gain
    assert eq["bench"].iloc[-1] == pytest.approx(20_000)


def test_metrics_on_known_series():
    idx = pd.bdate_range("2026-01-01", periods=5)
    m = an.metrics(pd.Series([1.0, 1.1, 0.99, 1.2, 1.2], index=idx))
    assert m["total"] == pytest.approx(0.2)
    assert m["max_dd"] == pytest.approx(0.99 / 1.1 - 1)


def test_synthetic_prices_are_deterministic_and_correlated():
    a = synthetic_ohlc(["AAA", "SPY"], pd.Timestamp("2025-01-01").date())
    b = synthetic_ohlc(["AAA"], pd.Timestamp("2025-06-01").date())
    common = b["AAA"].index[5:50]
    assert np.allclose(a["AAA"].loc[common, "Close"], b["AAA"].loc[common, "Close"])
    r = pd.DataFrame({t: d["Close"] for t, d in a.items()}).pct_change().dropna()
    assert r.corr().iloc[0, 1] > 0.3
    d = a["AAA"]
    assert (d["High"] >= d[["Open", "Close"]].max(axis=1)).all() and (d["Low"] <= d[["Open", "Close"]].min(axis=1)).all()


def test_demo_and_full_cli_offline(tmp_path):
    db = str(tmp_path / "d.db")
    lines = []
    run = lambda *a: cli.main([*a, "--db", db, "--no-color", "--offline"], out=lines.append)
    assert run("demo") == 0
    for cmd in (["perf", "-a", "demo"], ["stats", "-a", "demo"], ["orders", "-a", "demo", "--all"],
                ["check", "-a", "demo"], ["portfolio", "-a", "demo"],
                ["report", "-a", "demo", "--out", str(tmp_path / "r.html")],
                ["export", "-a", "demo", "--out", str(tmp_path / "t.csv")]):
        assert run(*cmd) == 0, cmd
    text = "\n".join(lines)
    assert "Time-weighted return" in text and "Profit factor" in text and "filled" in text
    assert "How you trade" in (tmp_path / "r.html").read_text()
    # round-trip the export into a fresh account
    assert run("init", "-a", "copy", "--cash", "100000") == 0
    assert run("import", str(tmp_path / "t.csv"), "-a", "copy") == 0
    L = Ledger(db)
    assert len(L.trades("copy")) == len(L.trades("demo"))
    # deposits and withdrawals travel with the trades, so the copy ends with exactly the same cash
    assert len(L.cash_flows("copy")) == len(L.cash_flows("demo")) > 0
    assert L.cash("copy") == pytest.approx(L.cash("demo"))


def test_sizing_orders_and_flows_via_cli(tmp_path, monkeypatch):
    from paper_trader import quotes
    monkeypatch.setattr(quotes, "last_prices", lambda t: {x.upper(): 40.0 for x in t})
    db = str(tmp_path / "s.db")
    lines = []
    run = lambda *a: cli.main([*a, "--db", db, "--no-color"], out=lines.append)
    run("init", "--cash", "10000")
    assert run("buy", "X", "--dollars", "1000") == 0 and "BUY 25 X" in lines[-1]
    assert run("buy", "Y", "--pct", "10") == 0 and "BUY 25 Y" in lines[-1]
    assert run("sell", "X") == 0 and "SELL 25 X" in lines[-1]       # no qty = close position
    assert run("buy", "Z", "5", "--limit", "30") == 0 and "Order #1" in lines[-1]
    assert run("cancel", "1") == 0 and run("cancel", "1") == 1
    assert run("deposit", "500") == 0 and run("withdraw", "100000") == 1
    assert run("buy", "Q", "1", "--date", "2026-01-01") == 1               # backdating needs a price


def test_import_is_all_or_nothing(tmp_path, L):
    f = tmp_path / "bad.csv"
    with open(f, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "side", "ticker", "qty", "price"])
        w.writerow(["2026-02-01", "BUY", "A", "10", "100"])
        w.writerow(["2026-02-02", "SELL", "A", "20", "100"])  # oversell
    assert cli.main(["import", str(f), "--db", L.path], out=lambda *_: None) == 1
    assert L.trades("main") == []


def test_prices_offline_last():
    p = Prices(offline=True)
    assert set(p.last(["AAA", "BBB"])) == {"AAA", "BBB"}
