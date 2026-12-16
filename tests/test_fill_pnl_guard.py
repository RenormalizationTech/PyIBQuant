"""Synthetic order/P&L timing, with no SDK or account connection."""

import csv
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock

import pytest
from test_broker import broker as broker
from test_paper_runner import T, advance, feed, quote, running

from pyibquant import Bar, BrokerError
from pyibquant.trading.performance import payload, write_report


@pytest.fixture
def trading_clock(monkeypatch):
    class Clock(datetime):
        current = T

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz)

    monkeypatch.setattr("pyibquant.broker.datetime", Clock)
    monkeypatch.setattr("pyibquant.trading.funding.datetime", Clock)
    return Clock


def pnl(broker, at, daily="0", unrealized="0", realized="0", request=None):
    broker._record("pnl", dict(request_id=request, daily=daily, unrealized=unrealized,
                               realized=realized), at.isoformat())


def renewal(broker, start, readings, *, request=2, inspect=None):
    def renew(account):
        for seconds, (daily, unrealized, realized) in enumerate(readings):
            pnl(broker, start + timedelta(seconds=seconds), daily, unrealized, realized, request)
        if inspect is not None:
            inspect()
        return request

    broker._adapter.request_pnl = Mock(side_effect=renew)


def buy(broker, trading_clock):
    series = feed()
    runner = running(broker, series, dry=False)
    at = advance(series)
    trading_clock.current = at
    pnl(broker, at)
    q = quote(at)
    q.ask = 100.24
    assert runner.step(series, q, at=at) == 10, runner.reason
    assert broker.snapshot().orders[0]["limit_price"] == "100.3"
    broker._record("order_status", dict(client_id=272, order_id=10, status="Submitted",
                                       filled="0", remaining="1"))
    return runner, series, at


def fill(broker, at, *, side="BOT", oid=10):
    broker._record("execution", dict(exec_id=f"fill-{oid}", client_id=272, order_id=oid,
                                     con_id=100, currency="USD", side=side, quantity="1",
                                     cumulative_quantity="1", price="100.17"), at.isoformat())
    broker._record("fee", dict(exec_id=f"fill-{oid}", commission="1", fee_currency="USD"))


def mark(broker, at, held):
    broker._record("portfolio", dict(con_id=100, currency="USD", quantity=str(held),
                                     market_price="100.12"), at.isoformat())


def next_bar(series, price=95):
    at = T + timedelta(minutes=2, seconds=1)
    boundary = at - timedelta(seconds=1)
    series.update(Bar(boundary - timedelta(minutes=1), price, price, price, price, 1))
    series.update(Bar(boundary, 100, 100, 100, 100, 1))
    series.last_live_update = at
    return at


def test_buy_transients_ignored_and_confirmed_runner_can_trade_after_mark_ages(
    broker, trading_clock, tmp_path,
):
    runner, series, opened = buy(broker, trading_clock)
    before = opened + timedelta(seconds=1)
    pnl(broker, before, "-100.17")
    assert runner.step(series, quote(before), at=before) is None
    assert broker.snapshot().pnl["validated"] is False
    assert broker.account_risk()["stop"] is None

    filled = opened + timedelta(seconds=2)
    fill(broker, filled)
    pnl(broker, filled, "-101.17", "-1")
    broker._record("position", dict(con_id=100, quantity="1"), filled.isoformat())
    assert runner.step(series, quote(filled), at=filled) is None
    assert not hasattr(broker._adapter, "request_pnl")

    def report_daily(name):
        events, snapshot = broker.journal.events(), broker.snapshot()
        report = payload(events, snapshot)
        path = write_report(events, snapshot, tmp_path / name)
        with path.with_suffix(".csv").open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        assert [row["daily"] or None for row in rows] == [p["daily"] for p in report["points"]]
        return report

    def inspect_renewed():
        report = report_daily("renewing.html")
        assert report["snapshot"]["pnl"]["daily"] is None
        assert report["latest"]["daily"] is None
        assert {p["daily"] for p in report["points"]} == {None, "0"}

    mark(broker, filled + timedelta(seconds=1), 1)
    renewal(broker, filled + timedelta(seconds=2), [
        ("-100.17", "0", "0"), ("-101.17", "-1", "0"),
        ("-1.055", "-1.055", "0"), ("-1.040", "-1.040", "0"),
        ("-1.035", "-1.035", "0"), ("-1.005", "-1.005", "0"),
    ], inspect=inspect_renewed)
    checked = filled + timedelta(seconds=7)
    assert runner.step(series, quote(checked), at=checked) is None
    assert broker.snapshot().pnl["daily"] == "-1.005"
    assert broker.snapshot().pnl["validated"]
    assert runner.status == "running" and broker.account_risk()["stop"] is None
    broker._adapter.request_pnl.assert_called_once()
    report = report_daily("confirmed.html")
    assert {p["daily"] for p in report["points"]} == {None, "0", "-1.005"}
    assert report["latest"]["daily"] == "-1.005"
    assert {"-100.17", "-101.17", "-1.055"} <= {
        event["payload"]["daily"] for event in broker.journal.events() if event["kind"] == "pnl"
    }

    refresh = broker._adapter.refresh

    def positions_only(account):
        refresh(account)
        broker._record("position", dict(con_id=100, quantity="1"))

    broker._adapter.refresh = positions_only
    broker._adapter.allocate_id.return_value = 11
    at = next_bar(series)
    trading_clock.current = at
    pnl(broker, at, "-1.03", "-1.03", request=2)
    assert (at - filled).total_seconds() > 15
    assert runner.step(series, quote(at), at=at) == 11, runner.reason
    assert broker._adapter.send_order.call_args.args[2:4] == ("SELL", 1)
    runner.stop()


