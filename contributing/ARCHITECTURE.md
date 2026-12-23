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
common order budgets and stops. Recovery leaves execution paused.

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

### Strategy research on 0.1.0

Start with standalone studies. Record bugs and workflow friction as they
arise, fix correctness issues promptly and move shared helpers into the
library when multiple strategies need them. Let accumulated improvements
and user feedback determine the scope and timing of 0.2.0.

1. Compare equal weights with momentum-based weights on a frozen set of
   daily ETF bars. Use the same monthly rebalance dates, benchmark, costs
   and funding assumptions. Report price returns excluding dividends.
   Start with the [portfolio example](../examples/portfolio_rebalance.py)
   and independently verify holdings, cash, costs and benchmark returns.
2. Compare momentum and mean reversion. Save input fingerprints, settings
   the trial count and all training scores. Freeze the selection before
   opening the holdout.
3. Extend the [holdout example](../examples/compare_holdout.py) into a
   walk-forward tutorial. Use rolling or expanding training windows and
   non-overlapping tests. Preserve provenance and calendar checks when
   slicing dates. Reset cash and positions for each test. Allow
   indicator warm-up without orders or performance attribution. Verify
   that future data cannot change earlier selections. Keep parameter
   search in user code and defer a dedicated API until examples need it.
4. Test sensitivity to fees, slippage and risk limits on training data.
   Label any post-holdout analysis as exploratory. For promising
   strategies, [compare simulation and paper fills](../docs/COMPARISON.md).
   Set tolerances in advance, evaluate cost estimates on later fills and
   flag missing prices or fees.

Offline research defaults to `funding_mode="immediate"`. For delayed
settlement, use [cash mode](../docs/RESEARCH.md#offline-funding) with a
policy covering all trades and settlements. Outside the default 2026–2027
calendar, supply a policy with the closures and settlement lags in
effect for the study period. Neither mode permits borrowing.

### Paper trading safeguards

Offline studies can proceed independently. Keep paper orders opt-in and
add regression tests for changes to broker behavior.

- **Before unattended runs**, implement and test automatic reconnection
  after a fill during a disconnect. Reconcile the order without duplicating it and
  stay paused until explicit resume. Reconcile positions, orders, cash
  and fees after each session.
- **Before automated portfolio rebalancing**, run the
  [rebalance check](../examples/paper_rebalance_check.py) with an existing
  holding. Verify the sale, cash and position before buying again.
- **Before concurrent use**, test two strategies sharing a paper account
  and journal for a full session. Define cash allocation and overlapping
  symbol rules. Test simultaneous orders, insufficient funds, shared stops
  and restarts. Attribute each fill to one run, enforce account limits and
  prevent either strategy from canceling the other's orders.
- Maintain tests for opens, closes, early closes and holidays. Review the
  calendar before settlement dates exceed 2027. Preserve existing journal
  policies and fresh broker limits. Defer immediate reuse of paper proceeds
  until eligibility can be verified. A margin model would also need financing
  costs, maintenance and liquidation rules.

### Local research and monitoring interface

- Extend the [dashboard](../docs/DASHBOARD.md) with portfolio totals, per-run
  execution history and side-by-side portfolio simulation and paper results.
- Browse local JSON and CSV datasets, including coverage, provenance and
  integrity checks. Preview and validate strategy settings, then export a
  profile for a future run. Keep the monitoring server read-only.

**Milestone check.** Use offline desktop and mobile browser tests to trace
a portfolio result back to its fills and datasets. Verify that invalid
profiles are rejected and that the interface cannot modify a running strategy
or transmit an order.

### Release checks and path to 1.0

Before each release, review public history, authorship, artifacts, release
notes and the [upgrade policy](../docs/COMPATIBILITY.md). Run the
[build check](../tests/build_check.py) and verify the offline quickstart
and CSV round trip on clean macOS and Linux installs. Keep routine CI on
Python 3.11 and 3.14. Keep broker statements and account records private.

For 1.0, complete the following checks.

- Verify compatibility with earlier releases using saved datasets, profiles,
  checkpoints and journals. Document migrations and deprecations.
- Publish reproducible tutorials for acquisition, offline research, backtesting,
  paper execution and recovery. Validate package installation through TestPyPI
  before publishing the reviewed release to PyPI.

**Release check.** Repeat the five-session reliability exercise with at
least two strategies. Reconcile every session, review a redacted evidence
summary and run the offline tutorials from clean macOS and Linux installs.
Keep broker-dependent checks explicit and separate from offline CI.

### Extended-hours paper trading (unscheduled)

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
