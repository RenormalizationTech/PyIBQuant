# Programmable equity strategies

This walkthrough uses equities. For a selected long option, see the
[option runner](PAPER_TRADING.md#runner-configuration-and-lifecycle) for
callback inputs, contract selection and premium limits.

Use the same `CompletedBarStrategy` in an offline equity simulation and an equity
paper runner. A callback receives a rolling tuple of completed bars, oldest first,
the symbol, the completion time, the maximum target quantity, settings, and its
own JSON state. The target is the desired whole-share holding from zero through
the configured maximum. Zero means flat. The runner computes the difference
from reconciled, strategy-owned holdings.

## Run the offline examples

```sh
python examples/completed_bar_targets.py sma_crossover
python examples/completed_bar_targets.py momentum
python examples/completed_bar_targets.py mean_reversion
python examples/completed_bar_targets.py custom --quantity 2
```

The example creates synthetic one-minute bars and reports simulation orders, fills
and strategy settings. SMA crossover targets long while the fast mean exceeds
the slow mean. Momentum targets long when the close exceeds the close `window`
bars earlier. Mean reversion enters below its rolling mean by `entry_fraction`
and exits at or above the mean. Its entry state tracks targets independently of
broker fills. The custom example scales its target with consecutive rising closes.

## Supply your own strategy

```python
from typing import Any

from pyibquant import CompletedBarStrategy, TargetContext
from pyibquant.simulation import CompletedBarTarget, simulate
from pyibquant.trading.runner import EquityRunner, RunnerConfig


def rising_closes(context: TargetContext, state: dict[str, Any]) -> int:
    previous, latest = context.bars
    rose = latest.close > previous.close * (1 + context.settings["min_change"])
    state["streak"] = state["streak"] + 1 if rose else 0
    return min(context.max_quantity, state["streak"])


strategy = CompletedBarStrategy(
    "rising_closes", "1", 2, rising_closes,
    settings={"min_change": 0.001},
    initial_state={"streak": 0},
)

# equity_feed is a simulation.Feed built from a frozen equity dataset.
result = simulate({"aapl": equity_feed}, CompletedBarTarget("aapl", strategy, quantity=2))

# paper_broker is an existing PaperBroker with max_quantity of at least 2.
runner = EquityRunner(paper_broker, RunnerConfig("AAPL", quantity=2), strategy=strategy)
# live_bars is the matching one-minute equity feed.
runner.start(live_bars)
runner.step(live_bars, latest_quote)
```

`RunnerConfig` defaults to observation mode. Callbacks should be deterministic
and keep persistent memory in the supplied state. Each decision receives copies
of its settings and state. Returning an invalid target or producing invalid JSON
state pauses paper execution and fails the simulation. Simulation starts with
the initial state on each invocation. Gap-free intraday history is required.
Paper waits for a following live candle and skips missed decisions during
downtime. Simulation takes completed bars from the feed's asserted finality and
uses its configured execution model. Replaying the same completed bars from the
same state gives the same decisions. Paper fills, execution timing and state after
skipped candles depend on the paper session.

For a paper restart, call
`EquityRunner.restore(paper_broker, run_id, strategy=strategy)` and explicitly
resume after reconciliation. Checkpoints retain the strategy name, version,
lookback, settings, initial state, current state and last candle cursor. Supply the
same definition on restore and bump the version when callback behavior changes.
The journal stores JSON state as private account data. Use trusted local Python
callbacks and keep credentials out of settings and state.

## Configure a built-in paper strategy

Add fields to a copy of `examples/paper_aapl.json`.
A profile with no strategy field uses the original above-SMA default. The example
runner accepts a built-in strategy name and parameters. For Python callbacks, pass
the strategy object to `EquityRunner` as shown above.

```json
{
  "symbol": "AAPL",
  "quantity": 2,
  "strategy": {"name": "sma_crossover", "window": 20, "fast": 5},
  "max_spread_bps": 20,
  "max_limit_price": 250,
  "max_daily_orders": 5,
  "max_daily_notional": 1200
}
```

`max_spread_bps` caps the bid–ask difference relative to the midpoint.
`max_limit_price` caps the rounded submitted limit in USD. Both are optional
and apply to an explicit runner flatten too. Per-order quantity and notional
caps, regular-session checks, fresh live quotes and settled-cash checks still
apply at their existing boundaries. The runner rechecks the selected contract,
quote age and matching holdings after the broker's pre-order refresh.

`AccountLimits` or the profile's daily caps establish a durable policy for the
selected account in that journal. The daily count and gross submitted limit
notional span all clients, symbols and strategy runs using the journal. The
budget uses the New York calendar date and counts durable intents for buys and
sells, including canceled orders and uncertain sends. Gross notional includes
the contract multiplier. The notional cap requires a known limit for every
counted intent. A reopened broker continues to enforce the stored policy even
when opened without cap arguments.

## Inspect, stop and recover

```sh
pyibquant paper preflight --profile examples/paper_aapl.json
pyibquant paper status --profile examples/paper_aapl.json
pyibquant paper status --journal /path/to/paper.sqlite3 --run-id RUN_ID
```

Preflight checks the local configuration, optional SDK installation and journal
order controls. For read-only account checks, the operator can opt in with
`--connect`. Status reads the selected journal offline and shows the last
recorded run states, unresolved orders and the account stop and daily budget.
When a journal contains multiple accounts, select one with `--account` or in the
profile. Recorded status does not indicate a current connection.

A validated account session-loss breach latches the journal's account order stop.
An operator can also call `paper_broker.halt_orders(reason)`. The latch survives
restarts and daily budget rollover. It blocks new submissions, including a
flatten order. Cancellation remains a separate action. After reviewing the
account, call `paper_broker.rearm_orders(reason)` on an explicitly enabled paper
broker to reconcile and clear the latch. Rearming leaves holdings, budgets and
run baselines intact.

An automated runner order puts account P&L on hold as soon as its intent is
journaled. The broker blocks further submissions until terminal order status
agrees with the executions and holdings. An open holding needs a fresh
portfolio mark for the filled quantity. A confirmed cancellation with zero
fills can proceed to P&L confirmation without a new mark.

The broker renews its P&L subscription and checks fresh callbacks spanning at
least two seconds. It compares the change in daily P&L with the combined change
in unrealized and realized P&L since the pre-order sample, allowing five cents
of difference. P&L can move throughout confirmation. The session-loss check
uses the confirmed broker daily value against the original run baseline.
The runner pauses if order and holding evidence does not arrive within 30
seconds, or if the renewed subscription cannot confirm P&L within five seconds
and the overall deadline. Submissions remain blocked until explicit resume
reconciles and confirms the account. The journal retains the raw callbacks.
Performance reports and CSVs leave a gap during confirmation and publish the
accepted value at the confirmation event.

After disconnect, open a fresh broker instance and restore the run, then
reconcile before resuming. `pyibquant.trading.recovery.recover_runner` can reopen
and reconcile a profiled run with bounded retries, returning it paused for
explicit resume. A missing order stays unresolved until matching
broker evidence establishes its outcome. A canceled partial fill retains the
filled holdings. The next eligible decision uses the remaining target delta.
Recognized IBKR execution revisions replace the old execution and its fee.
If a correction lowers the reported filled quantity, reconciliation needs a
matching completed-order record and resume needs a fresh position matching the
corrected ledger. Conflicting evidence blocks submission. Recovery never
automatically resends an order or replays missed candles.
