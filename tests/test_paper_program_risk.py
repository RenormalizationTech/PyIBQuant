"""Durable account stops, aggregate limits and conservative reconciliation recovery."""

import json
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock

import pytest
from test_broker import Adapter, drain, status
from test_broker import broker as broker
from test_fill_pnl_guard import mark, pnl, renewal
from test_fill_pnl_guard import trading_clock as trading_clock
from test_order_recovery import execution
from test_paper_runner import T, advance, feed, quote

from pyibquant import AccountLimits, Bar, BrokerError, CompletedBarStrategy, PaperBroker
from pyibquant.cli import main
from pyibquant.trading.profile import PaperProfile
from pyibquant.trading.risk import account_risk
from pyibquant.trading.runner import EquityRunner, RunnerConfig

ACCOUNT = "DUABC123"
TRADE = "0000e1a7.5fdf05ca.01"


def enabled(adapter, path, **kwargs):
    return PaperBroker(adapter, path, account=ACCOUNT, readonly=False,
                       paper_confirmed=True, **kwargs)


@pytest.mark.parametrize(
    "limits, first, attempted, reason",
    [
        (AccountLimits(max_daily_orders=1), 40, 20, "daily order limit"),
        (AccountLimits(max_daily_notional=100), 60, 41, "daily gross order notional"),
    ],
)
def test_cancelled_intents_count_across_tags_and_restart(
    tmp_path, limits, first, attempted, reason,
):
    path = tmp_path / "paper.sqlite3"
    with enabled(Adapter(), path, account_limits=limits) as original:
        original.submit_limit("AAPL", "BUY", 1, first, tag="first")
        status(original, "Cancelled", "0", "0")
    adapter = Adapter()
    adapter.client_id = 273
    with enabled(adapter, path) as replacement:
        with pytest.raises(BrokerError, match=reason):
            replacement.submit_limit("MSFT", "BUY", 1, attempted, tag="second")
        assert replacement.account_risk()["orders"] == 1
        assert replacement.account_risk()["gross_notional"] == str(first)
        adapter.send_order.assert_not_called()
    with pytest.raises(BrokerError, match="durable journal policy"):
        enabled(Adapter(), path, account_limits=AccountLimits(max_daily_orders=9))


def test_stop_survives_restart_and_day_rollover_then_requires_explicit_rearm(tmp_path):
    path = tmp_path / "paper.sqlite3"
    with enabled(Adapter(), path) as original:
        original.halt_orders("operator stop")
    with PaperBroker(Adapter(), path, account=ACCOUNT) as readonly:
        tomorrow = datetime.now(UTC) + timedelta(days=1)
        assert account_risk(readonly.journal.events(), at=tomorrow)["stop"]["reason"] == (
            "operator stop"
        )
        with pytest.raises(BrokerError, match="explicitly enabled"):
            readonly.rearm_orders("test")
    adapter = Adapter()
    with enabled(adapter, path) as replacement:
        with pytest.raises(BrokerError, match="operator stop"):
            replacement.submit_limit("AAPL", "BUY", 1, 100)
        adapter.send_order.assert_not_called()
        replacement.rearm_orders("Reviewed reconciliation and account state")
        assert replacement.account_risk()["stop"] is None
        assert replacement.submit_limit("AAPL", "BUY", 1, 100) == 10
        adapter.send_order.assert_called_once()


def test_validated_loss_latches_without_a_new_candle(broker):
    series = feed()
    broker._record("pnl", dict(daily="0"), T.isoformat())
    broker._record("pnl_validated", dict(request_id=None))
    broker.refresh_pnl = Mock(side_effect=lambda **kwargs: broker.snapshot())
    runner = EquityRunner(broker, RunnerConfig("AAPL", window=2, dry_run=False))
    runner.start(series, at=T)
    at = T + timedelta(seconds=1)
    broker._record("pnl", dict(daily="-26"), at.isoformat())
    runner.step(series, quote(at), at=at)
    assert runner.status == "paused" and "session-loss" in runner.reason
    assert broker.account_risk()["stop"]["reason"] == runner.reason
    broker._adapter.send_order.assert_not_called()
    runner.stop()


def test_paper_preflight_and_status_are_offline(tmp_path, monkeypatch, capsys):
    path = tmp_path / "paper.sqlite3"
    with PaperBroker(Adapter(), path, account=ACCOUNT) as observer:
        observer.refresh()
        runner = EquityRunner(observer, RunnerConfig("AAPL"))
        runner.start(feed(), at=T)
        observer.halt_orders(f"Manual stop for {ACCOUNT}")
    monkeypatch.setattr(PaperBroker, "ibkr", Mock(side_effect=AssertionError("offline")))
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps(PaperProfile(journal=path, account=ACCOUNT).to_dict()))
    monkeypatch.setattr(sys, "argv", ["pyibquant", "paper", "status", "--profile", str(profile),
                                     "--run-id", runner.run_id])
    assert main() == 0
    output = capsys.readouterr().out
    result = json.loads(output)
    assert not result["connected"] and not result["order_transmission"]
    assert result["runs"][0]["recorded_status"] == "running"
    assert result["risk"]["stop"]["reason"].startswith("Manual stop")
    assert ACCOUNT not in output
    monkeypatch.setattr(sys, "argv", ["pyibquant", "paper", "preflight", "--profile", str(profile)])
    assert main() == 1
    result = json.loads(capsys.readouterr().out)
    assert not result["connected"] and not result["ready_to_trade"]
    assert any(c["name"] == "Journal order controls" and c["status"] == "fail"
               for c in result["checks"])
    PaperBroker.ibkr.assert_not_called()


