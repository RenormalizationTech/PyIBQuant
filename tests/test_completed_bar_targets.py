"""Causal equity target parity, checkpointed callback state and runner quote checks."""

from datetime import timedelta
from unittest.mock import Mock

import pytest
from test_broker import Adapter
from test_broker import broker as broker
from test_paper_runner import T, advance, feed, moving_clock, quote

from pyibquant import Bar, BarDataset, BrokerError, CompletedBarStrategy, PaperBroker
from pyibquant.simulation import CompletedBarTarget, Feed, simulate
from pyibquant.strategy import builtin_strategy
from pyibquant.trading.runner import EquityRunner, RunnerConfig


def frozen(series):
    series.asset_type, series.currency, series.multiplier = "equity", "USD", 1
    series.data_type, series.adjustment = "TRADES", "splits_only"
    bars = series.snapshot()
    final = bars[-1].timestamp + timedelta(minutes=1)
    series.requested_start, series.requested_end = bars[0].timestamp, final
    series.download_complete = True
    return Feed(BarDataset.from_series(series), final)


def put(series, minute, close):
    stamp = T + timedelta(minutes=minute)
    series.update(Bar(stamp, close, close, close, close, 1))
    at = stamp + timedelta(seconds=1)
    series.last_live_update = at
    return at


def capture(strategy, seen):
    def decide(ctx, state):
        target = strategy.decide(ctx, state)
        seen.append((ctx.completed_at, ctx.symbol, ctx.bars, target, dict(state)))
        return target

    return CompletedBarStrategy(
        strategy.name, strategy.version, strategy.lookback, decide,
        settings=strategy.identity()["settings"], initial_state=strategy.new_state(),
    )


@pytest.mark.parametrize("name, expected", [
    ("above_sma", [0, 1, 1, 0, 0, 1]),
    ("sma_crossover", [0, 1, 1, 0, 0, 1]),
    ("momentum", [0, 1, 1, 0, 0, 1]),
    ("mean_reversion", [1, 0, 0, 1, 1, 0]),
])
def test_strategy_decision_replay_matches_equity_paper_completed_bars(broker, name, expected):
    strategy = builtin_strategy(name, window=2 if name == "momentum" else 3, fast=1)
    paper_seen, simulation_seen = [], []
    series = feed()
    put(series, 0, 90)
    runner = EquityRunner(broker, RunnerConfig("AAPL"), strategy=capture(strategy, paper_seen))
    runner.start(series, at=T)
    for minute, close in enumerate([110, 112, 98, 80, 120, 99], start=1):
        at = put(series, minute, close)
        runner.step(series, quote(at), at=at)
        runner.step(series, quote(at), at=at)
    replay = CompletedBarTarget("test", capture(strategy, simulation_seen))
    data = {"test": frozen(series)}
    result = simulate(data, replay)
    overlapping = [e for e in simulation_seen if T < e[0] <= T + timedelta(minutes=6)]
    assert paper_seen == overlapping
    assert [e[3] for e in paper_seen] == expected
    settings = result.to_dict()["provenance"]["strategy"]["completed_bar_target"]
    assert settings == dict(instrument="test", quantity=1, strategy=strategy.identity())
    simulation_seen.clear()
    assert simulate(data, replay).to_dict() == result.to_dict()


def counter(ctx, state):
    state["count"] += 1
    return int(state["count"] % 2 == 1)


def test_custom_state_restores_across_broker_instances_and_does_not_repeat(broker):
    series = feed()
    strategy = CompletedBarStrategy("counter", "1", 2, counter, initial_state={"count": 0})
    original = EquityRunner(broker, RunnerConfig("AAPL"), strategy=strategy)
    original.start(series, at=T)
    at = advance(series)
    original.step(series, quote(at), at=at)
    original.stop()
    adapter = Adapter()
    with PaperBroker(adapter, broker.journal.path, account=broker.account) as reopened:
        with pytest.raises(BrokerError, match="persisted identity"):
            EquityRunner.restore(reopened, original.run_id)
        changed = CompletedBarStrategy("counter", "2", 2, counter, initial_state={"count": 0})
        with pytest.raises(BrokerError, match="persisted identity"):
            EquityRunner.restore(reopened, original.run_id, strategy=changed)
        runner = EquityRunner.restore(reopened, original.run_id, strategy=strategy)
        assert runner.status == "paused" and runner._strategy_state == {"count": 1}
        runner.resume(series, at=at)
        runner.step(series, quote(at), at=at)
        at = put(series, 2, 120)
        runner.step(series, quote(at), at=at)
        assert runner._strategy_state == {"count": 2}
        signals = [e["payload"]["target"] for e in reopened.journal.events()
                   if e["kind"] == "signal"]
        assert signals == [1, 0]
        adapter.send_order.assert_not_called()


@pytest.mark.parametrize("bad_target", [True, 1.0, 2, -1])
def test_invalid_targets_do_not_commit_state_or_send(broker, bad_target):
    def bad(ctx, state):
        state["bad"] = True
        return bad_target

    strategy = CompletedBarStrategy("bad", "1", 2, bad)
    runner = EquityRunner(broker, RunnerConfig("AAPL"), strategy=strategy)
    series = feed()
    runner.start(series, at=T)
    at = advance(series)
    runner.step(series, quote(at), at=at)
    assert runner.status == "paused" and "whole quantity" in runner.reason
    assert runner._strategy_state == {}
    assert not any(e["kind"] == "signal" for e in broker.journal.events())
    broker._adapter.send_order.assert_not_called()


def prepare_execution(broker, config):
    series = feed()
    broker._record("pnl", dict(daily="0"), T.isoformat())
    broker._record("pnl_validated", dict(request_id=None))
    broker.refresh_pnl = Mock(side_effect=lambda **kwargs: broker.snapshot())
    runner = EquityRunner(broker, config)
    runner.start(series, at=T)
    at = advance(series)
    broker._record("pnl", dict(daily="0"), at.isoformat())
    return runner, series, at


@pytest.mark.parametrize("limit, reason", [
    ({"max_spread_bps": 1}, "spread"),
    ({"max_limit_price": 100.02}, "price"),
])
def test_runner_refuses_wide_quotes_and_caps_rounded_limit(broker, limit, reason):
    config = RunnerConfig("AAPL", window=2, dry_run=False, **limit)
    runner, series, at = prepare_execution(broker, config)
    assert runner.step(series, quote(at), at=at) is None
    assert reason in runner.reason
    broker._adapter.send_order.assert_not_called()
    runner.stop()


def test_final_broker_refresh_cannot_use_an_expired_quote(broker, monkeypatch):
    config = RunnerConfig("AAPL", window=2, dry_run=False)
    runner, series, at = prepare_execution(broker, config)
    moving_clock(monkeypatch, at, at, at, at + timedelta(seconds=20))
    assert runner.step(series, quote(at)) is None
    assert "Quote became stale" in runner.reason
    broker._adapter.send_order.assert_not_called()
    runner.stop()
