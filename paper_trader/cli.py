"""paper-trader: practise trading with fake money and real prices.

  python -m paper_trader init --cash 100000 --fee 1
  python -m paper_trader buy NVDA 10            # at the live price
  python -m paper_trader sell NVDA 4 --price 190
  python -m paper_trader portfolio
  python -m paper_trader history
  python -m paper_trader watch add AAPL MSFT && python -m paper_trader watch
  python -m paper_trader snapshot && python -m paper_trader chart
  python -m paper_trader buy AAPL --dollars 5000          # size by money or by % of equity (--pct 10)
  python -m paper_trader buy AAPL 10 --limit 180          # pending limit / stop orders
  python -m paper_trader check                            # fill pending orders from daily bars
  python -m paper_trader deposit 1000
  python -m paper_trader perf | stats | report --open     # performance vs SPY, trade stats, dashboard
  python -m paper_trader demo --offline                   # a year of sample trades to explore
"""
from __future__ import annotations

import argparse
import csv
import sys
import webbrowser
from pathlib import Path

import numpy as np

from . import analytics as an
from . import quotes
from .ledger import Ledger, TradeError

GREEN, RED, DIM, BOLD, RESET = "\033[32m", "\033[31m", "\033[2m", "\033[1m", "\033[0m"


def _c(x: float, text: str, color: bool) -> str:
    if not color:
        return text
    return f"{GREEN if x >= 0 else RED}{text}{RESET}"


def _prices(tickers, offline):
    return {} if offline or not tickers else quotes.last_prices(tickers)


def cmd_init(L, a, out):
    L.create_account(a.account, a.cash, a.fee)
    out(f"Created account '{a.account}' with ${a.cash:,.2f} (fee ${a.fee:.2f}/trade)")


