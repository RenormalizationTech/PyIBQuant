"""Focused account performance reports; no broker actions are exposed through HTTP."""

from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from functools import cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from string import Template
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .risk import account_risk, order_risk_reason
from .run_performance import UNRECONCILED_PAPER, run_reports

if TYPE_CHECKING:
    from ..broker import AccountSnapshot, PaperBroker
    from .controls import PaperControls


def _recorded_status(events: list[dict[str, Any]], snapshot: AccountSnapshot) -> str:
    if snapshot.status not in {"offline", "closed"}:
        return snapshot.status
    barriers: set[str] = set()
    status = "synchronizing"
    for event in events:
        if event["session"] != snapshot.session:
            continue
        kind, details = event["kind"], event["payload"]
        if kind == "sync" and status not in {"disconnected", "failed"}:
            barriers.intersection_update({"summary"})
            status = "synchronizing"
        elif kind == "barrier":
            barriers.add(details["name"])
            if status == "synchronizing" and {
                "account", "summary", "positions", "orders", "executions",
            } <= barriers:
                status = "ready"
        elif kind == "disconnected" or (kind == "error" and details.get("fatal")):
            status = "disconnected" if kind == "disconnected" else "failed"
        elif kind == "closed" and status == "ready":
            status = "closed"
    return status


