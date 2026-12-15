"""Exercise offline comparison through actual simulation and paper journal reducers."""

import json
import runpy
import sys
from decimal import Decimal

import pytest
from test_broker import broker as broker
from test_run_performance import fill, order
from test_simulation import feed

from pyibquant.comparison import compare_run
from pyibquant.simulation import CompletedBarTarget, NextOpen, TargetStrategy, simulate
from pyibquant.strategy import builtin_strategy
from pyibquant.trading.performance import payload
from pyibquant.trading.run_performance import run_reports


def simulation(**kwargs):
    return simulate(
        {"stock": feed(symbol="AAPL", instrument_id=100, **kwargs)},
        TargetStrategy("stock", lambda context: 3), execution=NextOpen(commission=1),
    )


def paper(broker):
    broker._record("runner_start", dict(run_id="strategy", symbol="AAPL", dry_run=False))
    broker._record("intent", order(1, "BUY", 3, filled=0))
    broker._record("execution", fill(1, "BOT", 1, 11, 1, "first"))
    broker._record("execution", {
        **fill(1, "BOT", 2, 14, 1, "second"), "cumulative_quantity": "3",
    })
    broker._record(
        "portfolio",
        dict(con_id=100, symbol="AAPL", currency="USD", quantity="3", market_price="15"),
    )
    broker._record("runner_stop", dict(run_id="strategy"))
    return payload(broker.journal.events(), broker.snapshot())["runs"][0]


def test_partial_executions_weighted_without_matching_by_index(broker):
    run = paper(broker)
    result = simulation()
    report = compare_run(result, run)
    assert report == compare_run(result.to_dict(), run)
    json.dumps(report, allow_nan=False)
    assert "DUABC123" not in str(report)
    rows = {row["metric"]: row for row in report["metrics"]}
    assert rows["Buy VWAP (USD)"]["paper"] == "13"
    assert rows["Buy quantity"]["difference"] == "0"
    assert rows["Sell VWAP (USD)"]["difference"] is None
    assert rows["Executions"]["difference"] == "1"
    assert Decimal(rows["Net P&L (USD)"]["difference"]) == -4
    assert Decimal(rows["Commissions (USD)"]["difference"]) == 1


def test_reject_mismatched_contract_or_observation(broker):
    run = paper(broker)
    with pytest.raises(ValueError, match="contract IDs"):
        compare_run(simulation(), {**run, "instrument_id": 101})
    with pytest.raises(ValueError, match="Observation"):
        compare_run(simulation(), {**run, "mode": "observation"})
    with pytest.raises(ValueError, match="instruments differ"):
        compare_run(simulation(), {**run, "symbol": "OTHER"})
    with pytest.raises(ValueError, match="conflicts"):
        compare_run(simulation(option=True), run)


def test_missing_fees_and_incomplete_evidence(broker):
    broker._record("runner_start", dict(run_id="strategy", symbol="AAPL", dry_run=False))
    broker._record("intent", order(1, "BUY", 1, filled=0))
    broker._record("execution", fill(1, "BOT", 1, 12, None))
    run = run_reports(broker.journal.events(), broker.snapshot())[0]
    data = compare_run(simulation(), run)
    assert data["metrics"][0]["paper"] is None
    assert data["metrics"][1]["difference"] is None
    assert any("fees and marks" in warning for warning in data["warnings"])
    data = compare_run(simulation(), {**run, "complete": False})
    assert all(row["paper"] is None and row["difference"] is None for row in data["metrics"])


def test_unresolved_execution_issues_suppress_paper_totals(broker):
    result = simulation()
    saved = compare_run(result, paper(broker))
    assert any(row["paper"] is not None for row in saved["metrics"])

    # A conflicting replay leaves the latest accepted fill intact. Its quantity
    # still balances, so the unresolved issue must independently block attribution.
    broker._record("execution", fill(1, "BOT", 1, 12, 1, "first"))
    snapshot = broker.snapshot()
    assert snapshot.complete and snapshot.execution_issues
    data = payload(broker.journal.events(), snapshot, comparison=saved)
    run = data["runs"][0]
    assert not run["complete"] and run["net_pnl"] is None
    assert run["observed_drawdown"] is None
    assert all(point["net"] is None for point in run["points"])
    report = compare_run(result, {**run, "complete": True})
    for comparison in (data["comparison"], report):
        assert any("do not reconcile" in warning for warning in comparison["warnings"])
        assert all(row["paper"] is None and row["difference"] is None
                   for row in comparison["metrics"])
    assert any(row["paper"] is not None for row in saved["metrics"])


def test_option_comparison_checks_traded_contract_independently_of_underlying(broker):
    contract = dict(asset_type="OPT", multiplier="100")
    broker._record("runner_checkpoint", dict(
        run_id="strategy", symbol="AAPL", instrument_id=900, config={"dry_run": False},
        execution=dict(kind="option", instrument_id=100, multiplier="100"),
    ))
    broker._record("intent", {**order(1, "BUY", 1, filled=0), **contract})
    broker._record("execution", {**fill(1, "BOT", 1, 12, 1), **contract})
    broker._record(
        "portfolio", dict(con_id=100, symbol="AAPL", currency="USD", quantity="1",
                          market_price="15", **contract),
    )
    run = run_reports(broker.journal.events(), broker.snapshot())[0]
    data = compare_run(simulation(option=True), run)
    assert Decimal(data["metrics"][0]["paper"]) == 299
    with pytest.raises(ValueError, match="multipliers"):
        compare_run(simulation(option=True, multiplier=50), run)


def test_identity_and_sizing_drift(broker):
    strategy = builtin_strategy("momentum", window=1)
    result = simulate(
        {"stock": feed(symbol="AAPL", instrument_id=100)}, CompletedBarTarget("stock", strategy),
    )
    run = {**paper(broker), "strategy": strategy.identity(), "config": {"quantity": 1}}
    assert not any("sizing" in w for w in compare_run(result, run)["warnings"])
    run["config"]["quantity"] = 2
    assert any("sizing" in w for w in compare_run(result, run)["warnings"])


def test_compare_paper_example_offline(broker, tmp_path, monkeypatch):
    paper(broker)
    path = simulation().save(tmp_path / "simulation.json")
    output = tmp_path / "report.html"
    monkeypatch.setattr(sys, "argv", [
        "compare_paper", "--simulation", str(path), "--journal", str(tmp_path / "paper.sqlite3"),
        "--run-id", "strategy", "--output", str(output),
    ])
    runpy.run_path("examples/compare_paper.py", run_name="__main__")
    assert '"paper": "13"' in output.read_text()


def test_holdout_uses_only_training_winner_and_resets_state(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["compare_holdout", "--output-dir", str(tmp_path)])
    runpy.run_path("examples/compare_holdout.py", run_name="__main__")
    training = [json.loads(path.read_text()) for path in tmp_path.glob("train-*.json")]
    assert len(training) == 2
    winner = max(training, key=lambda r: r["metrics"]["final_equity"])
    holdout = json.loads((tmp_path / "holdout.json").read_text())
    assert holdout["provenance"]["strategy"] == winner["provenance"]["strategy"]
    assert holdout["initial_cash"] == winner["initial_cash"] == 1000
    for run in training:
        assert run["equity_curve"][-1]["timestamp"] < holdout["equity_curve"][0]["timestamp"]
    assert winner["metrics"]["final_equity"] > 1000 > holdout["metrics"]["final_equity"]
