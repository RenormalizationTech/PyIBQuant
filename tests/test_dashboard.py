"""Paper operator lifecycle, reporting and isolation, all with an offline broker."""

import json
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Event
from unittest.mock import Mock

import pytest
from test_broker import broker as broker
from test_paper_runner import feed
from test_run_performance import fill, order

from pyibquant import BrokerError
from pyibquant.trading.controls import PaperControls
from pyibquant.trading.offline import load_account
from pyibquant.trading.performance import _browser_data, payload, render, serve, write_report
from pyibquant.trading.runner import EquityRunner, RunnerConfig


def test_local_controls_and_durable_halt(broker):
    runner = EquityRunner(broker, RunnerConfig("AAPL"))
    other = EquityRunner(broker, RunnerConfig("AAPL"))
    local = PaperControls(broker, [runner, other])
    with pytest.raises(KeyError):
        local.start("unknown", feed())
    with pytest.raises(BrokerError, match="running strategy"):
        local.pause(runner.run_id)
    local.start(runner.run_id, feed())
    local.start(other.run_id, feed())
    local.pause(runner.run_id)
    assert runner.status == "paused" and other.status == "running"
    state = payload(broker.journal.events(), broker.snapshot(), controls=local)
    assert [r["status"] for r in state["operator"]["runners"]] == ["paused", "running"]
    assert all(run["instrument_id"] == 100 for run in state["runs"])
    assert all(run["execution"] == {"kind": "equity"} for run in state["runs"])
    local.emergency_stop("Testing stop")
    assert local.status()["halted"]
    assert runner.status == other.status == "stopped"
    assert broker.account_risk()["stop"]["reason"] == "Testing stop"
    with pytest.raises(BrokerError, match="Emergency"):
        PaperControls(broker, [other]).start(other.run_id, feed())
    broker._adapter.send_order.assert_not_called()
    broker._adapter.cancel_order.assert_not_called()


def test_operator_rejects_other_brokers_and_duplicate_identity(broker):
    runner = EquityRunner(broker, RunnerConfig("AAPL"))
    with pytest.raises(ValueError, match="Duplicate"):
        PaperControls(broker, [runner, runner])
    with pytest.raises(ValueError, match="same broker"):
        PaperControls(Mock(), [runner])
    with pytest.raises(ValueError, match="another broker"):
        serve(Mock(), controls=PaperControls(broker, [runner]))


def test_emergency_attempts_every_stop_and_reports_failure(broker, monkeypatch):
    a = EquityRunner(broker, RunnerConfig("AAPL"))
    b = EquityRunner(broker, RunnerConfig("AAPL"))
    local = PaperControls(broker, [a, b])
    local.start(b.run_id, feed())
    monkeypatch.setattr(broker, "halt_orders", Mock(side_effect=BrokerError("busy")))
    monkeypatch.setattr(a, "stop", Mock(side_effect=OSError("disk full")))
    with pytest.raises(ExceptionGroup) as caught:
        local.emergency_stop("Test failure")
    assert [str(e) for e in caught.value.exceptions] == ["busy", "disk full"]
    assert b.status == "stopped"
    with pytest.raises(BrokerError, match="Emergency"):
        local.start(a.run_id, feed())


def test_emergency_latches_while_local_resume_is_waiting(broker, monkeypatch):
    runner = EquityRunner(broker, RunnerConfig("AAPL"))
    local = PaperControls(broker, [runner])
    entered, release, latched = Event(), Event(), Event()
    halt = broker.halt_orders

    def wait_for_feed(*args, **kwargs):
        entered.set()
        assert release.wait(5)

    def record_stop(reason):
        halt(reason)
        latched.set()

    monkeypatch.setattr(runner, "resume", wait_for_feed)
    monkeypatch.setattr(broker, "halt_orders", record_stop)
    with ThreadPoolExecutor(max_workers=2) as pool:
        resume = pool.submit(local.resume, runner.run_id, feed())
        assert entered.wait(2)
        stop = pool.submit(local.emergency_stop)
        try:
            assert latched.wait(2)
            assert broker.account_risk()["stop"] is not None
        finally:
            release.set()
        resume.result()
        stop.result()


