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

Further development of the optional PyArrow/Parquet cache is deferred.
Keep local JSON save and load as the standard research workflow for the
modest datasets we expect. Revisit caching if repeated historical requests
or retries of interrupted downloads become a frequent bottleneck.

- Design a general provider contract before broadening Yahoo preview scope.
- Extend evidence for natural partial fills and later-date cash release.
- Expand execution-correction normalization and completed-order coverage.
- Validate recovery with working paper orders after a disconnect.
- Review settlement-calendar coverage before using dates outside its bounds.
- Review public Git history, author identity metadata and GitHub-hosted artifacts.
- Build fresh release artifacts and verify their contents before distribution.
- Keep examples, parameter definitions and manual checks aligned with the API.
