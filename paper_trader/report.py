"""Self-contained HTML dashboard for an account."""
from __future__ import annotations

import base64
import html
import io
from datetime import datetime

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from . import analytics as an
from .ledger import Ledger
from .quotes import BENCHMARK

BG, CARD, FG, MUTED, GRID = "#0b0f19", "#0f1420", "#e6ebf5", "#8a94ab", "#232c40"
GREEN, RED, BLUE, AMBER = "#34d399", "#f87171", "#60a5fa", "#fbbf24"
PALETTE = ["#60a5fa", "#34d399", "#fbbf24", "#a78bfa", "#f472b6", "#22d3ee", "#fb923c", "#a3e635", "#94a3b8"]


def _b64(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=115, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def _ax(ax, title):
    ax.set_facecolor(CARD)
    ax.set_title(title, color=FG, loc="left", fontsize=10)
    ax.tick_params(colors=MUTED, labelsize=8)
    ax.grid(color=GRID, lw=0.6)
    ax.set_axisbelow(True)
    for s in ax.spines.values():
        s.set_visible(False)


def growth_chart(perf, eq) -> str:
    fig, (ax, dx) = plt.subplots(2, 1, figsize=(11, 5.4), facecolor=CARD, sharex=True,
                                 gridspec_kw={"height_ratios": [3, 1.1], "hspace": 0.08})
    mine = perf["index"] - 1
    _ax(ax, "Time-weighted return vs SPY (deposits and withdrawals don't count as performance)")
    ax.plot(mine.index, mine * 100, color=BLUE, lw=1.8, label="This account")
    if "bench_index" in perf:
        b = perf["bench_index"] - 1
        ax.plot(b.index, b * 100, color=MUTED, lw=1.2, ls="--", label=f"{BENCHMARK} (same cash flows)")
        ax.fill_between(mine.index, mine * 100, b * 100, where=mine >= b, color=GREEN, alpha=0.12, interpolate=True)
        ax.fill_between(mine.index, mine * 100, b * 100, where=mine < b, color=RED, alpha=0.12, interpolate=True)
    for d, f in eq.loc[eq["flow"] != 0, "flow"].iloc[1:].items():
        ax.axvline(d, color=AMBER, lw=0.7, ls=":")
        ax.annotate(f"{'+' if f > 0 else '−'}${abs(f) / 1000:.0f}k", (d, 1), xycoords=("data", "axes fraction"),
                    xytext=(3, -12), textcoords="offset points", color=AMBER, fontsize=7.5)
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:+.0f}%"))
    ax.legend(frameon=False, labelcolor=FG, fontsize=8, loc="upper left")
    dd = perf["index"] / perf["index"].cummax() - 1
    _ax(dx, "")
    dx.fill_between(dd.index, dd * 100, 0, color=RED, alpha=0.35)
    dx.set_ylabel("Drawdown", color=MUTED, fontsize=8)
    dx.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:.0f}%"))
    return _b64(fig)


def allocation_chart(rows, cash, equity) -> str:
    items = sorted(((r["ticker"], r["value"]) for r in rows), key=lambda x: -x[1])
    if len(items) > 8:
        items = items[:7] + [("Other", sum(v for _, v in items[7:]))]
    items.append(("Cash", cash))
    fig, ax = plt.subplots(figsize=(5, 4.2), facecolor=CARD)
    ax.set_facecolor(CARD)
    vals = [max(v, 0) for _, v in items]
    colors = PALETTE[: len(items) - 1] + ["#475569"]
    ax.pie(vals, colors=colors, startangle=90, counterclock=False, wedgeprops={"width": 0.36, "edgecolor": CARD})
    ax.text(0, 0.08, f"${equity / 1000:,.1f}k", ha="center", color=FG, fontsize=15, weight="bold")
    ax.text(0, -0.14, "equity", ha="center", color=MUTED, fontsize=9)
    ax.legend([f"{n}  {v / equity:.0%}" for n, v in items], loc="center left", bbox_to_anchor=(1, 0.5),
              frameon=False, labelcolor=FG, fontsize=8.5)
    ax.set_title("Allocation", color=FG, loc="left", fontsize=10)
    return _b64(fig)


