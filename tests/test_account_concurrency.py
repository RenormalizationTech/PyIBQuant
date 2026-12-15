"""Exercise paper stop and rearm ordering with stalled transport and local journals."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event

import pytest
from test_broker import Adapter
from test_broker import broker as broker

from pyibquant import BrokerError, PaperBroker
from pyibquant.trading.checkpoint import RunLease


@contextmanager
def stalled_call(monkeypatch, adapter, method, command, *args):
    """Wait for the exact adapter call before starting a competing command."""
    entered, release = Event(), Event()
    original = getattr(adapter, method)

    def stalled(*values):
        entered.set()
        assert release.wait(5), "Competing command did not release the adapter"
        return original(*values)

    monkeypatch.setattr(adapter, method, stalled)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = pool.submit(command, *args)
        try:
            assert entered.wait(2), f"Did not reach {method}"
            yield pool, pending
        finally:
            release.set()


@pytest.mark.parametrize("second_client", [False, True])
def test_slow_rearm_cannot_clear_a_new_stop_even_with_same_reason(
    broker, monkeypatch, second_client,
):
    broker.halt_orders("operator")
    with PaperBroker(Adapter(), broker.journal.path, account=broker.account) as observer:
        stop = observer.halt_orders if second_client else broker.halt_orders
        with stalled_call(
            monkeypatch, broker._adapter, "refresh", broker.rearm_orders, "reviewed",
        ) as (pool, pending):
            pool.submit(stop, "operator").result(timeout=2)
            assert broker.account_risk()["stop"]["reason"] == "operator"
        with pytest.raises(BrokerError, match="stop changed"):
            pending.result()
        assert observer.account_risk()["stop"] is not None
        broker.rearm_orders("reviewed second stop")
        assert observer.account_risk()["stop"] is None


def test_stop_preempts_in_flight_resolution_before_intent(broker, monkeypatch):
    with stalled_call(
        monkeypatch, broker._adapter, "resolve", broker.submit_limit, "AAPL", "BUY", 1, 10,
    ) as (pool, pending):
        pool.submit(broker.halt_orders, "pause").result(timeout=2)
        assert broker.account_risk()["stop"]["reason"] == "pause"
    with pytest.raises(BrokerError, match="stop is latched"):
        pending.result()
    assert broker.account_risk()["orders"] == 0
    broker._adapter.send_order.assert_not_called()


def test_slow_cancel_leaves_state_lock_available_to_stop_and_callbacks(broker, monkeypatch):
    oid = broker.submit_limit("AAPL", "BUY", 1, 10)
    with stalled_call(
        monkeypatch, broker._adapter, "cancel_order", broker.cancel, oid,
    ) as (pool, pending):
        pool.submit(broker.halt_orders, "pause").result(timeout=2)
        assert broker.account_risk()["stop"] is not None
        pool.submit(broker._record, "order_status", dict(
            order_id=oid, client_id=272, status="Cancelled", filled="0", remaining="0",
        )).result(timeout=2)
    pending.result()
    assert broker.snapshot().orders[0]["status"] == "Cancelled"


def test_final_send_stays_serialized_with_durable_stop(broker, monkeypatch):
    with stalled_call(
        monkeypatch, broker._adapter, "send_order", broker.submit_limit, "AAPL", "BUY", 1, 10,
    ) as (pool, pending):
        lease = RunLease(broker.journal.path, "funding")
        with pytest.raises(BrokerError, match="Another local"):
            lease.acquire()
        stop = pool.submit(broker.halt_orders, "pause")
    assert pending.result() == 10
    stop.result()
    events = [e["kind"] for e in broker.journal.events(broker.account)]
    assert events.index("intent") < events.index("account_order_stop")
    assert broker.account_risk()["stop"]["reason"] == "pause"
    with pytest.raises(BrokerError, match="Resolve working"):
        broker.rearm_orders("try to rearm")
    assert broker.account_risk()["stop"] is not None


def test_unseen_external_funding_changes_block_rearm(broker, monkeypatch):
    broker.halt_orders("operator")
    with PaperBroker(Adapter(), broker.journal.path, account=broker.account) as observer:
        with stalled_call(
            monkeypatch, broker._adapter, "refresh", broker.rearm_orders, "reviewed",
        ) as (_, pending):
            observer._record("fee", dict(exec_id="unseen", fee_currency="USD", commission="1"))
        with pytest.raises(BrokerError, match="Funding changed"):
            pending.result()
        assert observer.account_risk()["stop"] is not None