def test_corrected_price_and_fee_replace_old_execution_after_replay(broker):
    broker.submit_limit("AAPL", "BUY", 1, 100, tag="strategy")
    execution(broker, exec_id=TRADE + ".01", price="99")
    broker._record("fee", dict(exec_id=TRADE + ".01", commission=".35", fee_currency="USD"))
    # New fee can arrive first. The old fee and a late old execution must not replace it.
    broker._record("fee", dict(exec_id=TRADE + ".02", commission=".41", fee_currency="USD"))
    execution(broker, exec_id=TRADE + ".02", price="100")
    execution(broker, exec_id=TRADE + ".01", price="99")
    broker._record("fee", dict(exec_id=TRADE + ".01", commission=".39", fee_currency="USD"))
    assert broker.strategy_ledger("strategy").cash_flow == -100
    assert broker.strategy_ledger("strategy").commissions == Decimal(".41")
    assert broker.snapshot().orders[0]["average_fill_price"] == "100"
    with PaperBroker(Adapter(), broker.journal.path, account=ACCOUNT) as reopened:
        assert reopened.strategy_ledger("strategy") == broker.strategy_ledger("strategy")
        assert [f["exec_id"] for f in reopened.snapshot().executions] == [TRADE + ".02"]


def test_share_decrease_requires_exact_completed_confirmation_before_recovery(tmp_path):
    with enabled(Adapter(), tmp_path / "paper.sqlite3", max_quantity=2) as b:
        b.submit_limit("AAPL", "BUY", 2, 100, tag="strategy")
        execution(b, exec_id=TRADE + ".01", quantity="2")
        execution(b, exec_id=TRADE + ".02", quantity="1", price="98")
        assert not b.reconcile().clear
        assert not b.strategy_ledger("strategy").complete
        row = dict(account=b.account, client_id=272, order_id=10, con_id=100, side="BUY",
                   order_ref=b.snapshot().orders[0]["order_ref"], perm_id=50,
                   status="Cancelled", filled="1")
        b._adapter.completed_orders = Mock(return_value=[row])
        assert b.reconcile().clear
        # Late stale callbacks could otherwise resurrect the superseded filled quantity.
        status(b, "Filled", "2", "0")
        execution(b, exec_id=TRADE + ".01", quantity="2")
        assert b.snapshot().orders[0]["status"] == "Cancelled"
        assert b.snapshot().orders[0]["average_fill_price"] == "98"
        assert b.strategy_ledger("strategy").positions == ((100, Decimal(1)),)
        assert b.strategy_ledger("strategy").complete


def test_disconnect_then_partial_fill_recovery_preserves_owned_delta(tmp_path, trading_clock):
    path = tmp_path / "paper.sqlite3"
    strategy = CompletedBarStrategy("full-size", "1", 2, lambda ctx, state: ctx.max_quantity)
    config = RunnerConfig("AAPL", window=2, quantity=2, dry_run=False)
    series = feed()
    adapter = Adapter()
    with enabled(adapter, path, max_quantity=2) as b:
        b.refresh_pnl = Mock(side_effect=lambda **kwargs: b.snapshot())
        b.refresh()
        pnl(b, T)
        b._record("pnl_validated", dict(request_id=None))
        original = EquityRunner(b, config, strategy=strategy)
        original.start(series, at=T)
        at = advance(series)
        trading_clock.current = at
        pnl(b, at)
        assert original.step(series, quote(at), at=at) == 10, original.reason
        trading_clock.current += timedelta(seconds=1)
        execution(b, quantity="1")
        b._record("fee", dict(exec_id="execution-1", commission=".35", fee_currency="USD"))
        b._record("disconnected", {"message": "socket closed"})
        assert original.step(series, quote(at), at=at) is None
        assert original.status == "paused"
        adapter.send_order.assert_called_once()
        original.stop()
    adapter = Adapter()
    adapter.allocate_id.return_value = 11
    mark_at = at + timedelta(seconds=2)
    at += timedelta(seconds=6)
    trading_clock.current = at
    with enabled(adapter, path, max_quantity=2) as b:
        refresh = adapter.refresh

        def refreshed(account):
            refresh(account)
            drain(b)
            mark(b, mark_at, 1)

        adapter.refresh = refreshed
        runner = EquityRunner.restore(b, original.run_id, strategy=strategy)
        with pytest.raises(BrokerError, match="uncertain"):
            runner.resume(series, at=at)
        adapter.send_order.assert_not_called()
        order_ref = b.snapshot().orders[0]["order_ref"]
        adapter.completed_orders = Mock(return_value=[
            dict(account=ACCOUNT, client_id=272, order_id=10, con_id=100, side="BUY",
                 order_ref=order_ref, perm_id=50, status="Cancelled", filled="1"),
        ])
        renewal(b, mark_at + timedelta(seconds=1), [("0", "0", "0")] * 3)
        runner.resume(series, at=at)
        assert runner.step(series, quote(at), at=at) is None
        stamp = T + timedelta(minutes=2)
        at = stamp + timedelta(seconds=1)
        trading_clock.current = at
        series.update(Bar(stamp, 102, 102, 102, 102, 1))
        series.last_live_update = at
        pnl(b, at, request=2)
        assert runner.step(series, quote(at), at=at) == 11
        assert adapter.send_order.call_args.args[2:4] == ("BUY", 1)
        assert runner.step(series, quote(at), at=at) is None
        adapter.send_order.assert_called_once()
        runner.stop()
