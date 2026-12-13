# Changelog

## Unreleased

### Fixed
- `export` now includes deposits and withdrawals (side `DEPOSIT`/`WITHDRAW`), so `import` rebuilds an account exactly.
- A mistyped `--date` gives a clear message instead of a traceback.

## 1.0.0 — 2026-12-12

### Added
- **Pending orders**: `buy AAPL 10 --limit 180`, `sell NVDA 20 --stop 150`, optional `--expires`. `check` fills them
  against daily OHLC bars like a broker would (gaps fill at the open, so stops can slip), only on bars after the
  order was placed. `orders`, `cancel`.
- **Deposits and withdrawals** (`deposit`, `withdraw`), with time-weighted returns so cash flows don't count as performance.
- **Equity history rebuilt from the ledger** using historical closes. No cron snapshots are needed.
- **Benchmark**: the same cash flows invested in SPY on the same days, with beta, correlation, alpha and information ratio (`perf`).
- **Trade statistics** from FIFO round trips: win rate, average win/loss, profit factor, expectancy, best/worst trade,
  holding time for winners vs losers, P&L by ticker (`stats`).
- **HTML dashboard** (`report --open`): KPIs, return vs SPY with drawdown, allocation, P&L by ticker, positions, open
  orders, trade stats, monthly returns heatmap, recent trades.
- **Position sizing**: `--dollars 5000` or `--pct 10` (percent of equity); `sell TICKER` with no quantity closes the position.
- **Backdated trades** (`--date`, with `--price`) and **CSV import/export**. Every backdated change replays the whole
  account, so cash and holdings can never go negative at any point in time. Import is all-or-nothing.
- **Demo account** (`demo`): a year of momentum-rotation trades on real prices (or `--offline` synthetic prices).
- Offline price source with deterministic, market-correlated synthetic OHLC bars.
- 20 new tests (30 total), ruff, GitHub Actions on Python 3.10–3.12, MIT licence.

### Changed
- `portfolio` total return is now measured against net deposits, not just starting cash.
- Trades are ordered by time, then id (needed for backdating).

## 0.1.0

- SQLite ledger, FIFO P&L, live quotes, watchlist, snapshots and equity chart.
