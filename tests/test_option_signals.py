"""Completed-bar selected-option signals and premium exits with an offline broker."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from unittest.mock import Mock, patch

import pytest
from test_broker import broker as broker
from test_broker import drain
from test_option_orders import option_setup as option_setup
from test_option_runner import q_at
from test_paper_runner import T, advance, feed

from pyibquant import Bar, BrokerError
from pyibquant.strategy import CompletedBarStrategy
from pyibquant.trading.option_runner import OptionRunner, PremiumLimits
from pyibquant.trading.runner import EquityRunner, RunnerConfig


def test_option_callback_observes_underlying_and_restores_state(broker, option_setup):
    def decide(context, state):
        assert context.symbol == "AAPL" and context.max_quantity == 1
        assert [b.close for b in context.bars] == [99, 100]
        state["count"] += 1
        return 1

    strategy = CompletedBarStrategy("test", "1", 2, decide, initial_state={"count": 0})
    config = RunnerConfig("AAPL")
    with pytest.raises(ValueError, match="either"):
        OptionRunner(broker, config, option_setup[0], strategy=strategy, entry_when="below_sma")
    runner = OptionRunner(broker, config, option_setup[0], strategy=strategy,
                          limits=PremiumLimits(exit_above=Decimal("3.2")))
    series = feed()
    runner.start(series, at=T)
    at = advance(series)
    runner.step(series, q_at(option_setup, at), at=at)
    runner.stop()
    signals = [e["payload"] for e in broker.journal.events() if e["kind"] == "signal"]
    assert signals[-1]["target"] == 0
    with pytest.raises(BrokerError, match="strategy"):
        EquityRunner.restore(broker, runner.run_id)
    restored = EquityRunner.restore(broker, runner.run_id, strategy=strategy)
    assert restored._strategy is strategy and restored._strategy_state == {"count": 1}
    assert restored.limits == runner.limits
    broker._adapter.send_order.assert_not_called()


@pytest.mark.parametrize("signal,closes", [
    ("breakout_up", [10, 9, 11]),
    ("breakout_down", [10, 11, 9]),
    ("rebound_low", [10, 9, 10]),
    ("reversal_high", [10, 11, 10]),
])
def test_strict_underlying_targets_and_checkpoint(broker, option_setup, signal, closes):
    limits = PremiumLimits(Decimal("2"), Decimal("4"), Decimal("3.5"))
    config = RunnerConfig("AAPL", window=3)
    runner = OptionRunner(broker, config, option_setup[0], entry_when=signal, limits=limits)
    assert runner._target(closes) == 1
    assert runner._target([10, 10, 10]) == 0
    runner.start(feed(), at=T)
    runner.stop()
    restored = EquityRunner.restore(broker, runner.run_id)
    assert restored.status == "paused"
    assert restored.entry_when == signal
    assert restored.limits == limits
    assert restored.trade_instrument_id == 200
    saved = runner._execution_checkpoint()
    del saved["limits"]["max_entry"]
    with pytest.raises(BrokerError, match="premium limit"):
        OptionRunner.from_execution_checkpoint(broker, config, saved)
    broker._adapter.send_order.assert_not_called()


@pytest.mark.parametrize("kwargs", [
    {"max_entry": Decimal("NaN")}, {"exit_above": Decimal("-1")},
    {"exit_below": True}, {"exit_below": Decimal("1"), "exit_above": Decimal("1")},
    {"exit_below": Decimal("4"), "max_entry": Decimal("3")},
])
def test_invalid_limits(kwargs):
    with pytest.raises(ValueError):
        PremiumLimits(**kwargs)


def test_legacy_restore_and_window_requirement(broker, option_setup):
    config = RunnerConfig("AAPL", window=2)
    with pytest.raises(ValueError, match="three closes"):
        OptionRunner(broker, config, option_setup[0], entry_when="breakout_up")
    runner = OptionRunner(broker, config, option_setup[0])
    runner.start(feed(), at=T)
    runner.stop()
    saved = runner._execution_checkpoint()
    del saved["limits"]
    with pytest.raises(BrokerError, match="limits"):
        OptionRunner.from_execution_checkpoint(broker, config, saved)
    del saved["version"]
    del saved["exit_latched"]
    restored = OptionRunner.from_execution_checkpoint(broker, config, saved)
    assert restored.limits == PremiumLimits()


def start(broker, option_setup, limits, *, dry_run=False):
    broker._record("pnl", dict(daily="0"), T.isoformat())
    broker._record("pnl_validated", dict(request_id=None))
    broker.refresh_pnl = Mock(side_effect=lambda **kw: broker.snapshot())
    broker.refresh_risk = Mock(side_effect=lambda: broker.snapshot())
    config = RunnerConfig("AAPL", window=3, dry_run=dry_run)
    runner = OptionRunner(broker, config, option_setup[0], entry_when="breakout_up", limits=limits)
    series = feed()
    runner.start(series, at=T)
    return runner, series


def test_entry_ceiling_uses_final_grid_price(broker, option_setup):
    runner, series = start(broker, option_setup, PremiumLimits(max_entry=Decimal("3.43")))
    at = advance(series)
    broker._record("pnl", dict(daily="0", unrealized="0", realized="0"), at.isoformat())
    q = replace(q_at(option_setup, at), ask=3.42)
    assert runner.step(series, q, at=at) is None
    assert runner.status == "paused" and "maximum entry" in runner.reason
    broker._adapter.send_order.assert_not_called()
    runner.stop()


@pytest.mark.parametrize("limits", [
    PremiumLimits(exit_below=Decimal("3.20")),
    PremiumLimits(exit_above=Decimal("3.20")),
])
def test_bid_exit_overrides_breakout_in_observation(broker, option_setup, limits):
    runner, series = start(broker, option_setup, limits, dry_run=True)
    at = advance(series)
    runner.step(series, q_at(option_setup, at), at=at)
    signals = [e["payload"] for e in broker.journal.events() if e["kind"] == "signal"]
    assert signals[-1]["target"] == 0
    broker._adapter.send_order.assert_not_called()
    runner.stop()


def test_premium_exit_requires_new_signal_even_after_restore(broker, option_setup):
    runner, series = start(broker, option_setup, PremiumLimits(exit_above=Decimal("3.20")),
                           dry_run=True)
    at = advance(series)
    runner.step(series, q_at(option_setup, at), at=at)
    # Simulate restart from the last decision, without a graceful stop checkpoint.
    restored = EquityRunner.restore(broker, runner.run_id)
    restored.resume(series, at=at)
    for minute, price in enumerate((99, 102, 103), start=2):
        stamp = T + timedelta(minutes=minute)
        at = stamp + timedelta(seconds=1)
        series.update(Bar(stamp, price, price, price, price, 1))
        series.last_live_update = at
        restored.step(series, replace(q_at(option_setup, at), bid=3.10), at=at)
    signals = [e["payload"] for e in broker.journal.events() if e["kind"] == "signal"]
    assert [(s["close"], s["target"]) for s in signals] == [(100, 0), (101, 0), (99, 0), (102, 1)]
    restored.stop()
    broker._adapter.send_order.assert_not_called()


def test_premium_latch_checkpoint_validation(broker, option_setup):
    runner, _ = start(broker, option_setup, PremiumLimits(exit_above=Decimal("3.20")), dry_run=True)
    runner.stop()
    saved = runner._execution_checkpoint()
    saved["exit_latched"] = "false"
    with pytest.raises(BrokerError, match="latch"):
        OptionRunner.from_execution_checkpoint(broker, runner.config, saved)
    saved["version"] = 2
    del saved["exit_latched"]
    migrated = OptionRunner.from_execution_checkpoint(broker, runner.config, saved)
    assert migrated._exit_latched


def test_exit_sells_only_owned_contract_at_fresh_boundary(broker, option_setup):
    runner, series = start(broker, option_setup, PremiumLimits(exit_below=Decimal("3.20")))
    with patch("pyibquant.trading.option_order.datetime") as clock:
        clock.now.return_value = T
        broker.submit_option_limit(option_setup[0], "BUY", 1, 3.45,
                                   quote=q_at(option_setup, T), tag=runner.run_id)
    broker._record("execution", dict(exec_id="buy", client_id=272, order_id=10,
        con_id=200, asset_type="OPT", currency="USD", multiplier="100", side="BOT",
        quantity="1", cumulative_quantity="1", price="3.45"))
    broker._record("fee", dict(exec_id="buy", commission="1", fee_currency="USD"))
    original = broker._adapter.refresh

    def refresh(account):
        original(account)
        broker.enqueue("position", dict(con_id=200, symbol="AAPL", quantity="1"))
        drain(broker)

    broker._adapter.refresh = refresh
    broker.refresh()
    broker._adapter.allocate_id.return_value = 11
    at = advance(series)
    broker._record("pnl", dict(daily="0", unrealized="0", realized="0"), at.isoformat())
    with patch("pyibquant.trading.option_order.datetime") as clock:
        clock.now.return_value = at
        assert runner.step(series, q_at(option_setup, at), at=at) == 11
    order = broker.snapshot().orders[-1]
    assert order["side"] == "SELL" and order["con_id"] == 200
    events = broker.journal.events()
    last_intent = max(e["sequence"] for e in events if e["kind"] == "intent")
    checkpoints = [e["payload"] for e in events
                   if e["kind"] == "runner_checkpoint" and e["sequence"] < last_intent]
    assert checkpoints[-1]["execution"]["exit_latched"] is True
    assert runner.step(series, q_at(option_setup, at), at=at) is None
    runner.stop()
