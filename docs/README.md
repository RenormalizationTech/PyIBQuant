# PyIBQuant

Start with the [quick start](QUICKSTART.md) to run a synthetic example offline.
You can then connect to IBKR for historical bars or use the optional
[Yahoo Finance preview](YAHOO.md) for daily charts. Yahoo previews cannot
serve as inputs to the strict backtest APIs.

## From research to a paper account

1. **Test a rule.** Follow the [backtesting guide](BACKTESTING.md), then
   [compare training and holdout results](COMPARISON.md).
2. **Check the assumptions.** Use the [validation checklist](STRATEGY_LAB.md)
   to review data quality, timing and costs. Simulated fills cannot predict execution quality.
3. **Prepare a paper run.** Read the [operating guide](WORKFLOWS.md) for account
   checks, funding and recovery. Learn how to [reuse a completed-bar rule](PROGRAMMABLE_PAPER.md).
4. **Review the run.** Open the [live dashboard or exported report](DASHBOARD.md).
   Use the [manual checks](MANUAL_TESTING.md) to diagnose failures.

Paper orders require explicit opt-in. Stopping a runner leaves filled positions
open. Real-money trading is unsupported.

## API reference

- [Compatibility and upgrades](COMPATIBILITY.md)
- [Market data, quotes and datasets](API.md)
- [Research and simulation](RESEARCH.md)
- [Paper accounts, orders and runners](PAPER_TRADING.md)

## How the pieces fit

```text
Market (connected) ──bars()──> BarSeries (mutable, optionally live)
                                  │
                         BarDataset.from_series()
                                  │
                                  v
                         BarDataset (frozen, offline)
                                  │
                     backtest_equity() / backtest_option()
                     simulate() / simulate_portfolio()

Market.datasets() ──> BarDatasetCollection ──align()──> AlignedData
Market.quote() / stream_quote() ──> Quote (separate from historical bars)
PaperBroker ──> account snapshots, journal, EquityRunner / OptionRunner
```

A **bar** contains open, high, low, close and volume (OHLCV) for one interval.
A **series** can change as callbacks arrive. A **dataset** freezes rows and their
provenance (source, contract, request and download metadata) for reuse.
A **collection** gives datasets your own labels, such as `apple` or `benchmark`.
A **quote** contains independently received bid/ask/last fields; it is not a bar.

Examples marked **offline** need only Python and this package. **IBKR data**
examples need the official SDK and logged-in TWS/Gateway. **Paper execution**
examples can send orders when explicitly enabled. Documentation work and offline
tests do not require running any broker integration checks.

In signatures, `*` means following arguments must be passed by name. `None` means
an absent value, not zero. Paths are relative to your current working directory
unless stated otherwise. Commands assume the repository root and an activated
virtual environment. Generated examples use the Git-ignored `charts/` directory.

