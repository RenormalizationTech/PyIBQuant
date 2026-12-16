"""Preflight or explicitly run one bounded AAPL paper round trip on the strategy journal."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from contextlib import closing
from dataclasses import asdict, replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic, sleep
from typing import Any

from pyibquant import (
    BarSeries,
    BrokerError,
    CompletedBarStrategy,
    Market,
    PaperBroker,
    TargetContext,
)
from pyibquant.broker import (
    TERMINAL_ORDER_STATES,
    AccountSnapshot,
    OrderCheck,
    Reconciliation,
    mask_account_data,
    money,
)
from pyibquant.quote_stream import QuoteStream
from pyibquant.quotes import Quote
from pyibquant.trading.journal import Journal
from pyibquant.trading.preflight import check_profile
from pyibquant.trading.profile import PaperProfile
from pyibquant.trading.risk import order_risk_reason
from pyibquant.trading.runner import EquityRunner

MAX_SECONDS = 300
EXIT_BUFFER = 15 * 60
MAX_PRICE = 500
MAX_LOSS = 25
MAX_AGE = 15
IO_TIMEOUT = 8
CANCEL_GRACE = 20
CLIENT_ID = 276
DONE_QUOTES = {"closed", "completed", "disconnected", "failed", "timed_out", "canceled"}


def checked_profile(profile: PaperProfile, journal: Path, account: str | None) -> PaperProfile:
    if profile.symbol != "AAPL" or profile.broker_client_id != CLIENT_ID:
        raise ValueError("Use an AAPL strategy profile with broker client 276")
    exact = journal.expanduser().resolve(strict=True)
    if exact != profile.journal.resolve(strict=True) or not exact.is_file():
        raise ValueError("Select the exact existing strategy journal named in the profile")
    account = account or profile.account
    if account is None or (profile.account is not None and profile.account != account):
        raise ValueError("Select the exact DU paper account from the strategy profile and journal")
    with closing(Journal(exact, readonly=True)) as source:
        sessions = source.events(kinds={"session"})
        accounts = {row[0] for row in source.db.execute("SELECT DISTINCT account FROM events")}
        policies = source.events(kinds={"account_limits"})
    if accounts != {account} or not any(
        e["payload"].get("client_id") == CLIENT_ID for e in sessions
    ):
        raise ValueError("Journal must contain the selected account and client 276 history")
    limits = profile.account_limits()
    if limits is not None and (not policies or policies[-1]["payload"] != asdict(limits)):
        raise ValueError("Profile account limits differ from the existing journal policy")
    order_cap = min(profile.max_order_value, MAX_PRICE)
    return replace(
        profile, account=account, journal=exact, window=1, quantity=1, max_orders=2,
        max_order_value=order_cap,
        max_limit_price=min(order_cap, profile.max_limit_price or MAX_PRICE),
        max_session_loss=min(MAX_LOSS, profile.max_session_loss),
        max_data_age=min(MAX_AGE, profile.max_data_age), seconds=MAX_SECONDS, strategy=None,
    )


def require_flat(snapshot: AccountSnapshot) -> None:
    if not snapshot.complete or any(money(row.get("quantity")) != 0 for row in snapshot.positions):
        raise BrokerError("Round trip requires a reconciled account with no holdings")


def quote_ready(series: BarSeries, quote: Quote, at: datetime) -> bool:
    bid, ask = money(quote.bid), money(quote.ask)
    receipts = dict(quote.field_received_at)
    update = series.last_live_update
    return (
        series.connection_state == "subscribed" and not series.error and update is not None
        and 0 <= (at - update).total_seconds() <= MAX_AGE
        and quote.instrument.instrument_id == series.instrument_id
        and quote.instrument.symbol == "AAPL" and quote.instrument.asset_type == "equity"
        and quote.instrument.currency == "USD" and quote.status == "active"
        and quote.market_data_type == "live" and not quote.is_delayed and not quote.crossed
        and bid is not None and ask is not None and 0 < bid <= ask
        and all(key in receipts and 0 <= (at - receipts[key]).total_seconds() <= MAX_AGE
                for key in ("bid", "ask"))
    )


class RoundTripRunner(EquityRunner):
    """Apply the time and session cutoff again at the runner's final send check."""

    def __init__(self, broker: PaperBroker, profile: PaperProfile, series: BarSeries,
                 deadline: float) -> None:
        strategy = CompletedBarStrategy("aapl_round_trip", "1", 1, self.target)
        config = replace(profile.runner_config(execute=True), window=1, quantity=1, max_orders=2,
                         max_session_loss=min(MAX_LOSS, profile.max_session_loss),
                         max_limit_price=min(profile.max_limit_price or MAX_PRICE, MAX_PRICE))
        super().__init__(broker, config, strategy=strategy)
        self.series, self.deadline = series, deadline

    def _check_lifecycle(self, at: datetime) -> None:
        if monotonic() >= self.deadline:
            raise BrokerError("The 300-second round-trip window expired")
        now = datetime.now(UTC).timestamp()
        if not any(s["regular"] and s["start"] <= now < s["end"] - EXIT_BUFFER
                   for s in self.series.sessions):
            raise BrokerError("AAPL regular-session exit buffer is unavailable")

    def _order_check(self, series: BarSeries, quote: Quote, expected: Decimal,
                     at: datetime | None, *, boundary: datetime | None = None,
                     decision: AccountSnapshot | None = None) -> OrderCheck:
        check = super()._order_check(series, quote, expected, at, boundary=boundary,
                                     decision=decision)

        def check_account(con_id: int) -> None:
            check(con_id)
            if any(p.get("con_id") != con_id and money(p.get("quantity")) != 0
                   for p in self.broker.snapshot().positions):
                raise BrokerError("Other account holdings appeared before submission")

        return check_account

    def evidence(self) -> tuple[list[Mapping[str, Any]], dict[str, Any]]:
        events = self.broker.journal.events(
            self.broker.account, kinds={"intent", "fill_pnl_confirmed", "fill_pnl_held"},
        )
        events = [event for event in events if event["session"] == self.broker.session]
        orders = [e["payload"] for e in events
                  if e["kind"] == "intent" and e["payload"].get("tag") == self.run_id]
        observed = {order_key(o): o for o in self.broker.snapshot().orders}
        confirmed = {}
        for event in events:
            kind, row = event["kind"], event["payload"]
            if kind == "fill_pnl_confirmed":
                confirmed[row["order_key"]] = {**row, "confirmed_at": event["received_at"]}
            elif kind == "fill_pnl_held":
                confirmed.pop(row["order_key"], None)
        return [observed.get(order_key(intent), intent) for intent in orders], confirmed

    def inspect(self) -> tuple[list[Mapping[str, Any]], dict[str, Any]]:
        orders, confirmed = self.evidence()
        if len(orders) > 2:
            raise BrokerError("Unexpected extra order intent")
        for order, side in zip(orders, ("BUY", "SELL")):
            price = money(order.get("limit_price"))
            if (
                order.get("side") != side or order.get("con_id") != self.series.instrument_id
                or order.get("order_type") != "LMT" or money(order.get("quantity")) != 1
                or price is None or not 0 < price <= MAX_PRICE
            ):
                raise BrokerError("Unexpected order identity or limits")
            status = order.get("status")
            if status == "UnknownSend" or (
                status in TERMINAL_ORDER_STATES
                and (status != "Filled" or money(order.get("filled")) != 1)
            ):
                raise BrokerError(f"{side} ended without a confirmed full fill ({status})")
        return orders, confirmed

    def target(self, context: TargetContext, state: dict[str, Any]) -> int:
        orders, confirmed = self.inspect()
        if not state.get("entry_requested"):
            state["entry_requested"] = True
            return 1
        if not orders or not finished(orders[0], confirmed):
            raise BrokerError("Entry lacks fill and post-fill P&L evidence")
        if state.get("exit_requested"):
            if len(orders) != 2 or not finished(orders[1], confirmed):
                raise BrokerError("Exit lacks completion evidence")
            return 0
        ledger = self.broker.strategy_ledger(self.run_id)
        if not ledger.complete or dict(ledger.positions).get(self.series.instrument_id or -1) != 1:
            raise BrokerError("Confirmed entry differs from the strategy's owned holdings")
        state["exit_requested"] = True
        return 0

    def shutdown(self, result: dict[str, Any], final: Reconciliation | None) -> list[str]:
        issues = []
        try:
            self.stop()
        except Exception as exc:
            issues.append(f"Stop failed: {exc}")
        try:
            if final is None:
                final = self.broker.reconcile()
                missing = {order_key(o) for o in final.missing_orders}
                owned = [o for o in final.working_orders
                         if o.get("tag") == self.run_id and o.get("client_id") == CLIENT_ID]
                observed = [o for o in owned if order_key(o) not in missing]
                if len(observed) != len(owned):
                    issues.append("Owned order missing from the working-order download")
                if observed:
                    deadline = monotonic() + CANCEL_GRACE
                    final = None  # A fill can win the cancel race.
                    for order in observed:
                        if monotonic() >= deadline:
                            raise BrokerError("Cancellation grace expired")
                        self.broker.cancel(order["order_id"])
                    for order in observed:
                        try:
                            self.broker.wait_order(order["order_id"],
                                                   timeout=max(0, deadline - monotonic()))
                        except BrokerError as exc:
                            issues.append(f"Cancellation wait failed: {exc}")
                    final = self.broker.reconcile()
        except Exception as exc:
            issues.append(f"Shutdown reconciliation or cancellation failed: {exc}")
        result["reconciliation_clear"] = final is not None and final.clear
        result["remaining_aapl_shares"] = remaining_shares(final)
        try:
            orders, confirmed = self.evidence()
            keys = {order_key(o) for o in orders}
            proofs = [confirmed[key] for key in sorted(keys & confirmed.keys())]
            fills = [dict(fill) for fill in self.broker.snapshot().executions
                     if order_key(fill) in keys]
            result.update(orders=[dict(o) for o in orders], executions=fills,
                          confirmed_orders=[p["order_key"] for p in proofs],
                          pnl_confirmations=proofs)
        except Exception as exc:
            issues.append(f"Run evidence unavailable: {exc}")
        result["cleanup_issues"] = issues
        return issues

    def check_loss(self, snapshot: AccountSnapshot, *, require_fresh: bool = False) -> None:
        pnl = self._fresh_pnl(snapshot, datetime.now(UTC))
        if pnl is None:
            if require_fresh:
                raise BrokerError("Final account P&L is unavailable or stale")
        elif self._loss_breached(pnl):
            reason = self._loss_reason(pnl)
            assert reason is not None
            raise BrokerError(reason)


