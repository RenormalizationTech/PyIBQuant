# Architecture and roadmap

[User guides](../docs/README.md) · [Development checks](../CONTRIBUTING.md)

## Design goals

Keep market-specific logic in PyIBQuant, including contract resolution,
trading sessions, market data validation, portfolio accounting and execution.
Use established Python libraries for general numerical and statistical work.
The [Berkshire study](../examples/BRK_study/README.md) shows how to combine
PyIBQuant's timestamp alignment with NumPy and pandas for regression and
event analysis.

Download only the instruments and ranges an experiment needs. Preserve source
metadata, settings and input fingerprints so another researcher can repeat it.
Yahoo daily previews lack the provenance required for strict backtests.
Keep strategy decisions independent of broker transport and make simulated
execution costs explicit. Real-money execution is outside the project scope.

## Architecture and contracts

`Market.ibkr()` owns a data-only provider connection. Optional SDK imports stay
lazy. `BarSeries` is mutable and supports live updates; `BarDataset` and
`BarDatasetCollection` freeze rows with provenance and integrity digests for
offline use. Fixed historical ranges use inclusive start/exclusive end bounds,
sequential paging and explicit partial-download failures.

Research functions and simulators consume frozen inputs without broker calls.
The general simulator supplies completed-bar histories to `Strategy.on_bar()` and
executes market orders at eligible supplied opens. USD cash, whole quantities,
long-only positions and explicit cost models define its current scope.

`PaperBroker` owns a separate paper-only connection and durable SQLite journal.
The broker defaults to read-only. Unknown sends, missing execution evidence and
funding/ownership conflicts require explicit reconciliation. The funding ledger
uses versioned bounded settlement policies; existing journals retain their policy.

`EquityRunner` and `OptionRunner` drive bounded target strategies from
live one-minute underlying bars. Process restore is paused and retains identity,
order budgets and limits. Later-date resume requires explicit session handling.
Custom callbacks use `CompletedBarStrategy`. Supply the same version, settings
and initial state when restoring. Share a journal across runners to enforce
common order budgets and stops. Recovery reconnects into a paused state.

## Preserve these boundaries

- Never turn unavailable prices, balances, fees or P&L into confirmed zeroes.
- Keep observed receipt times distinct from exchange times and bar finality.
- Do not treat completed request windows as a verified exchange calendar.
- Preserve exact contract identity, option multiplier and price source.
- Keep order submission, terminal evidence, cancellation and attribution separate.
- Never reuse a failed/uncertain send as a reason to create a replacement order.
- Keep private integration journals and recovery evidence outside source archives.

## Paper trading validation for 0.1.0

