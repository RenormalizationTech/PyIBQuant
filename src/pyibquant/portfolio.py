"""Scheduled whole-share rebalancing on synchronized daily equity feeds."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from itertools import pairwise
from math import fsum, isfinite
from statistics import stdev
from typing import Any

from ._offline_funding import FundingMode
from .simulation import Context, Feed, NextOpen, SimulationResult, _validate, simulate
from .trading.funding import SettlementPolicy

Schedule = Mapping[date, Mapping[str, float]]


def _returns(values: tuple[float, ...]) -> tuple[float, ...]:
    if any(value <= 0 for value in values[:-1]):
        raise ValueError("Cannot compute returns from zero equity")
    result = tuple(end / start - 1 for start, end in pairwise(values))
    if not all(map(isfinite, result)):
        raise ValueError("Return overflow")
    return result


@dataclass(frozen=True)
class PortfolioResult:
    simulation: SimulationResult
    dates: tuple[date, ...]
    turnover: float
    returns: tuple[float, ...]
    benchmark_returns: tuple[float, ...] | None
    active_returns: tuple[float, ...] | None
    benchmark_total_return: float | None

    def metrics(self) -> dict[str, float | int | None]:
        """Risk measures use sample standard deviations per observed close interval."""
        metrics = self.simulation.metrics()
        active = self.active_returns
        relative = (metrics["total_return"] - self.benchmark_total_return
                    if self.benchmark_total_return is not None else None)
        return dict(**metrics, turnover=self.turnover,
                    volatility=stdev(self.returns) if len(self.returns) >= 2 else None,
                    benchmark_total_return=self.benchmark_total_return,
                    excess_return=relative,
                    tracking_error=stdev(active) if active and len(active) >= 2 else None)

    def to_dict(self) -> dict[str, Any]:
        return dict(schema_version=1, simulation=self.simulation.to_dict(), metrics=self.metrics(),
                    dates=[day.isoformat() for day in self.dates], returns=list(self.returns),
                    benchmark_returns=(list(self.benchmark_returns)
                                       if self.benchmark_returns is not None else None),
                    active_returns=(list(self.active_returns)
                                    if self.active_returns is not None else None))


class _Rebalance:
    def __init__(self, schedule: Schedule) -> None:
        self.schedule = schedule

    def on_bar(self, context: Context) -> None:
        # The simulator timestamps daily closes at the following synthetic midnight.
        day = context.data[context.updated[0]].bars[-1].timestamp
        if day not in self.schedule:
            return
        weights = self.schedule[day]
        equity = Fraction(str(context.portfolio.equity))
        buys = []
        for key in sorted(context.instruments):
            price = context.data[key].bars[-1].close
            # Floor the decimal inputs exactly, even at boundaries such as 100 * 0.29.
            target = equity * Fraction(str(weights.get(key, 0))) // Fraction(str(price))
            delta = target - context.portfolio.positions[key].quantity
            if delta < 0:
                context.submit(key, "sell", -delta)
            elif delta > 0:
                buys.append((key, delta))
        for key, quantity in buys:
            context.submit(key, "buy", quantity)


def _schedule(
    schedule: Schedule, dates: tuple[date, ...], feeds: Mapping[str, Feed],
) -> dict[date, dict[str, float]]:
    if not isinstance(schedule, Mapping) or not schedule:
        raise ValueError("Supply a nonempty dated schedule")
    eligible = set(dates[:-1])
    result = {}
    for day, weights in schedule.items():
        if type(day) is not date or day not in eligible:
            raise ValueError("Each decision date requires a supplied close and a later open")
        if not isinstance(weights, Mapping) or weights.keys() - feeds.keys():
            raise ValueError("Weights must map known feed labels to numbers")
        if any(type(w) not in (int, float) or not 0 <= w <= 1 for w in weights.values()):
            raise ValueError("Weights must be finite numbers between zero and one")
        if sum(Fraction(str(w)) for w in weights.values()) > 1:
            raise ValueError("Weights must sum to at most one")
        result[day] = dict(sorted(weights.items()))
    return dict(sorted(result.items()))


def simulate_portfolio(
    feeds: Mapping[str, Feed], schedule: Schedule, *, benchmark: Feed | None = None,
    initial_cash: float = 10000, execution: NextOpen | None = None,
    funding_mode: FundingMode = "immediate", settlement_policy: SettlementPolicy | None = None,
) -> PortfolioResult:
    """Size at scheduled closes, then sell before buying at the next supplied open.

    Omitted labels target zero. Each side uses ascending label order. Opening gaps and
    costs can cause full order rejection. Only a later scheduled close can retry.
    All feeds must have identical dates. Supply expected_starts to detect shared gaps.
    Returns correspond to dates[1:]. Turnover sums absolute filled notionals divided
    by the preceding close's equity, counting both sides. Benchmark returns use closes.
    """
    if not isinstance(feeds, Mapping) or not feeds:
        raise ValueError("Supply a nonempty mapping of feeds")
    if any(not isinstance(key, str) or not key.strip() for key in feeds):
        raise ValueError("Supply nonempty named feeds")
    if execution is not None and type(execution) is not NextOpen:
        raise ValueError("Scheduled rebalancing requires NextOpen execution")
    feeds = dict(sorted(feeds.items()))
    dates: tuple[date, ...] = ()
    zones = set()
    inputs = list(feeds.items())
    if benchmark is not None:
        inputs.append(("benchmark", benchmark))
    for key, feed in inputs:
        if not isinstance(feed, Feed):
            raise ValueError(f"{key}: expected a Feed")
        meta = feed.dataset.metadata()
        if (meta.get("asset_type") != "equity" or meta.get("interval") != "1d"
                or meta.get("regular_hours") is not True or meta.get("currency") != "USD"):
            raise ValueError(f"{key}: require daily regular-hours USD equities")
        zones.add(meta.get("session_timezone"))
        stamps = tuple(bar.timestamp for bar in feed.dataset.snapshot())
        if len(stamps) < 2 or (dates and stamps != dates) or len(zones) > 1:
            raise ValueError(f"{key}: require synchronized dates and matching sessions")
        dates = stamps
    targets = _schedule(schedule, dates, feeds)
    settings: dict[str, Any] = dict(
        name="scheduled_target_weights", sizing="floor_close_equity_weight_over_close_price",
        priority="sells_then_buys_sorted_by_label", missing_bars="require_identical_dates",
        schedule={day.isoformat(): weights for day, weights in targets.items()},
    )
    benchmark_returns = benchmark_total = None
    if benchmark is not None:
        _validate("benchmark", benchmark)
        closes = tuple(bar.close for bar in benchmark.dataset.snapshot())
        benchmark_returns = _returns(closes)
        benchmark_total = _returns((closes[0], closes[-1]))[0]
        settings["benchmark"] = dict(fingerprint=benchmark.dataset.fingerprint(),
                                     metadata=benchmark.dataset.metadata(),
                                     finalized_through=benchmark.finalized_through,
                                     expected_starts=benchmark.expected_starts)
    simulation = simulate(feeds, _Rebalance(targets), initial_cash=initial_cash,
                          execution=execution, strategy_settings=settings,
                          funding_mode=funding_mode, settlement_policy=settlement_policy)
    equity = tuple(point.equity for point in simulation.equity_curve if point.phase == "close")
    returns = _returns(equity)
    previous = dict(zip(dates[1:], equity[:-1], strict=True))
    turnover = fsum(fill.quantity * fill.price / previous[fill.timestamp.date()]
                    for fill in simulation.fills)
    active = None
    if benchmark_returns is not None:
        active = tuple(r - b for r, b in zip(returns, benchmark_returns, strict=True))
    return PortfolioResult(simulation, dates, turnover, returns, benchmark_returns,
                           active, benchmark_total)