def pnl_chart(by_ticker: pd.DataFrame, unreal: dict) -> str:
    tickers = sorted(set(by_ticker.index) | set(unreal))
    real = np.array([by_ticker["sum"].get(t, 0.0) for t in tickers])
    unr = np.array([unreal.get(t, 0.0) for t in tickers])
    order = np.argsort(real + unr)
    fig, ax = plt.subplots(figsize=(5.6, max(2.6, 0.32 * len(tickers) + 0.8)), facecolor=CARD)
    _ax(ax, "P&L by ticker: realized + unrealized")
    y = np.arange(len(tickers))
    ax.barh(y, real[order], color=[GREEN if v >= 0 else RED for v in real[order]], alpha=0.9, label="Realized")
    ax.barh(y, unr[order], left=real[order], color=[GREEN if v >= 0 else RED for v in unr[order]], alpha=0.4,
            hatch="//", edgecolor=CARD, label="Unrealized")
    ax.set_yticks(y, [tickers[i] for i in order], color=FG)
    ax.axvline(0, color="#56607a", lw=0.8)
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{'−' if v < 0 else '+'}${abs(v) / 1000:.0f}k" if v else "0"))
    ax.legend(frameon=False, labelcolor=FG, fontsize=8)
    return _b64(fig)


def _p(x, signed=True):
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "–"
    return f"{x:+.2%}" if signed else f"{x:.2%}"


def _usd(x, signed=False):
    return f"{'+' if signed and x > 0 else ('−' if x < 0 else '')}${abs(x):,.2f}"


def _cls(x):
    return "pos" if x > 0 else ("neg" if x < 0 else "")


def _kpi(label, value, sub="", cls=""):
    return f"<div class='kpi'><span>{label}</span><b class='{cls}'>{value}</b><small>{sub}</small></div>"


def _monthly_html(index: pd.Series) -> str:
    m = an.monthly_returns(index)
    if m.empty:
        return ""
    head = "".join(f"<th class='num'>{datetime(2000, i, 1):%b}</th>" for i in range(1, 13))
    rows = ""
    for year, r in m.iterrows():
        cells = ""
        for i in range(1, 13):
            v = r.get(i, np.nan)
            if pd.isna(v):
                cells += "<td></td>"
            else:
                a = min(abs(v) / 0.08, 1) * 0.55 + 0.08
                bg = f"rgba(52,211,153,{a:.2f})" if v >= 0 else f"rgba(248,113,113,{a:.2f})"
                cells += f"<td class='num' style='background:{bg}'>{v:+.1%}</td>"
        total = (1 + r.dropna()).prod() - 1
        rows += f"<tr><td>{year}</td>{cells}<td class='num {_cls(total)}'><b>{total:+.1%}</b></td></tr>"
    return (f"<table class='heat'><thead><tr><th>Year</th>{head}<th class='num'>Year</th></tr></thead>"
            f"<tbody>{rows}</tbody></table>")