def order_key(order: Mapping[str, Any]) -> str:
    return f"{order['client_id']}:{order['order_id']}"


def finished(order: Mapping[str, Any], confirmed: Mapping[str, Any]) -> bool:
    return (order.get("status") == "Filled" and money(order.get("filled")) == 1
            and order_key(order) in confirmed)


def remaining_shares(report: Reconciliation | None) -> str:
    if report is None or not report.clear:
        return "unknown"
    positions = [money(p.get("quantity")) for p in report.snapshot.positions
                 if p.get("symbol") == "AAPL"]
    if any(q is None for q in positions):
        return "unknown"
    return str(sum(q for q in positions if q is not None))


def run_round_trip(broker: PaperBroker, profile: PaperProfile, series: BarSeries,
                   stream: QuoteStream, deadline: float, result: dict[str, Any]) -> None:
    if (
        broker.readonly or broker.account != profile.account
        or broker.journal.path != profile.journal
    ):
        raise BrokerError("Execution requires the explicitly selected paper account and journal")
    if broker.max_quantity != 1 or broker.max_order_value > MAX_PRICE:
        raise BrokerError("Broker caps must enforce one share and a maximum $500 order")
    runner = RoundTripRunner(broker, profile, series, deadline)
    result["run_id"] = runner.run_id
    final = None
    try:
        report = broker.reconcile()
        require_flat(report.snapshot)
        if not report.clear or broker.base_currency() != "USD":
            raise BrokerError("Resolve account reconciliation and confirm USD before starting")
        if (money(broker.funding()["usable"]) or 0) <= 0:
            raise BrokerError("A positive reconciled USD cash budget is required")
        now = datetime.now(UTC)
        remaining = max(0, deadline - monotonic())
        latest_exit = now.timestamp() + remaining + EXIT_BUFFER
        if not any(s["regular"] and s["start"] <= now.timestamp() and s["end"] >= latest_exit
                   for s in series.sessions):
            raise BrokerError("Regular session lacks the full run window and 15-minute exit buffer")
        while True:
            runner._check_lifecycle(now)
            quote = stream.latest()
            if (series.error or quote.error or quote.status in DONE_QUOTES
                or series.connection_state in {"closed", "disconnected", "failed"}
                or broker.snapshot().status in {"closed", "disconnected", "failed"}):
                raise BrokerError("AAPL market feed is unavailable")
            if quote_ready(series, quote, now):
                break
            sleep(0.2)
            now = datetime.now(UTC)
        runner.start(series)
        while True:
            runner._check_lifecycle(datetime.now(UTC))
            orders, confirmed = runner.inspect()
            if len(orders) == 2 and broker.snapshot().pnl.get("fill_pending"):
                # Observe the exit even if the daily order budget is now spent.
                broker.confirm_fill_pnl()
                orders, confirmed = runner.inspect()
            if len(orders) == 2:
                runner.check_loss(broker.snapshot())
            if len(orders) == 2 and all(finished(o, confirmed) for o in orders):
                ledger = broker.strategy_ledger(runner.run_id)
                if ledger.complete and ledger.commissions is not None:
                    report = broker.reconcile()
                    require_flat(report.snapshot)
                    orders, confirmed = runner.inspect()
                    ledger = broker.strategy_ledger(runner.run_id)
                    runner._check_lifecycle(datetime.now(UTC))
                    if (not report.clear or len(orders) != 2
                        or not all(finished(o, confirmed) for o in orders)
                        or report.snapshot.pnl.get("fill_pending") or not ledger.complete
                        or ledger.commissions is None or any(q for _, q in ledger.positions)):
                        raise BrokerError("Final executions, commissions or reconciliation changed")
                    runner.check_loss(report.snapshot, require_fresh=True)
                    result["commissions_usd"] = str(ledger.commissions)
                    final = report
                    break
            if len(orders) < 2:
                runner.step(series, stream.latest())
                if runner.status != "running":
                    raise BrokerError(runner.reason or "Runner stopped before completion")
            sleep(0.2)
    finally:
        cleanup = runner.shutdown(result, final)
    if cleanup:
        raise BrokerError("; ".join(cleanup))


