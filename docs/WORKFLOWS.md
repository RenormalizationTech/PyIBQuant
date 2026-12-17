# Paper trading operating guide

[Documentation home](README.md) · [Paper API reference](PAPER_TRADING.md) ·
[Strategy validation checklist](STRATEGY_LAB.md)

Use this sequence to observe an account, run a bounded paper strategy and recover
its exact saved identity. The API reference documents arguments; this page
explains the operating decisions. Commands assume an activated environment and
a confirmed paper TWS/Gateway setup.

## Paper setup and operating sequence

Start with the [quick-start connection setup](QUICKSTART.md#4-connect-to-ibkr-for-a-small-historical-request).
`Market` and `PaperBroker` use separate client IDs. The shipped profile is an
example configuration, not an instruction to adopt a particular strategy or cap.
Keep your account-specific profile under ignored `charts/`.

```sh
python examples/paper_preflight.py --profile examples/paper_aapl.json
python examples/paper_preflight.py --profile examples/paper_aapl.json --connect
python examples/paper_account.py --snapshot
```

The first command checks local setup; the second adds read-only broker checks.
Both keep transmission disabled. The account snapshot records observations and
reports. Passing preflight does not establish that the next quote will be fresh
or that a particular order will be accepted or filled.

Observe the one-minute SMA runner:

```sh
python examples/paper_strategy.py --profile examples/paper_aapl.json --seconds 180
```

Historical candles warm the signal; only newly completed eligible live candles
can drive decisions. A regular-session run may still produce no entry. Inspect
status, reasons, warnings and data receipts before enabling execution.

To deliberately enable a bounded paper run after reviewing the profile, account,
funding and live data:

```sh
python examples/paper_strategy.py --profile examples/paper_aapl.json --execute
```

This command can send paper orders. Preserve the printed run ID and journal.
The profile's caps, lifetime order budget, duration and cleanup policy apply;
process restarts do not reset them. The example profile defaults to an above-SMA
long/flat rule. To change the rule, see [programmable strategies](PROGRAMMABLE_PAPER.md).

## Deterministic AAPL paper round trip

Use the existing AAPL strategy profile, journal and broker client **276**.
Stop any other runner using that client before starting. The journal must
already identify the selected DU paper account. If your profile specifies an
account, the command-line value must match it. The harness keeps the journal's
order stops, unresolved orders, daily budgets and funding history.

```sh
python examples/paper_aapl_round_trip.py --profile examples/paper_aapl.json \
  --journal charts/paper/strategy.sqlite3 --account DUYOURACCOUNT
```

This local preflight reads configuration and journal metadata. Add
`--execute` only for the intended paper session after reviewing the output.
Execution checks that the account is flat and reconciled, and that the feed
has fresh regular-session data. It submits at most one AAPL share on each leg
using a maximum $500 limit order. The account loss trigger is $25 or the
profile's tighter limit. The order window lasts at most 300 seconds and ends
at least 15 minutes before the provider's regular-session close.

The runner targets flat on an eligible completed bar after the buy is fully
filled and its post-fill P&L is confirmed. Success requires matching fills and
USD commissions for both orders, both post-fill P&L confirmations, a clear
reconciliation, and flat holdings. The harness makes one attempt per leg. It
leaves order failures and missed exits for explicit operator review.

When a flat account stops sending P&L updates, the runner rechecks the
decision's same-session risk confirmation against the refreshed account
before submitting. A change to cash, holdings, orders, executions or fees
invalidates that confirmation. After a sale closes the last position, a
fresh P&L sample can settle over two quiet seconds if the nonzero change
in realized P&L has the same sign as the closing fills' USD total and
matches it within five cents.
The original sample timestamp is preserved.

Shutdown uses a separate cancellation grace to reconcile and cancel only
this run's orders confirmed open on client 276. It rechecks account holdings
after the cancellation attempt. The unique, private JSON file under
`charts/paper/round-trips/` records the run ID, its order evidence, cleanup
issues, and the remaining AAPL share count or `unknown`. Use `--output-dir`
to select another evidence directory. Keep the strategy journal for recovery.

## Cash account versus margin account without borrowing

The broker combines fresh USD financial fields with a durable local cash ceiling.
Buying power alone is not an instrument-specific approval. Unknown fees retain a
reserve; buy fills debit actual premium/share cash, and unresolved orders retain
commitments until terminal evidence permits release.

A margin account with a no-borrowing strategy remains a margin account. Account
structure fields do not independently establish settlement behavior. Configure the
policy for the intended account rather than inferring it from one paper session.

The default `SettlementPolicy` uses a conservative local business-day release rule
for USD stocks/selected long options, with bounded 2026–2027 closure coverage.
It is a local spending constraint, not a statement that all products have identical
broker settlement rules. Fresh broker restrictions remain an independent cap;
deposits and other external credits do not automatically increase the local ceiling.
Inspect `broker.funding()` for usable cash, fee reserve, obligations and blockers.
See [the policy API](PAPER_TRADING.md#settlement-policy) for configuration.

## Recovery, ownership and audit APIs

An order ID is not a fill. A cancellation request is not confirmation. Missing,
conflicting or uncertain execution evidence blocks new exposure. Use the original
journal and exact run/check identity; do not delete the database or start a
replacement journal to bypass an unresolved outcome.

`broker.reconcile()` refreshes broker evidence. Review its snapshot, working,
missing and foreign orders plus the strategy ledger. Ledger quantity completeness
and fee completeness are separate. Account P&L can include manual holdings;
strategy attribution uses durable tags and actual executions.

## Restart recovery

Replace `RUN_ID` below with your saved run identity:

```sh
# Inspect/reconcile the saved run in paused, read-only mode.
python examples/paper_strategy.py --profile examples/paper_aapl.json --resume-run RUN_ID

# Explicitly resume paper execution under the original limits.
python examples/paper_strategy.py --profile examples/paper_aapl.json --resume-run RUN_ID --execute
```

The inspection path does not open a strategy feed or submit orders. Restore keeps
instrument identity, ownership, original caps and consumed order count. Resume
requires fresh reconciliation and risk evidence and skips paused candles.
A later trading date additionally requires `--new-session --execute`; review the
new daily baseline and retained lifetime order budget first.

### Overnight paper acceptance check

Complete any [pending cash-release comparison](MANUAL_TESTING.md#paper-cash-release)
before starting another run. Use a dedicated paper profile and keep a private
log in the ignored `charts/paper/` directory.

| Checkpoint | Evidence to retain |
|---|---|
| Before restart | One strategy-owned share, its contract and fill, confirmed fee, run ID, last processed candle, daily P&L and consumed order count. Stop the runner and confirm no working orders. |
| After restarting TWS | Reconnect to the same paper account. Run the [read-only inspection](#restart-recovery). Match position and execution identities, verify the runner stays paused and check for missing, foreign or duplicate orders. |
| Next regular session | Check fresh marks, P&L and the remaining budget, including capacity for an exit. Resume with the same run ID and `--execute --new-session`. Check that the daily baseline resets once, lifetime counts persist and no skipped candle triggers a trade. |
| After exit | Reconcile the sale, commission, zero remaining shares, zero working orders and the new settlement obligation. Record any discrepancy before proceeding. |

The resume command enables strategy orders. If the evidence disagrees, keep
the run paused and investigate. A Python process restart alone does not
exercise the TWS restart checkpoint.

### Reconnect after a disconnect

Stop the old runner and close its broker before opening a replacement session.
Use the same profile, journal, broker client ID and exact run ID. For a custom
Python callback, supply the same strategy definition via `strategy=...`.

```python
from pyibquant.trading.profile import PaperProfile
from pyibquant.trading.recovery import recover_runner

profile = PaperProfile.load("examples/paper_aapl.json")
with recover_runner(profile, run_id, attempts=3, timeout=20) as restored:
    print(restored.run_id, restored.status)  # paused
    print(restored.broker.strategy_ledger(restored.run_id))
```

The helper pins the account to the saved checkpoint. It retries transient
connection or download failures with a fresh session after 1, 2, 4 and 8 seconds
as needed. The default is three attempts, with a maximum of five. The timeout
applies to each broker wait, so a whole attempt can take longer. A conflicting
identity, unresolved order or execution discrepancy ends recovery. Review the
journal and broker evidence before another attempt.

The default connection is read-only. To resume a saved execution run, explicitly
pass `execute=True`, obtain a fresh feed for the same instrument, and call
`restored.resume(series)` inside the block after review. A later date requires
`new_session=True`. No paused decisions or orders are replayed. The caller's
block runs at most once. Exiting closes the replacement connection and stops
any resumed runner. Working orders can still fill.

## Pausing, stopping and explicit exits

Python runners expose `pause()`, `resume()` and `stop()`. The example command
stops when its duration ends or when interrupted with Ctrl+C. Pending-order
cleanup follows `cancel_on_stop`; filled holdings remain until an explicit exit.
Do not assume process termination made the account flat.

```sh
# Read-only plan for this exact run's reconciled holdings.
python examples/paper_flatten.py --profile examples/paper_aapl.json --run-id RUN_ID

# Deliberately submit the eligible owned-position exit.
python examples/paper_flatten.py --profile examples/paper_aapl.json --run-id RUN_ID --execute
```

These commands support runs that restore without a strategy callback. For
callback runs, restore in Python with the matching `strategy=` and inspect
`flatten_plan()` first. A journal-wide stop blocks new orders, including exits.
Review [order controls](PAPER_TRADING.md#order-controls) before considering a rearm.

Foreign or mixed holdings, stale prices or ownership mismatches block the exit.
Inspect terminal state, fills, fees and a fresh account snapshot afterward. An
exit attempt may remain unfilled; it does not guarantee liquidation.

## Paper cancellation check and recovery

The standalone cancellation harness defaults to read-only:

```sh
python examples/paper_cancel_check.py --profile examples/paper_aapl.json
```

With `--execute`, a new check deliberately submits a bounded resting limit BUY,
waits for acknowledgment and cancels that exact order. A fill can win the race;
no automatic sell/replacement is submitted. Read the script's `--help` and inspect
the plan before choosing this execution check.

Recover an **executed** check with its original ID, not by repeating entry:

```sh
python examples/paper_cancel_check.py --profile examples/paper_aapl.json --resume-check CHECK_ID
python examples/paper_cancel_check.py --profile examples/paper_aapl.json --resume-check CHECK_ID --execute
```

Read-only recovery only inspects/reconciles. Execution recovery cancels/waits on
the original eligible order. A deliberate `--disconnect-after-send` check can leave
a working/filled order and is an advanced recovery exercise, not a beginner task.
Unknown outcomes retain commitments and require reconciliation.

## Automated selected-option strategies

`OptionRunner` uses a live one-minute underlying signal and a separate exact-option
quote for premium execution. Select a valid unexpired contract yourself; there is
no automatic chain selection, rolling, exercise, assignment or expiry-day execution.
The five-cent default premium grid is still checked against actual broker rules.
A put does not automatically invert the selected above/below-SMA signal.

```sh
python examples/paper_option_strategy.py --help
python examples/paper_option_check.py --help
```

For a new run, supply `--expiry`, `--strike` and `--right`. In the strategy
example, choose an [entry rule](PAPER_TRADING.md#runner-configuration-and-lifecycle)
with `--entry-when` (for example, `breakout_up`). Omit that flag when the
profile supplies a strategy. Both examples default to observation.
Explicit execution uses one long contract, its actual multiplier and the same
funding, ownership, session and restart controls. Option limits are premiums per
unit; full notional includes quantity and multiplier. Choose caps appropriate to
the selected contract; do not weaken checks merely to obtain a fill.

## Offline account and run reports

```sh
python examples/paper_report.py --output charts/paper/review.html
```

After stopping, rebuild reports from the saved journal without TWS. Compare actual
orders/fills with strategy decisions and investigate rejection/missing-data reasons.
Paper fills model a broker simulator and do not validate live execution quality.

## Stopping for the day and local data

Record the final run status, filled/working quantities, reconciliation and ledger
fee completeness. Retain the original journal/checkpoints and exact recovery
identities. Stop the owning process before moving journals; do not delete SQLite
WAL files while a process is using the database. Use consistent database backups.

Keep account-specific profiles, journals, reports and recovery IDs outside Git and
outside `docs/`, which is published as the website. Generated artifacts default
to ignored `charts/`. A later-date run needs an explicit session decision and
fresh observations; saved account balances are never current spendable funds.
