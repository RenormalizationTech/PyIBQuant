"""Offline, run-attributed comparison of simulation and paper execution reports."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from typing import Any

from .broker import money
from .simulation import SimulationResult
from .trading.ledger import contract_multiplier
from .trading.run_performance import UNRECONCILED_PAPER, number


def _check_instrument(
    metadata: Mapping[str, Any], run: Mapping[str, Any], warnings: list[str],
) -> None:
    symbol = metadata["symbol"]
    asset = metadata["asset_type"]
    execution = run.get("execution") or {}
    if symbol != run["symbol"] or execution.get("kind", asset) != asset:
        raise ValueError("Simulation and paper instruments differ")
    contract = execution if asset == "option" else run
    simulation_id = metadata.get("instrument_id")
    paper_ids = {contract.get("instrument_id")}
    expected_type = {"equity": "STK", "option": "OPT"}[asset]
    multiplier = money(metadata["multiplier"])
    if asset == "option" and execution and money(execution.get("multiplier")) != multiplier:
        raise ValueError("Option multipliers differ")
    for row in (*run["orders"], *run["executions"]):
        if (row.get("symbol") != symbol or row.get("currency") != "USD"
                or row.get("asset_type", "STK") != expected_type
                or contract_multiplier(row) != multiplier):
            raise ValueError("Paper order or fill conflicts with simulation instrument")
        paper_ids.add(row.get("con_id"))
    paper_ids.discard(None)
    if len(paper_ids) > 1 or (simulation_id and paper_ids and simulation_id not in paper_ids):
        raise ValueError("Simulation and paper contract IDs differ")
    if not simulation_id or not paper_ids:
        if asset == "option":
            raise ValueError("Option comparison requires exact contract IDs")
        warnings.append("Equity matched by symbol only. Verify the contract ID.")


def _side_totals(
    fills: list[dict[str, Any]], sides: set[str],
) -> tuple[Decimal, Decimal | None]:
    quantity = Decimal(0)
    cost = Decimal(0)
    for fill in fills:
        if fill["side"] in sides:
            units, price = money(fill["quantity"]), money(fill["price"])
            if units is None or units <= 0 or price is None or price <= 0:
                raise ValueError("Invalid execution quantity or price")
            quantity += units
            cost += units * price
    return quantity, cost / quantity if quantity else None


def _comparison_metrics(
    sim: Mapping[str, Any], run: Mapping[str, Any], *, complete: bool,
) -> list[dict[str, Any]]:
    """Suppress all observed values when the paper ledger is incomplete."""
    metrics = []

    def add(label: str, modeled: Any, observed: Any) -> None:
        left = money(modeled)
        right = money(observed) if complete else None
        delta = right - left if left is not None and right is not None else None
        metrics.append(dict(metric=label, simulation=number(left), paper=number(right),
                            difference=number(delta)))

    net = Decimal(str(sim["metrics"]["final_equity"])) - Decimal(str(sim["initial_cash"]))
    add("Net P&L (USD)", net, run["net_pnl"])
    add("Commissions (USD)", sim["metrics"]["commissions"], run["commissions"])
    add("Orders", len(sim["orders"]), run["order_count"])
    add("Executions", len(sim["fills"]), run["execution_count"])
    for side, aliases in (("Buy", {"BUY", "BOT"}), ("Sell", {"SELL", "SLD"})):
        quantity, price = _side_totals(sim["fills"], {side.lower()})
        actual, vwap = _side_totals(run["executions"] if complete else [], aliases)
        add(f"{side} quantity", quantity, actual)
        add(f"{side} VWAP (USD)", price, vwap)

    return metrics


def compare_run(
    simulation: SimulationResult | Mapping[str, Any], run: Mapping[str, Any],
) -> dict[str, Any]:
    """Compare a SimulationResult or its saved JSON with one run_reports() row.

    Each side covers its entire supplied window. Differences are paper minus
    simulation. Split executions are aggregated by side, never matched by index.
    The caller selects the experiment, strategy and corresponding paper run.
    """
    sim = simulation.to_dict() if isinstance(simulation, SimulationResult) else simulation
    if sim["schema_version"] != 1 or sim["currency"] != "USD":
        raise ValueError("Expected a schema 1 USD simulation")
    if run["mode"] != "paper execution":
        raise ValueError("Observation runs have no paper execution results")
    inputs = sim["provenance"]["inputs"]
    traded = {order["instrument"] for order in sim["orders"]}
    if not traded:
        traded = set(inputs)
    if len(traded) != 1:
        raise ValueError("Compare one traded instrument per simulation")
    key = next(iter(traded))
    source = inputs[key]
    warnings: list[str] = []
    _check_instrument(source["metadata"], run, warnings)
    target = sim["provenance"]["strategy"].get("completed_bar_target")
    if not target or not run.get("strategy"):
        warnings.append("Verify the strategy and sizing manually. Identity is unavailable.")
    elif (target["strategy"] != run["strategy"]
          or target["quantity"] != run["config"].get("quantity")):
        warnings.append("Strategy identity or sizing differs between runs.")
    if source["metadata"]["interval"] != "1min":
        warnings.append("Simulation interval differs from the one-minute paper signal feed.")

    start, end = sim["equity_curve"][0]["timestamp"], sim["equity_curve"][-1]["timestamp"]
    paper_start = run["started_at"]
    paper_end = max(
        [run["updated_at"], *(point["time"] for point in run["points"])],
        key=datetime.fromisoformat,
    )
    if datetime.fromisoformat(end) <= datetime.fromisoformat(paper_start) or (
        datetime.fromisoformat(start) >= datetime.fromisoformat(paper_end)
    ):
        warnings.append("Periods do not overlap. Differences describe separate experiments.")
    elif (start, end) != (paper_start, paper_end):
        warnings.append("Windows differ. Full runs are compared without trimming or rescaling.")
    if run["status"] != "stopped":
        warnings.append("Paper run is not confirmed stopped. Values may change.")
    if run["positions"]:
        warnings.append("Open paper holdings use last observed marks, which can be stale.")
    complete = bool(run["complete"] and not run.get("execution_issues"))
    if not complete:
        warnings.append(UNRECONCILED_PAPER)
    elif run["net_pnl"] is None:
        warnings.append("Paper net P&L is unavailable. Check fees and marks.")

    return dict(
        run_id=run["run_id"], symbol=run["symbol"], input_fingerprint=source["fingerprint"],
        simulation_start=start, simulation_end=end, paper_start=paper_start, paper_end=paper_end,
        metrics=_comparison_metrics(sim, run, complete=complete), warnings=warnings,
    )
