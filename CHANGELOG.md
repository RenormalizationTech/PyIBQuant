# Changelog

## Unreleased

- Simulate scheduled daily equity portfolios with whole shares, trading costs,
  turnover, benchmark returns and tracking error.
- Document public interfaces and upgrade rules. Dataset and collection readers
  now require integer version markers, consistent with CSV metadata.
- Test recovery of multiple partial fills, delayed fees and corrected executions
  across reconnects and restarts.
- Add optional delayed cash settlement to offline equity, option and multi-feed
  simulations. Immediate reuse remains the default. Paper funding limits are unchanged.
  Results record the funding mode and settlement policy. Check `available_cash`
  on portfolios and curve points or `final_available_cash` in metrics.
- Add a read-only two-session paper settlement check and offline coverage for
  restoring an overnight holding with delayed fees.
- Import and export CSV files for individual bar datasets and named collections.
  Optional JSON metadata files preserve provenance and let you verify that the
  CSV and its metadata still match.
- Request bounded intraday stock and ETF bid, ask and midpoint bars. Preserve
  optional trade counts in frozen datasets, alignment and the historical cache.
- Add a Berkshire research example covering liquidity, lead-lag correlations,
  exceptional moves and the time it takes price gaps to close.

- Share completed-bar targets between equity simulation and paper runners.
  Restore versioned callback settings and state from run checkpoints.
- Add selected long-option breakout and reversal rules, premium limits and
  persistent exit signals.
- Add optional spread and price caps. Enforce submission stops and daily
  budgets across runs sharing a journal.
  Reconcile revised executions and recover paused after a connection failure.
- Inspect preflight and journal status from the CLI. Compare simulations with
  attributed runs and inspect execution markers on the paper dashboard.
- Separate the live dashboard from exported HTML reports. Add a one-share
  AAPL paper round trip that checks commissions and post-fill P&L on both legs.
- Run offline tests on Python 3.11 and 3.14 in CI, with Ruff and mypy on 3.11.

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
