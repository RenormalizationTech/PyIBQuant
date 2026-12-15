# Monitor paper trading

Run the [paper workflow](WORKFLOWS.md) to start an observer. Open the localhost
URL printed by `examples/paper_account.py` or `examples/paper_strategy.py`.
The strategy example registers its runner so the dashboard shows its local
status. An account observer on its own shows the last journaled status, which
can outlive a crashed process.

The browser reads account snapshots and journal entries. Only the Python
process can operate the runners. The server listens on `127.0.0.1` and refreshes
every three seconds after the previous request finishes. If a refresh fails, the
dashboard keeps the last snapshot visible and offers a retry.

## Inspect a run

1. **Overview** shows account indicators, one selectable performance chart,
   and the active strategy list. The account includes other strategies and
   manual holdings. The browser remembers the selected chart and visible
   widgets for the same origin. Changing the scheme, hostname, or port starts
   with fresh preferences. Use a fixed `port` with `serve` to reuse them across
   sessions. Alerts for stops, funding restrictions, working orders,
   reconciliation, and unvalidated P&L stay visible across tabs.
2. **Strategies** shows each run's mode, status, and last signal. The bid and ask
   come from that decision. The signal bar time labels the start of the
   completed bar. Select a run and hover over, tap, or focus an execution
   marker to see its order, execution ID, size, price and first local receipt
   time. Multiple fills can share the same coordinates. The executions table
   lists them separately and includes fills lacking a plottable timestamp or
   price. Receipt times can differ from exchange times.
3. **Portfolio** shows positions, funding, settlement and journal order limits.
   Daily intent totals use the New York calendar day. **History** shows account
   observations, orders, executions, account fields, and a comparison when one
   is attached. Missing fees, missing marks, or unresolved execution issues
   can leave attributed P&L unavailable. Daily, realized, and unrealized
   broker P&L use distinct line styles and a chart key. A dash represents
   missing data.

## Open a saved report

The exported HTML opens directly from disk and embeds its styles, scripts and
snapshot. It begins with a session summary, account performance, trade summary,
and any attached comparison. Select **Show full report** for strategy attribution,
positions, settlement, order details, executions, and account fields.

Use your browser's Print command with the full report closed for the summary or
open for the detailed view. The export includes the account history CSV and
separate run summary, run observations, and attributed fills CSV files.

## Attach a saved simulation comparison

Use a simulation of the same instrument and the exact paper run ID. With a
connected `broker`, a `simulation_result` and a `run_id` from the runner:

```python
from pyibquant.comparison import compare_run
from pyibquant.trading.performance import payload, write_report

events = broker.journal.events(broker.account)
snapshot = broker.snapshot()
runs = payload(events, snapshot)["runs"]
selected = next(row for row in runs if row["run_id"] == run_id)
comparison = compare_run(simulation_result, selected)
path = write_report(
    events, snapshot, "charts/paper/compared.html",
    funding=broker.funding(), comparison=comparison,
)
print(path)
```

Open the HTML file and find **Simulation comparison** below the trade summary. The difference column
subtracts simulation from paper. Review the two time windows and warnings before
interpreting differences. This comparison stays fixed when selecting another run
or serving the report alongside live data. Pass `comparison=comparison` to
`serve` to display the same comparison in **History**. Regenerate the comparison to include
new fills. Keep the HTML and accompanying CSV files private.

## Control runners in the local Python process

Create a controller using runners that share one broker instance. This example
uses the synchronized paper broker and live one-minute series from the
[paper trading guide](PAPER_TRADING.md). The runner defaults to observation.

```python
from threading import Thread

from pyibquant.trading.controls import PaperControls
from pyibquant.trading.performance import serve
from pyibquant.trading.runner import EquityRunner, RunnerConfig

runner = EquityRunner(broker, RunnerConfig(series.symbol))
operator = PaperControls(broker, [runner])
operator.start(runner.run_id, series)
server = serve(broker, controls=operator)
thread = Thread(target=server.serve_forever, daemon=True)
thread.start()
print(f"http://127.0.0.1:{server.server_port}")
```

Continue driving `runner.step(series, stream.latest())` from the strategy loop.
The dashboard does not supply a market feed or schedule decisions.

| Local action | Effect |
| --- | --- |
| `operator.status()` | Read the state of registered runners. |
| `operator.pause(runner.run_id)` | Pause the selected running strategy. |
| `operator.resume(runner.run_id, series)` | Apply the runner's usual resumption checks. For a later session explicitly pass `new_session=True`. |
| `operator.stop(runner.run_id)` | Stop the selected runner and release its execution lease. |
| `operator.emergency_stop("operator intervention")` | Request the durable account journal order stop, then attempt to stop every registered runner. |

An emergency stop applies to submissions sharing this journal and account.
Other applications and separate journals have independent controls. Working
orders can still fill. Inspect outstanding orders and positions separately.
No controller action automatically cancels orders or liquidates holdings.

If the emergency action raises an `ExceptionGroup`, inspect each error, verify
`broker.account_risk()["stop"]` and check every runner's status. The controller
remains locally halted even if writing the stop failed. Recovery requires
reviewing pending activity, explicitly rearming the broker after reconciliation,
and creating a new controller.

When the loop finishes, stop its runner and close the HTTP server:

```python
try:
    operator.stop(runner.run_id)
finally:
    server.shutdown()
    server.server_close()
    thread.join()
```