def payload(
    events: list[dict[str, Any]],
    snapshot: AccountSnapshot,
    *,
    funding: dict[str, Any] | None = None,
    comparison: dict[str, Any] | None = None,
    controls: PaperControls | None = None,
) -> dict[str, Any]:
    if controls is not None and controls.broker.account != snapshot.account:
        raise ValueError("Dashboard controls belong to another account")
    if comparison is not None and snapshot.execution_issues:
        # A saved comparison can predate a correction in the current snapshot.
        comparison = {
            **comparison,
            "warnings": list(dict.fromkeys([*comparison["warnings"], UNRECONCILED_PAPER])),
            "metrics": [{**row, "paper": None, "difference": None}
                        for row in comparison["metrics"]],
        }
    currencies = {
        v.currency
        for v in snapshot.values
        if v.tag == "NetLiquidation"
        and v.source == "account_summary"
        and v.currency not in {"", "BASE"}
    }
    base = snapshot.value("BaseCurrency")
    currency = base.value if base else (next(iter(currencies)) if len(currencies) == 1 else None)
    state: dict[str, Any] = dict(
        value=None,
        cash=None,
        settled=None,
        buying_power=None,
        available=None,
        daily=None,
        unrealized=None,
        realized=None,
    )
    from ..broker import (
        PNL_FIELDS,
        TERMINAL_ORDER_STATES,
        mask_account_data,
        money,
        settled_schedule,
    )

    tags = dict(
        NetLiquidation="value",
        TotalCashValue="cash",
        SettledCash="settled",
        BuyingPower="buying_power",
        AvailableFunds="available",
    )
    points = []
    session = None
    gap = True
    validated: set[tuple[str, Any]] = set()
    pending: dict[tuple[str, Any], dict[str, Any]] = {}
    guarded = {
        (e["session"], e["payload"].get("request_id"))
        for e in events
        if e["kind"] == "pnl_validated"
    }
    pending_since = None
    fill_order = None
    for e in events:
        p, kind = e["payload"], e["kind"]
        if e["session"] != session:
            session = e["session"]
            state = dict.fromkeys(state)
            gap = True
        if kind in {"disconnected", "closed"} or (kind == "error" and p.get("fatal")):
            gap = True
            continue
        if kind == "intent" and "fill_pnl_reference" in p:
            fill_order = f"{p['client_id']}:{p['order_id']}"
            state.update(dict.fromkeys(PNL_FIELDS))
        elif kind == "fill_pnl_held":
            fill_order = p["order_key"]
            state.update(dict.fromkeys(PNL_FIELDS))
        elif kind == "fill_pnl_confirmed" and fill_order == p["order_key"]:
            fill_order = None
            key = (e["session"], p["request_id"])
            sample = pending.get(key, {})
            validated.add(key)
            if sample.get("received_at") == p["sample_received_at"]:
                state.update({k: sample.get(k) for k in PNL_FIELDS})
        elif kind == "value" and p["tag"] in tags and p["currency"] in {"", "BASE", currency}:
            parsed = money(p["value"])
            state[tags[p["tag"]]] = str(parsed) if parsed is not None else None
        elif kind == "value" and p["tag"] == "SettledCashByDate" and p["currency"] == currency:
            day = (
                datetime.fromisoformat(e["received_at"])
                .astimezone(ZoneInfo("America/New_York"))
                .date()
            )
            settled = settled_schedule(p["value"], on_date=day)
            state["settled"] = str(settled) if settled is not None else None
        elif kind == "pnl":
            key = (e["session"], p.get("request_id"))
            if (pending_since is None and snapshot.pnl.get("validated") is False
                and not snapshot.pnl.get("fill_pending")
                and key == (snapshot.session, snapshot.pnl.get("request_id"))):
                pending_since = e["received_at"]
            pending[key] = {**p, "received_at": e["received_at"]}
            if fill_order is not None or (key in guarded and key not in validated):
                continue
            state.update({k: p.get(k) for k in PNL_FIELDS})
        elif kind == "pnl_validated":
            if fill_order is not None:
                continue
            key = (e["session"], p.get("request_id"))
            validated.add(key)
            state.update({k: pending.get(key, {}).get(k) for k in PNL_FIELDS})
        else:
            continue
        points.append(dict(time=e["received_at"], session=session, gap=gap, **state))
        gap = False
    risk = account_risk(events)
    # Report each daily budget independently of the submission stop.
    budget_blocks = []
    for name, limit in risk["limits"].items():
        if limit is not None:
            reason = order_risk_reason({**risk, "stop": None, "limits": {name: limit}})
            if reason:
                budget_blocks.append(reason)
    report_snapshot = snapshot.to_dict()
    if fill_order is not None or snapshot.pnl.get("fill_pending"):
        report_snapshot["pnl"].update(dict.fromkeys(PNL_FIELDS), validated=False, fill_pending=True)
    return mask_account_data(
        dict(
            snapshot=report_snapshot,
            currency=currency,
            points=points,
            latest=state,
            pnl_pending_since=pending_since,
            funding=funding or {},
            risk=risk,
            budget_blocks=budget_blocks,
            recorded_status=_recorded_status(events, snapshot),
            working_orders=sum(o.get("status") not in TERMINAL_ORDER_STATES
                               for o in snapshot.orders),
            period=dict(
                start=events[0]["received_at"] if events else None,
                end=events[-1]["received_at"] if events else None,
                generated_at=datetime.now(UTC).isoformat(),
            ),
            runs=run_reports(events, snapshot),
            comparison=comparison,
            operator=controls.status() if controls is not None else None,
        ),
        snapshot.account,
    )


def _browser_data(data: dict[str, Any]) -> dict[str, Any]:
    """Keep custom settings and initial state local to the Python comparison API."""
    rows = []
    for run in data.get("runs", []):
        row = run.copy()
        strategy = row.pop("strategy", None)
        if strategy:
            row["strategy_name"] = strategy.get("name")
            row["lookback"] = strategy.get("lookback")
        elif row.get("execution", {}).get("kind") == "equity":
            row["strategy_name"] = "Above SMA"
        elif row.get("execution", {}).get("kind") == "option":
            row["strategy_name"] = row["execution"].get("entry_when")
        rows.append(row)
    return {**data, "runs": rows}


@cache
def _dashboard_assets(mode: str) -> tuple[Template, str, str]:
    assets = files("pyibquant.visualization")
    layout = Template(assets.joinpath(f"dashboard-{mode}.html").read_text("utf-8"))
    styles = assets.joinpath("dashboard.css").read_text("utf-8")
    common = assets.joinpath("dashboard.js").read_text("utf-8")
    script = assets.joinpath(f"dashboard-{mode}.js").read_text("utf-8")
    return layout, styles, common + "\n" + script


