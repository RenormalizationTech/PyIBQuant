"""Fresh disconnected sessions can only restore a paused, reconciled paper run."""

from dataclasses import replace
from unittest.mock import Mock

import pytest
from test_broker import Adapter
from test_paper_runner import feed, running

from pyibquant import BrokerError, PaperBroker
from pyibquant.trading.profile import PaperProfile
from pyibquant.trading.recovery import recover_runner


@pytest.fixture
def saved(tmp_path):
    profile = PaperProfile(journal=tmp_path / "reconnect.sqlite3", broker_client_id=272, window=2)
    adapter = Adapter()
    with PaperBroker(adapter, profile.journal, account="DUABC123", readonly=False,
                     paper_confirmed=True) as broker:
        adapter.refresh(broker.account)
        broker.wait_ready(0.5)
        runner = running(broker, feed(), dry=False)
        broker._record("disconnected", {})
        runner.stop()
    return profile, runner.run_id


def replacement(profile, *, readonly=True):
    adapter = Adapter()
    broker = PaperBroker(adapter, profile.journal, account="DUABC123", readonly=readonly,
                         paper_confirmed=not readonly)
    adapter.refresh(broker.account)
    broker.wait_ready(0.5)
    return broker


def test_retry_replaces_sessions_and_never_repeats_operator_block(saved, monkeypatch):
    profile, run_id = saved
    first, second = replacement(profile), replacement(profile)
    first.reconcile = Mock(side_effect=BrokerError("Broker is disconnected"))
    connect = Mock(side_effect=[ConnectionRefusedError(), first, second])
    monkeypatch.setattr(PaperBroker, "ibkr", connect)
    delay = Mock()
    monkeypatch.setattr("pyibquant.trading.recovery.sleep", delay)
    with pytest.raises(TimeoutError, match="operator"):
        with recover_runner(profile, run_id, attempts=4, timeout=2) as runner:
            assert runner.run_id == run_id and runner.status == "paused"
            assert runner.broker is second
            assert runner.broker.snapshot().complete
            assert first._closed
            assert connect.call_args.kwargs["timeout"] == 2
            assert connect.call_args.kwargs["client_id"] == 272
            assert connect.call_args.kwargs["account"] == "DUABC123"
            assert connect.call_args.kwargs["readonly"]
            assert not connect.call_args.kwargs["paper_confirmed"]
            with pytest.raises(BrokerError, match="explicitly enabled"):
                runner.resume(feed())
            raise TimeoutError("operator")
    assert second._closed
    assert [call.args for call in delay.call_args_list] == [(1,), (2,)]
    assert connect.call_count == 3
    for client in (first, second):
        client._adapter.send_order.assert_not_called()
        client._adapter.cancel_order.assert_not_called()


def test_enabled_recovery_stays_paused_and_never_replaces_checkpoint(saved, monkeypatch):
    profile, run_id = saved
    broker = replacement(profile, readonly=False)
    connect = Mock(return_value=broker)
    monkeypatch.setattr(PaperBroker, "ibkr", connect)
    with recover_runner(profile, run_id, execute=True) as runner:
        assert runner.status == "paused"
        assert connect.call_args.kwargs["paper_confirmed"]
        assert not connect.call_args.kwargs["readonly"]
    broker._adapter.send_order.assert_not_called()
    broker._adapter.cancel_order.assert_not_called()
    with replacement(profile) as observer:
        assert not any(
            e["kind"] == "runner_checkpoint" and e["session"] == broker.session
            for e in observer.journal.events()
        )


def test_unknown_send_is_not_retried_or_canceled(saved, monkeypatch):
    profile, run_id = saved
    broker = replacement(profile)
    broker._record("intent", dict(
        order_id=10, client_id=272, tag=run_id, order_ref="pyibquant:10", symbol="AAPL",
        quantity="1", side="BUY", con_id=100, status="PendingSubmit",
    ))
    broker._record("send_unknown", dict(order_id=10, client_id=272))
    connect = Mock(return_value=broker)
    monkeypatch.setattr(PaperBroker, "ibkr", connect)
    with pytest.raises(BrokerError, match="uncertain"):
        with recover_runner(profile, run_id):
            pytest.fail("Uncertain send should block recovery")
    connect.assert_called_once()
    assert broker._closed
    broker._adapter.send_order.assert_not_called()
    broker._adapter.cancel_order.assert_not_called()


@pytest.mark.parametrize("error, count", [
    (BrokerError("Broker handshake failed: timeout"), 2),
    (TimeoutError(), 2),
    (BrokerError("Selected account is not in managedAccounts"), 1),
])
def test_exhaustion_and_permanent_errors(saved, monkeypatch, error, count):
    profile, run_id = saved
    connect = Mock(side_effect=error)
    monkeypatch.setattr(PaperBroker, "ibkr", connect)
    monkeypatch.setattr("pyibquant.trading.recovery.sleep", Mock())
    with pytest.raises(type(error)):
        with recover_runner(profile, run_id, attempts=2):
            pytest.fail("Connection failed")
    assert connect.call_count == count


def test_wrong_identity_and_invalid_bounds_never_connect(saved, monkeypatch):
    profile, run_id = saved
    connect = Mock(side_effect=AssertionError("No connection expected"))
    monkeypatch.setattr(PaperBroker, "ibkr", connect)
    for options in (dict(attempts=True), dict(attempts=0), dict(attempts=6),
                    dict(timeout=float("nan")), dict(timeout=121), dict(execute="true")):
        with pytest.raises(ValueError), recover_runner(profile, run_id, **options):
            pytest.fail("Invalid options")
    for options in (dict(symbol="SPY"), dict(broker_client_id=271), dict(account="DU321")):
        with pytest.raises(BrokerError), recover_runner(replace(profile, **options), run_id):
            pytest.fail("Wrong identity")
    with pytest.raises(ValueError), recover_runner(profile, "partial"):
        pytest.fail("Partial run identity")
    connect.assert_not_called()