def _size(L, a, price):
    """Quantity from qty, --dollars or --pct (whole shares when sizing by money)."""
    if a.qty is not None:
        return a.qty
    if a.dollars:
        budget = a.dollars
    elif a.pct:
        held = [t for t, p in L.positions(a.account).items() if p.qty > 1e-12]
        budget = L.valuation(a.account, _prices(held, a.offline))["equity"] * a.pct / 100
    elif a.cmd == "sell":
        pos = L.positions(a.account).get(a.ticker.upper())
        if pos is None or pos.qty <= 1e-12:
            raise TradeError(f"you hold no {a.ticker.upper()}")
        return pos.qty  # "sell NVDA" closes the whole position
    else:
        raise TradeError("give a quantity, --dollars or --pct")
    qty = int(budget // price)
    if qty < 1:
        raise TradeError(f"${budget:,.2f} buys less than one share at ${price:,.2f}")
    return qty


def cmd_trade(L, a, out):
    side = a.cmd.upper()
    if a.limit or a.stop:
        if a.limit and a.stop:
            raise TradeError("use either --limit or --stop")
        trigger = a.limit or a.stop
        qty = _size(L, a, trigger)
        oid = L.place_order(a.account, side, a.ticker, qty, "limit" if a.limit else "stop", trigger,
                            expires=a.expires, note=a.note)
        out(f"Order #{oid} placed: {side} {qty:g} {a.ticker.upper()} {'limit' if a.limit else 'stop'} @ ${trigger:,.2f}"
            f"{' until ' + a.expires if a.expires else ' (good till cancelled)'}. Fill it with: paper-trader check")
        return
    price = a.price
    if a.date and price is None:
        raise TradeError("a backdated trade needs --price")
    if price is None:
        if a.offline:
            raise TradeError("--price is required in offline mode")
        price = quotes.last_prices([a.ticker.upper()]).get(a.ticker.upper())
        if price is None:
            raise TradeError(f"no live price for {a.ticker.upper()}; pass --price")
    qty = _size(L, a, price)
    tid = L.trade(a.account, side, a.ticker, qty, price, a.note, ts=a.date)
    out(f"#{tid} {side} {qty:g} {a.ticker.upper()} @ ${price:,.2f}   cash now ${L.cash(a.account):,.2f}")


def cmd_portfolio(L, a, out):
    held = [t for t, p in L.positions(a.account).items() if p.qty > 1e-12]
    v = L.valuation(a.account, _prices(held, a.offline))
    color = sys.stdout.isatty() and not a.no_color
    out(f"{BOLD if color else ''}Account '{a.account}'{RESET if color else ''}")
    if v["rows"]:
        out(f"{'Ticker':<8}{'Qty':>10}{'Avg cost':>12}{'Price':>12}{'Value':>14}{'P/L':>14}{'P/L %':>9}{'Weight':>8}")
        for r in sorted(v["rows"], key=lambda r: -r["value"]):
            stale = " " if r["priced"] else "*"
            pl = _c(r["unrealized"], f"{r['unrealized']:>+14,.2f}", color)
            pl_pct = _c(r["unrealized_pct"], f"{r['unrealized_pct']:>+9.1%}", color)
            out(f"{r['ticker']:<8}{r['qty']:>10g}{r['avg_cost']:>12,.2f}{r['price']:>11,.2f}{stale}"
                f"{r['value']:>14,.2f}{pl}{pl_pct}{r['weight']:>8.1%}")
        if any(not r["priced"] for r in v["rows"]):
            out(f"{DIM if color else ''}* no live price, valued at cost{RESET if color else ''}")
    else:
        out("No open positions.")
    out("")
    usd = lambda x, sign="": f"{'-' if x < 0 else sign}${abs(x):,.2f}".rjust(16)
    out(f"Cash          {usd(v['cash'])}")
    out(f"Market value  {usd(v['market_value'])}")
    tr = _c(v["total_return"], f"{v['total_return']:+.2%}", color)
    out(f"Equity        {usd(v['equity'])}   total return {tr}")
    out(f"Unrealized    {usd(v['unrealized'], '+')}")
    out(f"Realized      {usd(v['realized'], '+')}")
    return v


def cmd_history(L, a, out):
    rows = L.trades(a.account)
    if not rows:
        out("No trades yet.")
        return
    out(f"{'#':>4}  {'Time (UTC)':<20}{'Side':<6}{'Ticker':<8}{'Qty':>10}{'Price':>12}{'Fee':>8}  Note")
    for t in rows[-a.limit:]:
        out(f"{t['id']:>4}  {t['ts'][:19].replace('T', ' '):<20}{t['side']:<6}{t['ticker']:<8}{t['qty']:>10g}"
            f"{t['price']:>12,.2f}{t['fee']:>8.2f}  {t['note'] or ''}")


def cmd_watch(L, a, out):
    if a.action in ("add", "rm"):
        L.watch(a.account, a.tickers, remove=a.action == "rm")
    wl = L.watchlist(a.account)
    if not wl:
        out("Watchlist is empty. Add with: watch add AAPL MSFT")
        return
    data = {} if a.offline else quotes.day_change(wl)
    color = sys.stdout.isatty() and not a.no_color
    for t in wl:
        if t in data:
            px, ch = data[t]
            out(f"{t:<8}{px:>12,.2f}  {_c(ch, f'{ch:+.2%}', color)}")
        else:
            out(f"{t:<8}{'–':>12}")


def cmd_snapshot(L, a, out):
    held = [t for t, p in L.positions(a.account).items() if p.qty > 1e-12]
    v = L.valuation(a.account, _prices(held, a.offline))
    L.snapshot(a.account, v["equity"], v["cash"])
    out(f"Saved snapshot: equity ${v['equity']:,.2f}")


def cmd_chart(L, a, out):
    snaps = L.snapshots(a.account)
    if len(snaps) < 2:
        raise TradeError("need at least 2 snapshots; run 'snapshot' daily (e.g. from cron)")
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import pandas as pd

    s = pd.Series([r["equity"] for r in snaps], index=pd.to_datetime([r["ts"] for r in snaps]))
    start = L.account(a.account)["starting_cash"]
    fig, ax = plt.subplots(figsize=(9, 4.5), facecolor="#0f1420")
    ax.set_facecolor("#0f1420")
    ax.plot(s.index, s.values, color="#60a5fa", lw=1.8)
    ax.fill_between(s.index, s.values, start, where=s.values >= start, color="#34d399", alpha=0.15, interpolate=True)
    ax.fill_between(s.index, s.values, start, where=s.values < start, color="#f87171", alpha=0.15, interpolate=True)
    ax.axhline(start, color="#56607a", lw=0.8, ls="--")
    ax.set_title(f"'{a.account}' equity · {s.iloc[-1] / start - 1:+.2%} since start", color="#e6ebf5", loc="left")
    ax.tick_params(colors="#8a94ab")
    ax.grid(color="#232c40", lw=0.6)
    for sp in ax.spines.values():
        sp.set_visible(False)
    fig.autofmt_xdate()
    fig.savefig(a.out, dpi=120, bbox_inches="tight", facecolor="#0f1420")
    plt.close(fig)
    out(f"Chart saved to {a.out}")


def cmd_flow(L, a, out):
    amount = a.amount if a.cmd == "deposit" else -a.amount
    if a.amount <= 0:
        raise TradeError("amount must be positive")
    L.cash_flow(a.account, amount, a.note, ts=a.date)
    out(f"{'Deposited' if amount > 0 else 'Withdrew'} ${a.amount:,.2f}   cash now ${L.cash(a.account):,.2f}")


def cmd_orders(L, a, out):
    rows = L.orders(a.account, None if a.all else "open")
    if not rows:
        out("No open orders." if not a.all else "No orders yet.")
        return
    out(f"{'#':>4}  {'Placed':<11}{'Side':<6}{'Ticker':<8}{'Qty':>8}  {'Type':<6}{'Trigger':>10}  {'Status':<10}Note")
    for o in rows:
        out(f"{o['id']:>4}  {o['created'][:10]:<11}{o['side']:<6}{o['ticker']:<8}{o['qty']:>8g}  {o['type']:<6}"
            f"{o['trigger']:>10,.2f}  {o['status']:<10}{o['note'] or ''}")


def cmd_cancel(L, a, out):
    L.set_order_status(a.id, "cancelled")
    out(f"Cancelled order #{a.id}")


def cmd_check(L, a, out):
    from .orders import check_orders

    L.account(a.account)
    fills = check_orders(L, a.account, quotes.Prices(a.offline))
    if not fills:
        out(f"No orders filled. {len(L.orders(a.account))} still open.")
    for f in fills:
        if f.error:
            out(f"Order #{f.order_id} {f.side} {f.qty:g} {f.ticker} would have filled on {f.day:%Y-%m-%d} "
                f"but was rejected: {f.error}")
        else:
            out(f"Order #{f.order_id} filled: {f.side} {f.qty:g} {f.ticker} @ ${f.price:,.2f} on {f.day:%Y-%m-%d}")


def _fmt(x, kind="pct"):
    if x is None or not np.isfinite(x):
        return "–"
    return {"pct": f"{x:+.2%}", "vol": f"{x:.2%}"}.get(kind, f"{x:.2f}")


def cmd_perf(L, a, out):
    eq = an.equity_history(L, a.account, quotes.Prices(a.offline))
    p = an.performance(eq)
    m, b = p["mine"], p.get("bench", {})
    out(f"Account '{a.account}'  {eq.index[0]:%Y-%m-%d} → {eq.index[-1]:%Y-%m-%d}  ({m['days']} trading days)")
    out(f"Equity ${eq['equity'].iloc[-1]:,.2f}   net deposits ${L.net_deposits(a.account):,.2f}")
    out(f"{'':<22}{'You':>10}{quotes.BENCHMARK:>10}")
    for label, key, kind in [("Time-weighted return", "total", "pct"), ("Annualised", "cagr", "pct"),
                             ("Volatility", "vol", "vol"), ("Sharpe (rf=0)", "sharpe", "num"),
                             ("Max drawdown", "max_dd", "pct"), ("Best day", "best_day", "pct"),
                             ("Worst day", "worst_day", "pct")]:
        out(f"{label:<22}{_fmt(m[key], kind):>10}{_fmt(b.get(key), kind):>10}")
    if "beta" in p:
        out(f"Beta {p['beta']:.2f}   correlation {p['corr']:.2f}   alpha {p['alpha']:+.2%}/yr   "
            f"information ratio {p['info_ratio']:.2f}")


def cmd_stats(L, a, out):
    st = an.trade_stats(an.round_trips(L.trades(a.account)))
    if not st["trades"]:
        out("No closed trades yet: stats appear once you sell something.")
        return
    out(f"Closed trades {st['trades']}  ({st['wins']} won, {st['losses']} lost)   win rate {st['win_rate']:.0%}")
    out(f"Average win  {st['avg_win']:+,.2f} ({st['avg_win_pct']:+.1%})   average loss {st['avg_loss']:+,.2f} "
        f"({st['avg_loss_pct']:+.1%})")
    out(f"Profit factor {st['profit_factor']:.2f}   expectancy {st['expectancy']:+,.2f}/trade   total {st['total']:+,.2f}")
    out(f"Days held: winners {st['avg_days_winners']:.0f}, losers {st['avg_days_losers']:.0f}")
    out("By ticker:")
    for tk, r in st["by_ticker"].iterrows():
        out(f"  {tk:<8}{r['sum']:>+12,.2f}  ({int(r['count'])} trades)")


def cmd_report(L, a, out):
    from .report import build

    page, summary = build(L, a.account, quotes.Prices(a.offline))
    path = Path(a.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page)
    out(f"Equity ${summary['equity']:,.2f}  return {summary['twr']:+.2%} (SPY {_fmt(summary['bench_twr'])})")
    out(f"Report: {path.resolve()}")
    if a.open:
        webbrowser.open(path.resolve().as_uri())


FIELDS = ["date", "side", "ticker", "qty", "price", "fee", "note"]


def cmd_export(L, a, out):
    """Trades plus deposits/withdrawals (side DEPOSIT/WITHDRAW, amount in the price column), in time order."""
    trades, flows = L.trades(a.account), L.cash_flows(a.account)
    rows = [(t["ts"], [t["ts"], t["side"], t["ticker"], f"{t['qty']:g}", t["price"], t["fee"], t["note"] or ""])
            for t in trades]
    rows += [(f["ts"], [f["ts"], "DEPOSIT" if f["amount"] > 0 else "WITHDRAW", "", "", abs(f["amount"]), "",
                        f["note"] or ""]) for f in flows]
    with open(a.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(FIELDS)
        for _, row in sorted(rows, key=lambda r: r[0]):
            w.writerow(row)
    out(f"Exported {len(trades)} trades and {len(flows)} deposits/withdrawals to {a.out}")


def cmd_import(L, a, out):
    """CSV with columns date, side, ticker, qty, price[, fee, note]; rows are applied in date order."""
    with open(a.file, newline="") as f:
        rows = list(csv.DictReader(f))
    missing = {"date", "side", "ticker", "qty", "price"} - set(rows[0] if rows else {})
    if missing:
        raise TradeError(f"CSV is missing columns: {', '.join(sorted(missing))}")
    try:
        n = L.import_trades(a.account, rows)
    except (KeyError, ValueError) as e:
        raise TradeError(f"bad CSV row: {e}") from None
    out(f"Imported {n} rows into '{a.account}'")


def cmd_demo(L, a, out):
    from .demo import build_demo

    info = build_demo(L, quotes.Prices(a.offline), a.account if a.account != "main" else "demo")
    name = a.account if a.account != "main" else "demo"
    out(f"Built account '{name}': {info['trades']} trades since {info['start']:%Y-%m-%d}"
        f"{' (synthetic prices)' if a.offline else ''}.")
    out(f"Try: paper-trader report -a {name} --open{' --offline' if a.offline else ''}")


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--account", "-a", default="main")
    common.add_argument("--db", help="SQLite file (default ~/.paper_trader.db or $PAPER_TRADER_DB)")
    common.add_argument("--offline", action="store_true", help="don't fetch live prices")
    common.add_argument("--no-color", action="store_true")

    ap = argparse.ArgumentParser(prog="paper-trader", description="Paper trading with real prices.", parents=[common])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", parents=[common], help="create an account")
    p.add_argument("--cash", type=float, default=100_000)
    p.add_argument("--fee", type=float, default=0.0, help="flat fee per trade")
    sub.add_parser("accounts", parents=[common], help="list accounts")
    for side in ("buy", "sell"):
        p = sub.add_parser(side, parents=[common], help=f"{side} shares")
        p.add_argument("ticker")
        p.add_argument("qty", type=float, nargs="?", help="shares (or use --dollars / --pct)")
        p.add_argument("--price", type=float, help="fill price (default: live price)")
        p.add_argument("--dollars", type=float, help="size by amount of money")
        p.add_argument("--pct", type=float, help="size as %% of equity")
        p.add_argument("--limit", type=float, help="place a pending limit order instead")
        p.add_argument("--stop", type=float, help="place a pending stop order instead")
        p.add_argument("--expires", help="order expiry date YYYY-MM-DD (default: good till cancelled)")
        p.add_argument("--date", help="backdate the trade (YYYY-MM-DD, needs --price)")
        p.add_argument("--note")
    for flow in ("deposit", "withdraw"):
        p = sub.add_parser(flow, parents=[common], help=f"{flow} cash")
        p.add_argument("amount", type=float)
        p.add_argument("--date")
        p.add_argument("--note")
    p = sub.add_parser("orders", parents=[common], help="pending orders")
    p.add_argument("--all", action="store_true", help="include filled/cancelled/expired")
    p = sub.add_parser("cancel", parents=[common], help="cancel an order")
    p.add_argument("id", type=int)
    sub.add_parser("check", parents=[common], help="fill pending orders from daily price bars")
    sub.add_parser("perf", parents=[common], help="performance vs SPY")
    sub.add_parser("stats", parents=[common], help="win rate, profit factor and other trade stats")
    p = sub.add_parser("report", parents=[common], help="HTML dashboard")
    p.add_argument("--out", default="reports/dashboard.html")
    p.add_argument("--open", action="store_true")
    p = sub.add_parser("export", parents=[common], help="trades to CSV")
    p.add_argument("--out", default="trades.csv")
    p = sub.add_parser("import", parents=[common], help="trades from CSV (date,side,ticker,qty,price[,fee,note])")
    p.add_argument("file")
    sub.add_parser("demo", parents=[common], help="build a demo account with a year of trades")
    sub.add_parser("portfolio", aliases=["pf"], parents=[common], help="positions and P&L")
    p = sub.add_parser("history", parents=[common], help="trade log")
    p.add_argument("--limit", type=int, default=50)
    p = sub.add_parser("watch", parents=[common], help="watchlist with daily moves")
    p.add_argument("action", nargs="?", choices=["add", "rm", "list"], default="list")
    p.add_argument("tickers", nargs="*")
    sub.add_parser("snapshot", parents=[common], help="record today's equity")
    p = sub.add_parser("chart", parents=[common], help="equity curve from snapshots")
    p.add_argument("--out", default="equity.png")
    return ap


def main(argv=None, out=print) -> int:
    a = build_parser().parse_args(argv)
    L = Ledger(a.db)
    handlers = {"init": cmd_init, "buy": cmd_trade, "sell": cmd_trade, "portfolio": cmd_portfolio, "pf": cmd_portfolio,
                "history": cmd_history, "watch": cmd_watch, "snapshot": cmd_snapshot, "chart": cmd_chart,
                "deposit": cmd_flow, "withdraw": cmd_flow, "orders": cmd_orders, "cancel": cmd_cancel,
                "check": cmd_check, "perf": cmd_perf, "stats": cmd_stats, "report": cmd_report,
                "export": cmd_export, "import": cmd_import, "demo": cmd_demo,
                "accounts": lambda L, a, out: out("\n".join(L.accounts()) or "No accounts yet.")}
    try:
        handlers[a.cmd](L, a, out)
    except TradeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
