"""paper-trader: practise trading with fake money and real prices.

  python -m paper_trader init --cash 100000 --fee 1
  python -m paper_trader buy NVDA 10            # at the live price
  python -m paper_trader sell NVDA 4 --price 190
  python -m paper_trader portfolio
  python -m paper_trader history
  python -m paper_trader watch add AAPL MSFT && python -m paper_trader watch
  python -m paper_trader snapshot && python -m paper_trader chart
"""
from __future__ import annotations

import argparse
import sys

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


def cmd_trade(L, a, out):
    price = a.price
    if price is None:
        if a.offline:
            raise TradeError("--price is required in offline mode")
        price = quotes.last_prices([a.ticker.upper()]).get(a.ticker.upper())
        if price is None:
            raise TradeError(f"no live price for {a.ticker.upper()}; pass --price")
    tid = L.trade(a.account, a.cmd, a.ticker, a.qty, price, a.note)
    out(f"#{tid} {a.cmd.upper()} {a.qty:g} {a.ticker.upper()} @ ${price:,.2f}   cash now ${L.cash(a.account):,.2f}")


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
    usd = lambda x, sign="": f"{'-' if x < 0 else sign}${abs(x):,.2f}".rjust(16)  # noqa: E731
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
        p.add_argument("qty", type=float)
        p.add_argument("--price", type=float, help="fill price (default: live price)")
        p.add_argument("--note")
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
                "accounts": lambda L, a, out: out("\n".join(L.accounts()) or "No accounts yet.")}
    try:
        handlers[a.cmd](L, a, out)
    except TradeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