def render(data: dict[str, Any], *, live: bool = False) -> str:
    """Embed packaged assets for localhost serving and portable saved reports."""
    encoded = json.dumps(_browser_data(data), allow_nan=False)
    # A JSON script element still needs HTML-safe text, even with an inert MIME type.
    encoded = encoded.replace("<", "\\u003c").replace("&", "\\u0026")
    layout, styles, script = _dashboard_assets("live" if live else "report")
    return layout.substitute(styles=styles, data=encoded, script=script)


def write_report(
    events: list[dict[str, Any]],
    snapshot: AccountSnapshot,
    path: str | Path,
    *,
    funding: dict[str, Any] | None = None,
    comparison: dict[str, Any] | None = None,
) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = payload(events, snapshot, funding=funding, comparison=comparison)
    target.write_text(render(data), encoding="utf-8")
    with target.with_suffix(".csv").open("w", newline="") as stream:
        fields = ["time", "session", "gap", *data["latest"]]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(data["points"])
    summaries = [
        dict(
            run_id=r["run_id"],
            symbol=r["symbol"],
            status=r["status"],
            realized_pnl=r["realized_pnl"],
            unrealized_pnl=r["unrealized_pnl"],
            net_pnl=r["net_pnl"],
            commissions=r["commissions"],
            gross_exposure=r["gross_exposure"],
            observed_drawdown=r["observed_drawdown"],
            complete=r["complete"],
            issues="; ".join(r["issues"]),
        )
        for r in data["runs"]
    ]
    columns = [
        "run_id",
        "symbol",
        "status",
        "realized_pnl",
        "unrealized_pnl",
        "net_pnl",
        "commissions",
        "gross_exposure",
        "observed_drawdown",
        "complete",
        "issues",
    ]
    with target.with_name(target.stem + "-runs.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(summaries)
    with target.with_name(target.stem + "-run-points.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "run_id",
                "time",
                "session",
                "gap",
                "net",
                "realized",
                "exposure",
                "drawdown",
            ],
        )
        writer.writeheader()
        writer.writerows(
            dict(run_id=r["run_id"], **point) for r in data["runs"] for point in r["points"]
        )
    columns = [
        "run_id",
        "exec_id",
        "order_id",
        "client_id",
        "symbol",
        "side",
        "quantity",
        "price",
        "commission",
        "fee_currency",
        "broker_time",
        "received_at",
    ]
    with target.with_name(target.stem + "-fills.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(
            dict(run_id=r["run_id"], **fill) for r in data["runs"] for fill in r["executions"]
        )
    return target.resolve()


def serve(
    broker: PaperBroker,
    port: int = 0,
    *,
    controls: PaperControls | None = None,
    comparison: dict[str, Any] | None = None,
) -> ThreadingHTTPServer:
    """Observe local paper runs. HTTP requests can never invoke operator controls."""
    if controls is not None and controls.broker is not broker:
        raise ValueError("Dashboard controls belong to another broker")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            # Local data must not become readable through a rebinding Host name.
            host = urlsplit("//" + self.headers.get("Host", "")).hostname
            if host not in {"127.0.0.1", "localhost"}:
                self.send_error(403)
                return
            route = urlsplit(self.path).path
            if route not in {"/", "/data"}:
                self.send_error(404)
                return
            data = payload(
                broker.journal.events(broker.account),
                broker.snapshot(),
                funding=broker.funding(),
                controls=controls,
                comparison=comparison,
            )
            body = (
                json.dumps(_browser_data(data), allow_nan=False)
                if route == "/data" else render(data, live=True)
            ).encode()
            self.send_response(200)
            self.send_header(
                "Content-Type",
                "application/json" if route == "/data" else "text/html; charset=utf-8",
            )
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
