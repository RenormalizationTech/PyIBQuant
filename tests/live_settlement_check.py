"""Compare two real paper funding downloads against a private journal copy."""

import argparse
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from pyibquant.broker import PaperBroker
from pyibquant.trading.funding import NY, SettlementPolicy, fingerprint
from pyibquant.trading.journal import Journal
from pyibquant.trading.profile import PaperProfile


def capture(profile):
    with TemporaryDirectory() as scratch:
        copy = Path(scratch) / "snapshot.sqlite3"
        with closing(Journal(profile.journal, readonly=True)) as journal:
            sessions = journal.events(kinds={"session"})
            accounts = {row["account"] for row in sessions}
            if len(accounts) != 1:
                raise ValueError("Need an existing single-account paper journal")
            account = accounts.pop()
            if profile.account and profile.account != account:
                raise ValueError("Profile account differs from journal")
            with closing(sqlite3.connect(copy)) as db:
                journal.db.backup(db)
        options = profile.broker_options(execute=False)
        options.update(journal=copy, account=account)
        with PaperBroker.ibkr(**options) as broker:
            report = broker.reconcile()
            now = datetime.now(NY)
            funds = broker.funding(at=now)
            if not report.clear:
                raise ValueError("Reconciliation incomplete or unresolved orders")
            if not funds.get("baseline_at"):
                raise ValueError("Journal has no usable funding baseline")
            fills = {f["exec_id"]: fingerprint(f) for f in report.snapshot.executions}
            identity = digest(
                [
                    account,
                    sessions[0]["session"],
                    profile.broker_client_id,
                    funds["baseline_at"],
                    fills,
                ]
            )
            return evidence(funds, now, identity, fills)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


CAPS = ("SettledCash", "TotalCashValue", "AvailableFunds", "BuyingPower", "cash_ceiling")


def evidence(funds, now, identity, fills):
    if (
        funds["blocked_reasons"]
        or funds["usable"] is None
        or funds["base_currency"] != "USD"
        or Decimal(funds["fee_reserve"])
        or Decimal(funds["pending_buy_estimate"])
    ):
        raise ValueError("Funding blocked or outstanding reserves")
    caps = {key: funds[key] for key in CAPS}
    if Decimal(funds["usable"]) != max(0, min(map(Decimal, caps.values()))):
        raise ValueError("Usable cash differs from the tightest funding limit")
    policy = SettlementPolicy.from_dict(funds["settlement_policy"])
    sales = {}
    held = Decimal(0)
    for row in funds["settlement_obligations"]:
        key = digest(row["exec_id"])
        due = policy.settlement_date(
            datetime.fromisoformat(row["trade_date"]).date(),
            fills[row["exec_id"]]["asset_type"],
            row["currency"],
        )
        if (
            key in sales
            or due.isoformat() != row["settlement_date"]
            or row["released"] != (due <= now.date())
            or Decimal(row["gross"]) <= 0
        ):
            raise ValueError("Duplicate or inconsistent sale")
        sales[key] = [row["gross"], due.isoformat()]
        if not row["released"]:
            held += Decimal(row["gross"])
    if held != Decimal(funds["local_unsettled"]):
        raise ValueError("Unsettled amount differs from outstanding sales")
    return dict(
        at=now.isoformat(),
        identity=identity,
        policy=policy.to_dict(),
        sales=sales,
        held=str(held),
        caps=caps,
        usable=funds["usable"],
        source=funds["settled_source"],
    )


def verify(before, after):
    if any(before[k] != after[k] for k in ("identity", "policy", "sales")):
        raise ValueError("Journal, executions or policy changed")
    held = Decimal(before["held"])
    if held <= 0 or Decimal(after["held"]) != 0:
        raise ValueError("Need outstanding sales followed by full release")
    for record in (before, after):
        day = datetime.fromisoformat(record["at"]).astimezone(NY).date().isoformat()
        expected = sum(Decimal(gross) for gross, due in record["sales"].values() if due > day)
        if expected != Decimal(record["held"]):
            raise ValueError("Recorded holds disagree with observation date")
        if Decimal(record["usable"]) != max(0, min(Decimal(record["caps"][k]) for k in CAPS)):
            raise ValueError("Recorded usable amount disagrees with funding limits")
    observed = datetime.fromisoformat(after["at"]).astimezone(NY).date().isoformat()
    if max(due for _, due in before["sales"].values()) != observed:
        raise ValueError("Second observation must be on the actual settlement date")
    if Decimal(after["caps"]["cash_ceiling"]) - Decimal(before["caps"]["cash_ceiling"]) != held:
        raise ValueError("Local cash ceiling changed by an unexpected amount")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--profile", type=Path, default=Path("examples/paper_aapl.json"))
    parser.add_argument("--before", type=Path)
    args = parser.parse_args()
    result = capture(PaperProfile.load(args.profile))
    if args.before:
        verify(json.loads(args.before.read_text()), result)
    elif Decimal(result["held"]) <= 0:
        raise ValueError("No outstanding sales to track")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with open(args.output, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as stream:
        json.dump(result, stream, indent=2)
    print("Local release and cash limits verified" if args.before else "Baseline captured")


if __name__ == "__main__":
    main()