def test_dashboard_comparison_markers_and_redaction(broker, tmp_path):
    broker._record("runner_start", dict(run_id="strategy", symbol="AAPL", dry_run=False))
    broker._record("runner_checkpoint", dict(
        run_id="strategy", status="running", config={"dry_run": False},
        strategy=dict(name="Test strategy", initial_state={"private": "sensitive state"}),
    ))
    broker._record("signal", dict(run_id="strategy", target=1, bid=99, ask=101))
    broker._record("intent", order(1, "BUY", 1, filled=0))
    broker._record("execution", fill(1, "BOT", 1, 100, 1))
    comparison = dict(run_id="strategy", symbol="AAPL", warnings=["</script>" + broker.account],
                      metrics=[dict(metric="Orders", simulation="2", paper="1", difference="-1")])
    events, snap = broker.journal.events(), broker.snapshot()
    data = payload(events, snap, comparison=comparison)
    run = data["runs"][0]
    assert run["last_signal"]["target"] == 1
    assert run["executions"][0]["first_received_at"]
    assert "sensitive state" not in str(_browser_data(data))
    assert "sensitive state" in str(run["strategy"])
    report = write_report(events, snap, tmp_path / "dash.html", comparison=comparison)
    html = report.read_text()
    assert "function drawMarkers" in html
    live = render(data, live=True)
    assert 'role="tablist"' in live and 'fetch("/data"' in live
    assert 'id="alerts"' in live and 'id="reset-widgets"' in live
    assert "Show full report" in html and 'role="tablist"' not in html
    assert "fetch(" not in html and "localStorage" not in html
    assert "sensitive state" not in html and broker.account not in html
    assert '"difference": "-1"' in html
    assert r"\u003c/script>" in html and "Test strategy" in html
    assert all(report.with_name(report.stem + suffix).is_file()
               for suffix in (".csv", "-runs.csv", "-run-points.csv", "-fills.csv"))


def test_live_routes_serve_masked_data_and_reject_other_hosts_and_paths(broker, monkeypatch):
    server = Mock(side_effect=lambda address, handler: handler)
    monkeypatch.setattr("pyibquant.trading.performance.ThreadingHTTPServer", server)
    handler = serve(broker)
    assert server.call_args.args[0] == ("127.0.0.1", 0)
    broker.halt_orders("Check open orders")

    def request(path, host="localhost:1234"):
        instance = handler.__new__(handler)
        instance.path, instance.headers = path, {"Host": host}
        instance.wfile = BytesIO()
        for name in ("send_response", "send_header", "end_headers", "send_error"):
            setattr(instance, name, Mock())
        instance.do_GET()
        return instance

    page = request("/")
    page.send_response.assert_called_once_with(200)
    assert b'id="tab-overview"' in page.wfile.getvalue()
    data = request("/data")
    data.send_header.assert_any_call("Cache-Control", "no-store")
    raw = data.wfile.getvalue()
    assert broker.account.encode() not in raw
    assert json.loads(raw)["risk"]["stop"]["reason"] == "Check open orders"
    request("/switch-mode").send_error.assert_called_once_with(404)
    request("/data", host="external.example").send_error.assert_called_once_with(403)
    assert not hasattr(handler, "do_POST")
    broker._adapter.send_order.assert_not_called()
    broker._adapter.cancel_order.assert_not_called()


def test_dashboard_retains_order_limit_and_disconnect_alongside_a_stop(broker):
    broker._record("account_limits", {"max_daily_orders": 1, "max_daily_notional": 100})
    pending = order(1, "BUY", 1, filled=0)
    pending["status"] = "Submitted"
    pending["limit_price"] = "100"
    broker._record("intent", pending)
    broker.halt_orders("Operator review")
    broker._record("pnl", dict(daily="100", realized="50", unrealized="50", request_id=15))
    broker._record("disconnected", {"message": "Connection lost"})
    broker._record("closed", {})

    events, snapshot = load_account(broker.journal.path)
    data = payload(events, snapshot)
    assert snapshot.status == "offline" and snapshot.pnl["validated"] is False
    assert data["pnl_pending_since"]
    assert data["recorded_status"] == "disconnected"
    assert data["risk"]["stop"]["reason"] == "Operator review"
    assert data["budget_blocks"] == [
        "Account daily order limit reached", "Account daily gross order notional limit reached",
    ]
    assert data["working_orders"] == 1