@pytest.mark.parametrize("readings, stops", [
    ([("-100.17", "0", "0")] * 4, False),
    ([("-101.17", "-1", "0")] * 4, False),
    ([("-26", "-26", "0"), ("-27", "-27", "0"), ("-28", "-28", "0")], True),
])
def test_repeated_inconsistent_renewal_times_out_but_confirmed_loss_latches(
    broker, trading_clock, monkeypatch, readings, stops,
):
    monkeypatch.setattr("pyibquant.broker.FILL_PNL_CONFIRM_TIMEOUT", 0.1)
    runner, series, opened = buy(broker, trading_clock)
    fill(broker, opened + timedelta(seconds=1))
    mark(broker, opened + timedelta(seconds=2), 1)
    renewal(broker, opened + timedelta(seconds=3), readings)
    at = opened + timedelta(seconds=7)
    assert runner.step(series, quote(at), at=at) is None
    assert runner.status == "paused"
    assert (broker.account_risk()["stop"] is not None) is stops
    if not stops:
        assert "timed out" in runner.reason
        assert broker.snapshot().pnl["fill_pending"]
        with pytest.raises(BrokerError, match="Pending post-order"):
            broker.submit_limit("AAPL", "BUY", 1, 100)
    broker._adapter.send_order.assert_called_once()
    runner.stop()


def test_cancelled_without_fill_recovers_without_a_portfolio_mark(broker, trading_clock):
    runner, series, opened = buy(broker, trading_clock)
    cancelled = opened + timedelta(seconds=1)
    broker._record("order_status", dict(client_id=272, order_id=10, status="Cancelled",
                                       filled="0", remaining="0"), cancelled.isoformat())
    renewal(broker, cancelled + timedelta(seconds=1), [("0", "0", "0")] * 3)
    at = cancelled + timedelta(seconds=3)
    runner.step(series, quote(at), at=at)
    assert broker.snapshot().pnl["validated"] and not broker.snapshot().positions
    assert runner.status == "running"
    at = next_bar(series, 105)
    trading_clock.current = at
    pnl(broker, at, request=2)
    broker._adapter.allocate_id.return_value = 11
    assert runner.step(series, quote(at), at=at) == 11, runner.reason
    runner.stop()


def test_stale_mark_and_quantity_only_update_cannot_confirm(broker, trading_clock, monkeypatch):
    runner, series, opened = buy(broker, trading_clock)
    fill(broker, opened + timedelta(seconds=1))
    # The fresh mark still shows the pre-fill holding. A position callback cannot renew it.
    mark(broker, opened + timedelta(seconds=2), 0)
    broker._record("position", dict(con_id=100, quantity="1"),
                   (opened + timedelta(seconds=3)).isoformat())
    at = opened + timedelta(seconds=4)
    runner.step(series, quote(at), at=at)
    assert broker.snapshot().pnl["fill_pending"]
    mark(broker, opened + timedelta(seconds=2), 1)
    at = opened + timedelta(seconds=20)
    runner.step(series, quote(at), at=at)
    assert not hasattr(broker._adapter, "request_pnl")
    monkeypatch.setattr("pyibquant.broker.monotonic", lambda: broker._fill_pnl_deadline)
    runner.step(series, quote(at), at=at)
    assert runner.status == "paused" and "timed out" in runner.reason
    broker._adapter.send_order.assert_called_once()
    runner.stop()