- **Settlement.** The [cash-release check](../docs/MANUAL_TESTING.md#paper-cash-release)
  verified both the initial sales and the overnight exit. Settled cash
  matched the prior TWS forecasts. The broker statement confirmed
  trades, fees and ending settled cash. Individual settlement dates were
  checked through TWS observations, not itemized in the statement.
- **Recovery.** Paper checks recovered a working order after a disconnect,
  reconstructed a missed cancellation and restored an overnight holding
  after restarting TWS. The strategy resumed explicitly and closed the
  position once.
- **Five verified sessions completed.** One saved strategy ran on five
  distinct trading dates with one missed session recorded. The final two
  observations blocked order submission. After the gap, the runner restored
  the original budget, renewed its daily P&L baseline and processed a new bar.
  For future checks, count only dates with reconciled positions, orders,
  fees and a verified decision. Keep evidence private.

## Open work

The version numbers and validation periods below are planning targets.
Prioritize paper-account reliability. Portfolio research can proceed
in parallel on frozen datasets.

Offline research defaults to `funding_mode="immediate"` for compatibility.
Use `"cash"` for calendar-based delays. Neither mode permits borrowing.
Paper execution keeps the journal policy and fresh broker limits. Defer
immediate reuse in paper accounts until eligibility can be verified. A full
margin model would also need financing costs, maintenance and liquidation rules.

### 0.1 — Release checks

- Review public history, author identities and hosted artifacts. Check the
  [release notes](../CHANGELOG.md#010), examples and [upgrade policy](../docs/COMPATIBILITY.md).
- Build and inspect both packages with [the build check](../tests/build_check.py).
  Verify fresh macOS and Linux installs using the offline quickstart and CSV
  round trip. Keep routine CI on Python 3.11 and 3.14.
- Keep the statement reconciliation and supporting account records private.

### 0.2 — Multi-day reliability and portfolio research

- Verify a fill during a paper disconnect. Reconnect automatically,
  reconcile the original order and keep execution paused until explicit resume.
- Exercise the [rebalance check](../examples/paper_rebalance_check.py) with
  a preexisting test holding. Verify the sale and resulting cash and position
  before the next purchase.
- Keep regression coverage for opens, closes, early closes and holidays.
  Review the settlement calendar before a trade or settlement falls outside
  its current 2026–2027 bounds. Preserve the policy
  version for existing journals.
- Repeat [portfolio validation](../docs/RESEARCH.md#scheduled-portfolios)
  on additional frozen datasets with different costs and rebalance dates.

**Milestone check.** Reconcile each session with no unexplained differences
in orders, positions, cash or fees. Demonstrate that a restart cannot duplicate
an order. Check a frozen historical portfolio against independently
calculated holdings, cash, costs and benchmark returns.

### 0.3 — Concurrent strategies and walk-forward evaluation

- Coordinate strategies sharing one paper account and journal. Define how
  to allocate cash and handle overlapping symbols. Test simultaneous orders,
  insufficient funds, shared stops, restarts and ownership conflicts.
- Extend the [holdout example](../examples/compare_holdout.py) into a
  walk-forward tutorial using rolling or expanding training windows and
  non-overlapping test periods. Save all training scores and freeze the
  winner before each test. Reset cash and positions between tests and
  report each period separately.
- Add reusable date slicing that preserves dataset provenance and calendar
  checks. Allow earlier bars to warm up indicators without generating orders
  or contributing to performance. Keep parameter search in user code.
  Defer a dedicated walk-forward API until multiple examples need it.
- Use [simulation and paper comparisons](../docs/COMPARISON.md) to estimate
  commissions and slippage from attributed fills. Set error tolerances before
  evaluation, then report prediction errors on later fills and identify
  observations with missing prices or fees.

**Milestone check.** Run two paper strategies together for a full session.
Attribute every strategy fill to one run, enforce account limits and verify that neither
runner can cancel the other's orders. Reproduce the out-of-sample results
from saved inputs and show that changing future data cannot alter earlier
selections.

### 0.4 — Local research and monitoring interface

- Extend the [dashboard](../docs/DASHBOARD.md) with portfolio totals, per-run
  execution history and side-by-side portfolio simulation and paper results.
- Browse local JSON and CSV datasets, including coverage, provenance and
  integrity checks. Preview and validate strategy settings, then export a
  profile for a future run. Keep the monitoring server read-only.

**Milestone check.** Use offline desktop and mobile browser tests to trace
a portfolio result back to its fills and datasets. Verify that invalid
profiles are rejected and that the interface cannot modify a running strategy
or transmit an order.

### 1.0 — Stable public release

- Verify compatibility with earlier releases using saved datasets, profiles,
  checkpoints and journals. Document migrations and deprecations.
- Publish reproducible tutorials for acquisition, offline research, backtesting,
  paper execution and recovery. Validate package installation through TestPyPI
  before publishing the reviewed release to PyPI.

**Release check.** Repeat the five-session reliability exercise with at
least two strategies. Reconcile every session, review a redacted evidence
summary and run the offline tutorials from clean macOS and Linux installs.
Keep broker-dependent checks explicit and separate from offline CI.

### Extended-hours paper trading — after 0.1, unscheduled

[Extended-hours data](../docs/PAPER_TRADING.md#trading-hours) is already
available. Keep regular-session execution as the default. Require separate
opt-in for premarket and after-hours paper limit orders on eligible equities.
Check instrument eligibility, provider session times, quote freshness and
spreads before submission. Test session transitions, cancellations, restart
recovery and daily risk limits in simulation and paper trading.

Treat overnight execution separately. Verify routing, trading-date rollover
and settlement before enabling it. Holding a position overnight requires
no change to execution hours.

### Deferred work

Design a general provider contract before broadening Yahoo preview scope.

Further development of the optional PyArrow/Parquet cache is deferred.
Keep local JSON save and load as the standard research workflow for the
modest datasets we expect. Revisit caching if repeated historical requests
or retries of interrupted downloads become a frequent bottleneck.
