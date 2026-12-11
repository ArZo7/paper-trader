import pytest

from paper_trader import cli, quotes
from paper_trader.ledger import Ledger, TradeError


@pytest.fixture
def L(tmp_path):
    led = Ledger(tmp_path / "t.db")
    led.create_account("main", 10_000, fee=1.0)
    return led


def test_cash_and_fees(L):
    L.trade("main", "buy", "aapl", 10, 100)
    assert L.cash("main") == pytest.approx(10_000 - 1000 - 1)
    L.trade("main", "sell", "AAPL", 10, 110)
    assert L.cash("main") == pytest.approx(10_000 - 1001 + 1100 - 1)


def test_fifo_realized_pnl(L):
    L.trade("main", "BUY", "X", 10, 100)   # lot 1, cost 100.1 incl. fee
    L.trade("main", "BUY", "X", 10, 120)   # lot 2, cost 120.1
    L.trade("main", "SELL", "X", 15, 130)  # proceeds 130 - 1/15 per share
    p = L.positions("main")["X"]
    assert p.qty == pytest.approx(5)
    assert p.avg_cost == pytest.approx(120.1)
    expected = 10 * (130 - 1 / 15 - 100.1) + 5 * (130 - 1 / 15 - 120.1)
    assert p.realized == pytest.approx(expected)


def test_valuation(L):
    L.trade("main", "BUY", "A", 10, 100)
    v = L.valuation("main", {"A": 150})
    assert v["market_value"] == pytest.approx(1500)
    assert v["unrealized"] == pytest.approx(1500 - 1001)
    assert v["equity"] == pytest.approx(10_000 - 1001 + 1500)
    assert v["rows"][0]["weight"] == pytest.approx(1500 / v["equity"])


@pytest.mark.parametrize("args,msg", [
    (("BUY", "A", 1000, 100), "not enough cash"),
    (("SELL", "A", 1, 100), "no shorting"),
    (("BUY", "A", -1, 100), "positive"),
])
def test_rejections(L, args, msg):
    with pytest.raises(TradeError, match=msg):
        L.trade("main", *args)


def test_duplicate_and_missing_accounts(L):
    with pytest.raises(TradeError):
        L.create_account("main", 5)
    with pytest.raises(TradeError):
        L.cash("nope")


def test_watchlist_and_snapshots(L):
    L.watch("main", ["msft", "aapl", "msft"])
    assert L.watchlist("main") == ["AAPL", "MSFT"]
    L.watch("main", ["aapl"], remove=True)
    assert L.watchlist("main") == ["MSFT"]
    L.snapshot("main", 10_000, 10_000, ts="2026-01-01")
    L.snapshot("main", 10_500, 9_000, ts="2026-01-02")
    assert [r["equity"] for r in L.snapshots("main")] == [10_000, 10_500]


def test_cli_flow_with_fake_quotes(tmp_path, monkeypatch):
    monkeypatch.setattr(quotes, "last_prices", lambda tickers: {t.upper(): 50.0 for t in tickers})
    db = str(tmp_path / "cli.db")
    lines = []
    run = lambda *a: cli.main([*a, "--db", db, "--no-color"], out=lines.append)  # noqa: E731
    assert run("init", "--cash", "5000") == 0
    assert run("buy", "TSLA", "10") == 0
    assert "@ $50.00" in lines[-1]
    assert run("sell", "TSLA", "4", "--price", "60") == 0
    assert run("sell", "TSLA", "100", "--price", "60") == 1
    assert run("portfolio") == 0
    text = "\n".join(lines)
    assert "TSLA" in text and "Realized" in text
    assert run("history") == 0
    assert run("snapshot") == 0
    assert run("chart", "--out", str(tmp_path / "e.png")) == 1  # only one snapshot so far


def test_offline_trade_needs_price(tmp_path):
    db = str(tmp_path / "o.db")
    cli.main(["init", "--db", db], out=lambda *_: None)
    assert cli.main(["buy", "AAPL", "1", "--offline", "--db", db], out=lambda *_: None) == 1