def build(ledger: Ledger, account: str, prices) -> tuple[str, dict]:
    acct = ledger.account(account)
    held = [t for t, p in ledger.positions(account).items() if p.qty > 1e-12]
    last = prices.last(sorted(set(held) | {o["ticker"] for o in ledger.orders(account)}))
    v = ledger.valuation(account, last)
    eq = an.equity_history(ledger, account, prices)
    perf = an.performance(eq)
    rt = an.round_trips(ledger.trades(account))
    st = an.trade_stats(rt)
    deposits = ledger.net_deposits(account)
    gain = v["equity"] - deposits
    mine, bench = perf["mine"], perf.get("bench", {})
    excess = mine["total"] - bench.get("total", np.nan)

    kpis = "".join([
        _kpi("Equity", _usd(v["equity"]), f"net deposits {_usd(deposits)}"),
        _kpi("Profit", _usd(gain, True), f"realized {_usd(v['realized'], True)} · unrealized {_usd(v['unrealized'], True)}",
             _cls(gain)),
        _kpi("Time-weighted return", _p(mine["total"]), f"{BENCHMARK} {_p(bench.get('total'))} · "
             f"{'ahead' if excess > 0 else 'behind'} by {abs(excess):.2%}" if bench else "", _cls(mine["total"])),
        _kpi("Max drawdown", _p(mine["max_dd"]), f"{BENCHMARK} {_p(bench.get('max_dd'))}", "neg"),
        _kpi("Sharpe · volatility", f"{mine['sharpe']:.2f}" if np.isfinite(mine["sharpe"]) else "–",
             f"vol {_p(mine['vol'], False)} · beta {perf.get('beta', np.nan):.2f}"),
        _kpi("Win rate", f"{st['win_rate']:.0%}" if st["trades"] else "–",
             f"{st['trades']} closed trades · profit factor "
             f"{st['profit_factor']:.2f}" if st["trades"] else "no closed trades yet"),
    ])

    pos_rows = "".join(
        f"<tr><td><b>{r['ticker']}</b></td><td class='num'>{r['qty']:g}</td><td class='num'>{r['avg_cost']:,.2f}</td>"
        f"<td class='num'>{r['price']:,.2f}{'' if r['priced'] else '*'}</td><td class='num'>{r['value']:,.2f}</td>"
        f"<td class='num {_cls(r['unrealized'])}'>{_usd(r['unrealized'], True)}</td>"
        f"<td class='num {_cls(r['unrealized_pct'])}'>{r['unrealized_pct']:+.1%}</td>"
        f"<td class='num'><div class='bar'><i style='width:{min(r['weight'], 1) * 100:.1f}%'></i></div>{r['weight']:.1%}</td></tr>"
        for r in sorted(v["rows"], key=lambda r: -r["value"]))
    orders = ledger.orders(account)
    ord_rows = "".join(
        f"<tr><td>#{o['id']}</td><td>{o['created'][:10]}</td><td class='{'pos' if o['side'] == 'BUY' else 'neg'}'>{o['side']}</td>"
        f"<td><b>{o['ticker']}</b></td><td class='num'>{o['qty']:g}</td><td>{o['type']}</td><td class='num'>{o['trigger']:,.2f}</td>"
        f"<td class='num'>{(o['trigger'] / last[o['ticker']] - 1):+.1%}</td><td>{html.escape(o['note'] or '')}</td></tr>"
        if o["ticker"] in last else
        f"<tr><td>#{o['id']}</td><td>{o['created'][:10]}</td><td>{o['side']}</td><td><b>{o['ticker']}</b></td>"
        f"<td class='num'>{o['qty']:g}</td><td>{o['type']}</td><td class='num'>{o['trigger']:,.2f}</td><td></td>"
        f"<td>{html.escape(o['note'] or '')}</td></tr>" for o in orders)
    trades = ledger.trades(account)
    tr_rows = "".join(
        f"<tr><td>{t['ts'][:10]}</td><td class='{'pos' if t['side'] == 'BUY' else 'neg'}'>{t['side']}</td>"
        f"<td><b>{t['ticker']}</b></td><td class='num'>{t['qty']:g}</td><td class='num'>{t['price']:,.2f}</td>"
        f"<td class='num'>{t['qty'] * t['price']:,.0f}</td><td>{html.escape(t['note'] or '')}</td></tr>"
        for t in reversed(trades[-25:]))
    stats_html = ""
    if st["trades"]:
        b, w = st["best"], st["worst"]
        cells = [("Closed trades", f"{st['trades']} ({st['wins']} won, {st['losses']} lost)"),
                 ("Average win", f"{_usd(st['avg_win'], True)} ({st['avg_win_pct']:+.1%})"),
                 ("Average loss", f"{_usd(st['avg_loss'], True)} ({st['avg_loss_pct']:+.1%})"),
                 ("Profit factor", f"{st['profit_factor']:.2f}"),
                 ("Expectancy per trade", _usd(st["expectancy"], True)),
                 ("Best trade", f"{b['ticker']} {_usd(b['pnl'], True)} ({b['return']:+.1%})"),
                 ("Worst trade", f"{w['ticker']} {_usd(w['pnl'], True)} ({w['return']:+.1%})"),
                 ("Days held: winners / losers", f"{st['avg_days_winners']:.0f} / {st['avg_days_losers']:.0f}")]
        stats_html = "".join(f"<div class='st'><span>{k}</span><b>{val}</b></div>" for k, val in cells)
    unreal = {r["ticker"]: r["unrealized"] for r in v["rows"]}
    by_t = st["by_ticker"] if st["trades"] else pd.DataFrame(columns=["sum", "count"])

    summary = {"equity": v["equity"], "net_deposits": deposits, "profit": gain, "twr": mine["total"],
               "bench_twr": bench.get("total"), "max_dd": mine["max_dd"], "sharpe": mine["sharpe"],
               "win_rate": st.get("win_rate"), "profit_factor": st.get("profit_factor"), "trades": len(trades)}

    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(account)} · paper trader</title><style>
