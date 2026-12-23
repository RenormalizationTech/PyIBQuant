# Changelog

## 0.1.0

PyIBQuant brings market data, backtesting and experimental IBKR paper
trading into one Python workflow. Start with the [offline example](README.md#run-your-first-backtest).
Install from source with Python 3.11+ on macOS or Linux. The base package
has no third-party dependencies.

### Research

- Download historical bars, inspect quotes and align multiple instruments.
  Preserve data and provenance in JSON or CSV with a metadata sidecar.
- Backtest equities and selected options with explicit costs and next-open
  fills. Choose immediate reuse of proceeds or delayed cash settlement.
- Rebalance [daily equity portfolios](docs/BACKTESTING.md#rebalance-a-portfolio)
  and compare returns, turnover and tracking error with a benchmark.

### Paper trading

- Inspect accounts and recorded orders from the CLI or dashboard.
  Sending paper orders requires explicit opt-in.
- Reuse completed-bar strategies, reconcile fills and commissions, and
  restore paused runs with the original order budget after a disconnect.

### Limits and upgrades

- No real-money execution, short selling or margin model. Paper execution
  is limited to regular hours. Extended-hours bars are available separately.
- The default settlement calendar covers 2026–2027. Existing paper journals
  retain their policy. Simulated fills cannot establish live execution quality.
- [Dataset and collection versions](docs/COMPATIBILITY.md) must be integers.
  Valid version 1 files remain readable.

## 0.1.0.dev1

Development snapshot; no stable release is implied.

- Add IBKR historical equity/ETF data with fixed bounds, sequential paging,
  pacing, explicit partial failures, exports and optional Parquet caching.
- Add an optional Yahoo Finance daily US stock/ETF preview without TWS.
- Add frozen datasets/collections, integrity fingerprints, quality reports,
  calendar assertions and exact-timestamp alignment.
- Add returns/SMA helpers, descriptive daily correlations and intraday increment studies.
- Add daily equity and selected intraday option backtests with explicit synthetic
  next-open execution, costs and retained input/settings provenance.
- Add a strategy-callback simulator with completed-bar views, shared USD cash,
  whole long quantities, market-order cancellation and replaceable fill models.
- Add option discovery, selected-option history, stock/option quote snapshots and
  independently owned streams with explicit gap/generation evidence.
- Add read-only paper accounts, durable journals, account/strategy reports,
  bounded experimental orders, exact-ID cancellation and restart reconciliation.
- Add versioned local settlement funding, owned-position exits, bounded SMA
  equity/option runners and explicit cross-session recovery.
- Add user guides, an offline walkthrough, Yahoo examples, a strategy lab and a
  searchable GitHub Pages documentation build with left-side navigation.
- Add a backtesting guide and an intraday SPY range-reversion example with fixed
  and scaled position rules.
- Separate contributor instructions from user documentation and remove personal
  session narratives and actual run/check identities from current public files.
