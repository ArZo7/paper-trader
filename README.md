# Paper Trader

[![CI](https://github.com/ArZo7/paper-trader/actions/workflows/ci.yml/badge.svg)](https://github.com/ArZo7/paper-trader/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

Practise trading from your terminal with fake money and real prices, then find out honestly whether you're any good.
Paper Trader keeps a proper ledger (FIFO lots, fees, deposits, pending orders) in one SQLite file. It rebuilds
your daily equity from the trade log and scores you against simply buying SPY with the same money on the same days.

![Dashboard](docs/dashboard.png)

*The built-in demo account on real prices: a year of momentum-rotation trades. Profitable (+$1,963), but it
trailed SPY by 1.75% with a 31% win rate. Winners ran (+31% average) and losers were cut (−14%), and that alone
kept it positive. This is the kind of answer the tool is built to give.*

## Quick start

```bash
pip install -e .                       # or: pip install -r requirements.txt

paper-trader demo                      # build a demo account from a year of real prices
paper-trader report -a demo --open     # the dashboard above

paper-trader init --cash 100000 --fee 1
paper-trader buy NVDA 10               # fills at the live price
paper-trader buy AAPL --dollars 5000   # or --pct 10 (of equity)
paper-trader sell MSFT 5 --stop 400    # pending stop order
paper-trader check                     # fill pending orders from daily bars
paper-trader portfolio
```

No network? Add `--offline` to anything. It switches to deterministic synthetic prices that are correlated with a
synthetic market, so every feature still works.

## Commands

| Command | What it does |
|---|---|
| `init --cash 100000 --fee 1` | Create an account (`-a NAME` for several accounts) |
| `buy` / `sell TICKER [QTY]` | Market fill at the live price, or `--price`. Size with `--dollars` / `--pct`. `sell X` alone closes the position |
| `buy` / `sell ... --limit P` / `--stop P` | Place a pending order (`--expires YYYY-MM-DD`, default good till cancelled) |
| `check` | Fill pending orders against the daily bars since they were placed |
| `orders [--all]`, `cancel ID` | Manage pending orders |
| `deposit` / `withdraw AMOUNT` | External cash flows (`--date` to backdate) |
| `portfolio` (`pf`) | Positions, unrealized and realized P&L, weights |
| `history` | Trade log |
| `perf` | Time-weighted return, volatility, Sharpe, drawdown vs SPY; beta, alpha, information ratio |
| `stats` | Win rate, profit factor, expectancy, best and worst trades, holding times, P&L by ticker |
| `report [--open]` | Self-contained HTML dashboard |
| `export` / `import FILE` | CSV of trades (`date,side,ticker,qty,price[,fee,note]`); deposits and withdrawals are rows with side `DEPOSIT`/`WITHDRAW` and the amount as `price` |
| `watch [add/rm TICKERS]` | Watchlist with daily moves |
| `demo` | Build a demo account |
| `snapshot`, `chart` | Manual equity snapshots and chart (still supported) |

```
$ paper-trader perf -a demo
Account 'demo'  2025-12-12 → 2026-12-11  (261 trading days)
Equity $106,963.45   net deposits $105,000.00
                             You       SPY
Time-weighted return      +1.70%    +3.45%
Annualised                +1.71%    +3.46%
Volatility                11.77%    15.09%
Sharpe (rf=0)               0.20      0.29
Max drawdown             -10.73%   -11.46%
Best day                  +2.41%    +4.71%
Worst day                 -3.14%    -4.41%
Beta 0.47   correlation 0.61   alpha +0.23%/yr   information ratio -0.17

$ paper-trader stats -a demo
Closed trades 13  (4 won, 9 lost)   win rate 31%
Average win  +4,611.50 (+30.7%)   average loss -1,995.83 (-13.8%)
Profit factor 1.03   expectancy +37.20/trade   total +483.55
Days held: winners 155, losers 70
```

## How it works

**Ledger.** Trades, cash flows, orders and a watchlist live in SQLite (`~/.paper_trader.db`, or `--db` /
`$PAPER_TRADER_DB`). Positions come from replaying trades with FIFO lots, with fees folded into cost basis and
proceeds. You can't short or overdraw. Backdated trades and imports replay the *whole* history in time order, so a
sell can never land before its buy and cash never goes negative on any day. A bad import changes nothing.

**Orders.** Fills come from daily OHLC bars, the way a broker would fill them:

| Order | Fills when | At |
|---|---|---|
| Buy limit | low ≤ limit | the limit, or the open if it gapped below (better) |
| Sell limit | high ≥ limit | the limit, or the open if it gapped above |
| Buy stop | high ≥ stop | the stop, or the open if it gapped above (slippage) |
| Sell stop | low ≤ stop | the stop, or the open if it gapped below (slippage) |

Only bars *after* the day the order was placed count. Orders that would overdraw are marked `rejected`, not silently
dropped.

**Performance.** Equity is rebuilt for every business day from the ledger and historical closes, so no cron job is
needed. Returns are **time-weighted**, so a deposit is not a gain. The benchmark gets *the same cash flows on the same
days* in SPY, so "did I beat the market?" is a fair comparison.

**Trade stats** match sells to buys FIFO. A sell that closes several lots counts as one decision.

## Library

```python
from paper_trader.ledger import Ledger
from paper_trader.quotes import Prices
from paper_trader import analytics as an

L = Ledger("my.db")
eq = an.equity_history(L, "main", Prices())        # daily equity, cash, flows, SPY benchmark
an.performance(eq)["mine"]                         # total, cagr, vol, sharpe, max_dd...
an.trade_stats(an.round_trips(L.trades("main")))
```

## Tests

```bash
pip install -e ".[dev]"
pytest        # 30 tests, fully offline
ruff check .
```

The tests cover FIFO accounting, fees, every order type including gap fills, fills after placement only, expiry and
rejection, backdating that would short or overdraw, atomic CSV import, time-weighted returns that ignore deposits,
round-trip stats, deterministic synthetic prices, and every CLI command end to end.

## Limitations

- Fills use daily bars and unadjusted prices. Dividends aren't credited, and splits after a trade need a manual fix.
- Market orders fill at the last price (delayed outside market hours). There's no slippage or partial fill model beyond gaps.
- Long only (no shorting, no margin, no options).

> Paper trading only, not investment advice.

MIT © 2026 Arya