:root{{color-scheme:dark}} *{{box-sizing:border-box}}
body{{margin:0;background:{BG};color:{FG};font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,sans-serif}}
main{{max-width:1180px;margin:0 auto;padding:36px 22px 60px}} h1{{font-size:32px;margin:0}} h2{{font-size:20px;margin:34px 0 10px}}
.sub{{color:{MUTED};margin:4px 0 14px}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:18px 0}}
.kpi,.card{{background:{CARD};border:1px solid #1d2638;border-radius:12px;padding:12px 14px}}
.kpi span{{display:block;color:{MUTED};font-size:12px}} .kpi b{{display:block;font-size:20px;margin:2px 0}} .kpi small{{color:#69738a;font-size:11.5px}}
.pos{{color:{GREEN}}} .neg{{color:{RED}}} img{{width:100%;display:block}}
.two{{display:grid;grid-template-columns:1fr 1.15fr;gap:14px;margin-top:14px}} @media(max-width:900px){{.two{{grid-template-columns:1fr}}}}
.card{{overflow-x:auto}} table{{width:100%;border-collapse:collapse;font-size:13px}}
th{{color:{MUTED};font-weight:500;text-align:left;padding:5px 7px}} td{{padding:5px 7px;border-top:1px solid #1a2233;white-space:nowrap}}
.num{{text-align:right;font-variant-numeric:tabular-nums}} .heat td{{text-align:center;border:2px solid {CARD};border-radius:4px}}
.bar{{display:inline-block;width:60px;height:6px;background:#1a2233;border-radius:3px;margin-right:8px;vertical-align:middle}}
.bar i{{display:block;height:100%;background:{BLUE};border-radius:3px}}
.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:8px}}
.st{{background:{CARD};border:1px solid #1d2638;border-radius:10px;padding:9px 12px}} .st span{{display:block;color:{MUTED};font-size:12px}}
footer{{color:#69738a;margin-top:40px;font-size:12px;border-top:1px solid #1a2233;padding-top:14px}}
</style></head><body><main>
<h1>Paper trading · {html.escape(account)}</h1>
<p class="sub">Generated {datetime.now():%Y-%m-%d %H:%M} · since {acct['created'][:10]} · {len(trades)} trades ·
fee ${acct['fee']:.2f}/trade · {'synthetic offline prices' if prices.offline else 'prices from Yahoo Finance'}</p>
<div class="kpis">{kpis}</div>
<div class="card"><img alt="growth" src="data:image/png;base64,{growth_chart(perf, eq)}"></div>
<div class="two">
<div class="card"><img alt="allocation" src="data:image/png;base64,{allocation_chart(v['rows'], v['cash'], v['equity'])}"></div>
<div class="card"><img alt="pnl" src="data:image/png;base64,{pnl_chart(by_t, unreal)}"></div>
</div>
<h2>Open positions</h2>
<div class="card">{'<table><thead><tr><th>Ticker</th><th class="num">Qty</th><th class="num">Avg cost</th><th class="num">Price</th><th class="num">Value</th><th class="num">P/L</th><th class="num">P/L %</th><th class="num">Weight</th></tr></thead><tbody>' + pos_rows + '</tbody></table>' if pos_rows else 'No open positions.'}</div>
<h2>Open orders</h2>
<div class="card">{'<table><thead><tr><th>#</th><th>Placed</th><th>Side</th><th>Ticker</th><th class="num">Qty</th><th>Type</th><th class="num">Trigger</th><th class="num">From last</th><th>Note</th></tr></thead><tbody>' + ord_rows + '</tbody></table>' if ord_rows else 'No open orders.'}</div>
<h2>How you trade</h2>
<div class="stats">{stats_html or '<p class="sub">Close a position to see trade statistics.</p>'}</div>
<h2>Monthly returns</h2>
<div class="card">{_monthly_html(perf['index'])}</div>
<h2>Recent trades</h2>
<div class="card"><table><thead><tr><th>Date</th><th>Side</th><th>Ticker</th><th class="num">Qty</th><th class="num">Price</th>
<th class="num">Value</th><th>Note</th></tr></thead><tbody>{tr_rows}</tbody></table></div>
<footer>Equity is rebuilt daily from the trade log and closing prices. Returns are time-weighted, so deposits and
withdrawals don't distort them; the {BENCHMARK} line invests the same cash flows on the same days.
Paper trading only, not investment advice.</footer>
</main></body></html>"""
    return page, summary
