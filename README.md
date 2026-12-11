# Paper Trader

Practise trading from your terminal with fake money and real Yahoo Finance prices. Everything lives in one SQLite file.

```
$ paper-trader portfolio
Account 'main'
Ticker         Qty    Avg cost       Price         Value           P/L    P/L %  Weight
MSFT            20      470.05      478.10      9,562.00       +161.00    +1.7%   19.0%
NVDA            30      182.53      190.20      5,706.00       +230.25    +4.2%   11.3%

Cash                $35,247.00
Market value        $15,268.00
Equity              $50,515.00   total return +1.03%
Unrealized             +$391.25
Realized               +$123.75
```
_(Illustrative output.)_

## Setup

```bash
pip install -e .          # installs the `paper-trader` command
paper-trader init --cash 100000 --fee 1
```

## Commands

| Command | What it does |
|---|---|
| `buy NVDA 10` | buy at the live price (or `--price 182.5`) |
| `sell NVDA 4 --note "took profit"` | sell; no shorting, FIFO lots |
| `portfolio` / `pf` | positions, P&L, weights, total return |
| `history` | full trade log |
| `watch add AAPL MSFT` / `watch` / `watch rm AAPL` | watchlist with today's move |
| `snapshot` | save today's equity (run it daily from cron) |
| `chart` | equity curve PNG from your snapshots |
| `accounts` | list accounts |

Global flags: `--account/-a NAME` for several portfolios, `--db PATH` (default `~/.paper_trader.db` or `$PAPER_TRADER_DB`), `--offline` to skip price lookups.

Daily snapshot with cron (weekdays 22:15):

```
15 22 * * 1-5  /path/to/.venv/bin/paper-trader snapshot
```

## Accounting

- Cash = starting cash − buys − fees + sells.
- Open positions use FIFO lots; the trade fee is folded into the cost of a buy and deducted from a sell's proceeds.
- Realized P&L comes from closed lots; unrealized from live price vs remaining cost.

Tests: `pip install pytest && pytest`

> For practice only. No real orders are ever sent anywhere.