def execute(profile: PaperProfile, output_dir: Path) -> Path:
    account = profile.account
    if account is None:
        raise ValueError("--execute requires an explicit DU paper account")
    profile = checked_profile(profile, profile.journal, account)
    result: dict[str, Any] = {
        "status": "failed", "journal": str(profile.journal), "remaining_aapl_shares": "unknown",
    }
    started = monotonic()
    output_dir.mkdir(parents=True, exist_ok=True)
    options = {**profile.broker_options(execute=True), "account_limits": None}
    with NamedTemporaryFile(mode="w", dir=output_dir, prefix="aapl-round-trip-", suffix=".json",
                            encoding="utf-8", delete=False) as evidence:
        output = Path(evidence.name)
        try:
            with PaperBroker.ibkr(**options, timeout=IO_TIMEOUT) as b:
                if reason := order_risk_reason(b.account_risk()):
                    raise BrokerError(reason)
                with Market.ibkr(host=profile.host, port=profile.port,
                                 client_id=profile.market_client_id, timeout=IO_TIMEOUT,
                                 reconnect=False) as market:
                    series = market.bars("AAPL", interval="1min", duration="1 D", live=True,
                                         regular_hours=True, include_sessions=True)
                    with market.stream_quote("AAPL") as stream:
                        run_round_trip(b, profile, series, stream, started + MAX_SECONDS, result)
            result["status"] = "passed"
        except (Exception, KeyboardInterrupt) as exc:
            result["error"] = str(exc) or type(exc).__name__
            exc.add_note(f"Evidence saved to {output}")
            raise
        finally:
            result["elapsed_seconds"] = round(monotonic() - started, 3)
            masked = mask_account_data(result, account)
            json.dump(masked, evidence, indent=2, allow_nan=False)
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, default=Path(__file__).with_name("paper_aapl.json"))
    parser.add_argument("--journal", type=Path, required=True, help="Existing strategy journal")
    parser.add_argument("--account", help="Exact DU account if the strategy profile omits it")
    parser.add_argument("--output-dir", type=Path, default=Path("charts/paper/round-trips"))
    parser.add_argument("--execute", action="store_true",
                        help="Enable the bounded paper round trip. Default is offline preflight.")
    args = parser.parse_args()
    try:
        profile = PaperProfile.load(args.profile)
        args.account = args.account or profile.account
        profile = checked_profile(profile, args.journal, args.account)
        if not args.execute:
            preflight = check_profile(profile)
            print(json.dumps(preflight, indent=2))
            return 0 if preflight["local_ready"] else 1
        output = execute(profile, args.output_dir.expanduser())
        print(f"Passed. Evidence saved to {output}")
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        message = str(exc) or type(exc).__name__
        message = "\n".join((message, *getattr(exc, "__notes__", ())))
        if args.account:
            message = mask_account_data(message, args.account)
        parser.exit(1, message + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
