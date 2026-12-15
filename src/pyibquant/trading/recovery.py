"""Bounded fresh-session recovery of an exact paper run after disconnect."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import closing, contextmanager
from time import sleep

from ..broker import BrokerError, PaperBroker
from ..strategy import CompletedBarStrategy
from .journal import Journal
from .profile import PaperProfile
from .runner import EquityRunner


def _checkpoint_account(profile: PaperProfile, run_id: str) -> str:
    """Pin discovery to the checkpoint's account and original broker client."""
    if not isinstance(run_id, str) or not re.fullmatch("[0-9a-f]{32}", run_id):
        raise ValueError("Use the exact 32-character run ID from the journal")
    with closing(Journal(profile.journal, readonly=True)) as journal:
        events = journal.events(profile.account)
    checkpoints = [
        event for event in events
        if event["kind"] == "runner_checkpoint" and event["payload"].get("run_id") == run_id
    ]
    if len({event["account"] for event in checkpoints}) != 1:
        raise BrokerError("Select one account with a matching run checkpoint")
    latest = checkpoints[-1]
    if latest["payload"].get("symbol") != profile.symbol:
        raise BrokerError("Profile symbol differs from saved run")
    sessions = {
        event["session"]: event["payload"].get("client_id")
        for event in events if event["kind"] == "session"
    }
    if any(sessions.get(event["session"]) != profile.broker_client_id for event in checkpoints):
        raise BrokerError("Use the original broker client ID for this run")
    return str(latest["account"])


def _transient(error: Exception) -> bool:
    # The SDK adapter wraps transport errors in BrokerError. Allow only known
    # connection/download failures, never a strategy or order reconciliation issue.
    return isinstance(error, (ConnectionError, TimeoutError)) or str(error).startswith((
        "Broker handshake failed:",
        "Managed-account download failed",
        "Account refresh incomplete (missing:",
        "Broker is disconnected",
        "Completed-order download incomplete;",
    ))


@contextmanager
def recover_runner(
    profile: PaperProfile,
    run_id: str,
    *,
    attempts: int = 3,
    timeout: float = 20,
    execute: bool = False,
    strategy: CompletedBarStrategy | None = None,
) -> Iterator[EquityRunner]:
    """Open a replacement connection and yield a reconciled, paused runner.

    Stop the old runner and close its broker first. Each attempt opens a new
    session. The timeout applies per broker wait. The caller's block, including
    any explicit resume, is outside the retry loop and always runs at most once.
    """
    if type(attempts) is not int or not 1 <= attempts <= 5:
        raise ValueError("attempts must be an integer from 1 through 5")
    if type(timeout) not in (int, float) or not 0 < timeout <= 120:
        raise ValueError("timeout must be positive and at most 120 seconds")
    if type(execute) is not bool:
        raise ValueError("execute must be a boolean")
    options = profile.broker_options(execute=execute)
    options["account"] = _checkpoint_account(profile, run_id)
    if strategy is None:
        strategy = profile.build_strategy()

    for attempt in range(1, attempts + 1):
        try:
            broker = PaperBroker.ibkr(**options, timeout=timeout)
            try:
                runner = EquityRunner.restore(broker, run_id, strategy=strategy)
                if runner.config.symbol != profile.symbol:
                    raise BrokerError("Profile symbol differs from restored run")
                if execute and runner.config.dry_run:
                    raise BrokerError("Cannot enable execution for an observation run")
                report = broker.reconcile()
                if not report.clear or report.missing_orders:
                    raise BrokerError("Resolve working or uncertain orders before recovery")
            except BaseException:
                broker.close()
                raise
        except (ConnectionError, TimeoutError, BrokerError) as error:
            if attempt == attempts or not _transient(error):
                raise
            sleep(2 ** (attempt - 1))
        else:
            break

    with broker:
        try:
            yield runner
        finally:
            # Inspection alone must never write a replacement checkpoint.
            if runner._restored_checkpoint is None and runner.status != "stopped":
                runner.stop()
