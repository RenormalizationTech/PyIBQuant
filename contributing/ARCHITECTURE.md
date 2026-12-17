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

## Open work

The version numbers and validation periods below are planning targets.
Prioritize paper-account reliability. Offline portfolio research can proceed
in parallel using frozen data and the existing multi-feed simulator.

### P0 — Settlement and recovery evidence

- **Settlement.** The [cash-release check](../docs/MANUAL_TESTING.md#paper-cash-release)
  verified the local release and broker limits. A one-time local check matched
  settled cash to the prior TWS forecast. Match the trades and fees to the
  broker statement and repeat the release check for the overnight exit.
- **Recovery.** Paper checks recovered a working order after a disconnect,
  reconstructed a missed cancellation and restored an overnight holding
  after restarting TWS. The strategy resumed explicitly and closed the
  position once. Verify a fill during disconnection separately.
- **Five consecutive sessions.** Continue the same run with a zero-share
  target. Confirm each session processes a new bar without another order.
  Record daily P&L baselines, remaining lifetime budget and reconciliation
  results. Keep dates, run IDs and session evidence in the private run log.

Offline research defaults to `funding_mode="immediate"` for compatibility.
Use `"cash"` for calendar-based delays. Neither mode permits borrowing.
Paper execution keeps the journal policy and fresh broker limits. Defer
immediate reuse in paper accounts until eligibility can be verified. A full
margin model would also need financing costs, maintenance and liquidation rules.

### 0.1 — Research and paper-trading foundation

- Define the public Python and CLI interfaces, versioning rules and migration
  policy for datasets, profiles, checkpoints and journals.
- Cover partial fills, delayed commissions, execution corrections and gaps
  in completed-order history with repeatable offline tests. Verify that replay
  counts each execution once and keeps ambiguous orders blocked. Record natural
  partial fills separately when they occur in paper trading.
- Review public Git history, author identities and GitHub-hosted artifacts.
  Check examples, parameters and manual procedures against the release candidate.
- Add a macOS installation check alongside Linux in release validation.
  Keep routine CI focused on Python 3.11 and 3.14, with one static check run.

**Release check.** Build a clean source archive and wheel with
[`tests/build_check.py`](../tests/build_check.py) in an environment with
wheel-building support. Inspect both for private files.
Install each in fresh macOS and Linux environments and reproduce the
[offline quickstart](../examples/quickstart_offline.py) and
[CSV round trip](../examples/csv_roundtrip.py) using the installed package.

### 0.2 — Multi-day reliability and portfolio research

- Extend the P0 recovery checks to automatic reconnection and reconciliation.
  Keep execution paused until explicit resume.
- Exercise the [rebalance check](../examples/paper_rebalance_check.py) with
  a preexisting test holding. Verify the sale and resulting cash and position
  before the next purchase. The December run started flat.
- Exercise opens, closes, early closes, holidays and fills during disconnection
  with replayable fixtures. Review the settlement calendar before a trade or
  settlement falls outside its current 2026–2027 bounds. Preserve the policy
  version for existing journals.
- Extend [portfolio simulation](../docs/BACKTESTING.md) with target weights,
  scheduled rebalancing, turnover and benchmark-relative return and risk.
  Specify how missing bars, whole-share rounding, cash constraints and costs
  affect each rebalance.

**Milestone check.** Reconcile each session with no unexplained differences
in orders, positions, cash or fees. Demonstrate that a restart cannot duplicate
an order. Reproduce a multi-symbol example against hand-calculated holdings,
cash, costs and benchmark returns.

### 0.3 — Concurrent strategies and walk-forward evaluation

- Coordinate strategies sharing one paper account and journal. Define how
  to allocate cash and handle overlapping symbols. Test simultaneous orders,
  insufficient funds, shared stops, restarts and ownership conflicts.
- Extend the [strategy lab](../docs/STRATEGY_LAB.md) with rolling training
  and evaluation windows, parameter optimization and sensitivity analysis.
  Use established numerical libraries. Freeze each selection before opening
  its evaluation window and retain the full set of trials.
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

### Deferred work

Design a general provider contract before broadening Yahoo preview scope.

Further development of the optional PyArrow/Parquet cache is deferred.
Keep local JSON save and load as the standard research workflow for the
modest datasets we expect. Revisit caching if repeated historical requests
or retries of interrupted downloads become a frequent bottleneck.