def pending_sell(broker, trading_clock, baseline):
    runner, series, opened = buy(broker, trading_clock)
    fill(broker, opened + timedelta(seconds=1))
    mark(broker, opened + timedelta(seconds=2), 1)
    renewal(broker, opened + timedelta(seconds=3), [("-1", "-1", "0")] * 3)
    at = opened + timedelta(seconds=6)
    runner.step(series, quote(at), at=at)
    refresh = broker._adapter.refresh

    def positions_only(account):
        refresh(account)
        broker._record("position", dict(con_id=100, quantity="1"))

    broker._adapter.refresh = positions_only
    at = next_bar(series)
    trading_clock.current = at
    # A separately validated generation may have a different day/component baseline.
    pnl(broker, at, *baseline, request=3)
    broker._record("pnl_validated", dict(request_id=3))
    broker._adapter.allocate_id.return_value = 11
    assert runner.step(series, quote(at), at=at) == 11
    fill(broker, at + timedelta(seconds=1), side="SLD", oid=11)
    mark(broker, at + timedelta(seconds=2), 0)
    broker._adapter.refresh = refresh
    return runner, at


@pytest.mark.parametrize("reported, readings, elapsed, accepted", [
    ("-2.066701", [("0", "0", "0"), ("-2.066698", "0", "-2.066701")], 3, True),
    ("-2", [("0", "0", "0")], 3, False),
    (None, [("-2", "0", "-2")], 3, False),
    ("-2", [("-3", "0", "-3")], 3, False),
    ("-0.02", [("0.01", "0", "0")], 3, False),
    ("-0.02", [("0.01", "0", "0.01")], 3, False),
    ("-2", [("-2", "0", "-2"), ("0", "0", "0")], 3, False),
    ("-2", [("0", "0", "0"), ("-2", "0", "-2")], 2, False),
])
def test_quiet_flat_exit_requires_settled_matching_realized_pnl(
    broker, trading_clock, monkeypatch, reported, readings, elapsed, accepted,
):
    runner, at = pending_sell(broker, trading_clock, ("-1", "-1", "0"))
    broker._record("fee", dict(exec_id="fill-11", commission="1", fee_currency="USD",
                               realized_pnl=reported))
    start = at + timedelta(seconds=3)
    renewal(broker, start, readings, request=4)
    monkeypatch.setattr("pyibquant.broker.FILL_PNL_CONFIRM_TIMEOUT", 0.1)
    checked = start + timedelta(seconds=elapsed)
    if accepted:
        assert broker.confirm_fill_pnl(at=checked)
        assert broker.snapshot().pnl["received_at"] == (start + timedelta(seconds=1)).isoformat()
    else:
        with pytest.raises(BrokerError, match="timed out"):
            broker.confirm_fill_pnl(at=checked)
        assert broker.snapshot().pnl["fill_pending"]
    runner.stop()


def test_quiet_exit_wakes_after_settle_without_another_callback(broker, trading_clock, monkeypatch):
    runner, at = pending_sell(broker, trading_clock, ("-1", "-1", "0"))
    broker._record("fee", dict(exec_id="fill-11", commission="1", fee_currency="USD",
                               realized_pnl="-2"))
    trading_clock.current = at + timedelta(seconds=3)
    renewal(broker, trading_clock.current, [("-2", "0", "-2")], request=4)

    def advance_clock(timeout):
        assert timeout == pytest.approx(2)
        trading_clock.current += timedelta(seconds=timeout)

    with monkeypatch.context() as clock:
        clock.setattr(broker._changed, "wait", advance_clock)
        assert broker.confirm_fill_pnl()
    assert trading_clock.current == at + timedelta(seconds=5)
    runner.stop()


def test_sell_false_gain_blocks_at_final_submission_and_can_confirm_with_offset_baseline(
    broker, trading_clock,
):
    runner, at = pending_sell(broker, trading_clock, ("7", "40", "12"))
    pnl(broker, at + timedelta(seconds=2), "107.17", "40", "12", request=3)
    assert broker.snapshot().pnl["fill_pending"]
    renewal(broker, at + timedelta(seconds=3), [
        ("107.17", "40", "12"), ("7.10", "0", "52.10"),
        ("7.08", "0", "52.08"), ("7.05", "0", "52.05"),
    ], request=4)
    assert broker.confirm_fill_pnl(at=at + timedelta(seconds=7))
    assert Decimal(broker.snapshot().pnl["daily"]) == Decimal("7.05")
    assert broker.account_risk()["stop"] is None

    # This later burst arrives during the next submission's account refresh.
    refresh = broker._adapter.refresh

    def false_gain(account):
        refresh(account)
        pnl(broker, at + timedelta(seconds=8), "107.17", "0", "52.05", request=4)

    broker._adapter.refresh = false_gain
    with pytest.raises(BrokerError, match="Pending post-order"):
        broker.submit_limit("AAPL", "BUY", 1, 100)
    assert broker._adapter.send_order.call_count == 2
    assert broker.snapshot().pnl["fill_pending"]
    report = payload(broker.journal.events(), broker.snapshot())
    assert report["latest"]["daily"] is None
    assert all(point["daily"] != "107.17" for point in report["points"])
    runner.stop()
