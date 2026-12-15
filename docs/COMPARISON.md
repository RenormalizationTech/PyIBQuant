# Comparing simulation and paper runs

## Choose a rule on training data

Run this exercise from the project root after installing PyIBQuant. It uses
invented one-minute bars and needs no IBKR connection.

```bash
python examples/compare_holdout.py
```

The example trains on January 5, 2026, and evaluates the winning rule once on
January 6. Both periods start at 14:30 UTC and contain twelve minutes of data.
The rules use a three-bar moving average and three-period momentum, respectively.
Both target up to two shares. Every experiment starts flat with USD 1,000 and
models a USD 0.25 commission per fill plus five basis points of adverse slippage
at the next eligible open. Open holdings retain their final mark.

| Experiment | Final equity (USD) |
| --- | ---: |
| Training, above SMA | 1,008.94 |
| Training, momentum | 1,004.94 |
| Holdout, above SMA | 984.25 |

The script chooses the greatest final training equity, breaking ties in candidate
order. It resets positions, cash, warmup and callback state before the holdout.
The winning rule loses money on the unseen fixture. Use the JSON files in
`charts/holdout/` to trace the orders, fills, strategy settings and input
fingerprints. Changing the rule after seeing the holdout requires another
untouched period for independent evaluation.

## Compare an experiment with a paper run

For your own data, simulate the same instrument and period as an existing paper
execution run. Save the result with `SimulationResult.save()`. Keep the strategy
version, sizing, signal interval, warmup and starting position consistent. Find
the exact run ID in your [paper report](PAPER_TRADING.md). Use the simulation for
that instrument and avoid pairing the synthetic DEMO exercise with a broker run.

```bash
python examples/compare_paper.py --simulation charts/replay.json \
  --journal charts/paper/strategy.sqlite3 --run-id YOUR_RUN_ID \
  --output charts/paper/comparison.html
```

The command reads an existing journal offline, prints the comparison as JSON
and embeds it in the HTML report. For a multi-account journal, select one with
`--account`. Use a separate output location for the HTML and companion CSVs.
Regenerate the report after late fills, fees or marks arrive.

The Python API accepts a simulation result or the parsed contents of its saved
JSON. Select the paper row from `run_reports()` or `payload()["runs"]`.

```python
import json
from pathlib import Path

from pyibquant.comparison import compare_run
from pyibquant.trading.offline import load_account
from pyibquant.trading.run_performance import run_reports

events, snapshot = load_account("charts/paper/strategy.sqlite3")
runs = run_reports(events, snapshot)
selected = next(row for row in runs if row["run_id"] == "YOUR_RUN_ID")
simulation = json.loads(Path("charts/replay.json").read_text(encoding="utf-8"))
comparison = compare_run(simulation, selected)
for warning in comparison["warnings"]:
    print(warning)
for row in comparison["metrics"]:
    print(row["metric"], row["simulation"], row["paper"], row["difference"])
```

## Interpret the differences

- Every difference is paper minus simulation. The report compares full periods.
  Simulation timestamps describe the event clock. Paper timestamps describe
  journal receipt times through the last recorded run update or valuation.
  Check the dates and warnings before interpreting differences.
- Net P&L compares final simulated equity minus starting cash with the selected
  run's attributed net P&L in USD. Open paper positions use last observed marks.
  Prices, timestamps and cost assumptions may differ between environments.
- Execution counts include partial fills individually. Buy and sell VWAP weight
  prices by executed quantity on each side. An option VWAP is the quoted premium
  per unit. The multiplier enters the dollar P&L calculation.
- Missing fees or marks can leave net P&L unknown. Unreconciled paper reports
  suppress all paper totals and differences. JSON `null` indicates an unavailable
  value, including a VWAP for a side with no executions.
- Use one traded instrument per simulation. Observation runs and conflicting
  contract IDs are rejected. Options require an exact contract ID. Equity
  matches without an ID produce a warning. Review any strategy identity warnings
  and check the selected periods manually. Aggregate differences alone cannot
  establish that an order would have filled at a particular price.
