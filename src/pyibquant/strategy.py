"""Completed-bar target decisions shared by research simulation and equity paper runs."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import isfinite
from statistics import fmean
from typing import Any

from .bars import Bar
from .research import above_sma


def _json_object(value: dict[str, Any]) -> str:
    def validate(item: Any) -> None:
        if item is None or type(item) in (bool, int, str):
            return
        if type(item) is float and isfinite(item):
            return
        if type(item) is list:
            for child in item:
                validate(child)
            return
        if type(item) is dict and all(type(key) is str for key in item):
            for child in item.values():
                validate(child)
            return
        raise ValueError("Strategy settings and state must contain finite JSON values")

    if type(value) is not dict:
        raise ValueError("Strategy settings and state must be JSON objects")
    try:
        validate(value)
        return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))
    except RecursionError as exc:
        raise ValueError("Strategy settings and state cannot contain cycles") from exc


@dataclass(frozen=True)
class TargetContext:
    """Only the trailing completed bars for one symbol are visible to the strategy."""

    symbol: str
    completed_at: datetime
    bars: tuple[Bar, ...]
    max_quantity: int
    settings: dict[str, Any]


TargetCallback = Callable[[TargetContext, dict[str, Any]], int]


@dataclass(frozen=True, init=False)
class CompletedBarStrategy:
    """Versioned callback definition with a bounded history and JSON state.

    Return a whole target from zero through context.max_quantity. Mutate only the
    supplied state object for persistent memory. Bump version when behavior changes.
    """

    name: str
    version: str
    lookback: int
    decide: TargetCallback
    _settings: str
    _initial_state: str

    def __init__(
        self,
        name: str,
        version: str,
        lookback: int,
        decide: TargetCallback,
        *,
        settings: dict[str, Any] | None = None,
        initial_state: dict[str, Any] | None = None,
    ) -> None:
        if any(not isinstance(s, str) or not s.strip() for s in (name, version)):
            raise ValueError("Strategy name and version must be nonempty strings")
        if type(lookback) is not int or lookback < 1 or not callable(decide):
            raise ValueError("Strategy requires a positive whole lookback and a callback")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "version", version)
        object.__setattr__(self, "lookback", lookback)
        object.__setattr__(self, "decide", decide)
        object.__setattr__(self, "_settings", _json_object({} if settings is None else settings))
        object.__setattr__(
            self, "_initial_state", _json_object({} if initial_state is None else initial_state)
        )

    def identity(self) -> dict[str, Any]:
        return dict(name=self.name, version=self.version, lookback=self.lookback,
                    settings=json.loads(self._settings), initial_state=self.new_state())

    def matches_identity(self, identity: dict[str, Any]) -> bool:
        """Compare persisted JSON without coalescing numeric and boolean types."""
        return _json_object(identity) == _json_object(self.identity())

    def new_state(self) -> dict[str, Any]:
        return json.loads(self._initial_state)

    def decide_target(
        self, symbol: str, completed_at: datetime, bars: tuple[Bar, ...],
        max_quantity: int, state: dict[str, Any], *, interval: timedelta | None = None,
    ) -> tuple[int, dict[str, Any]] | None:
        """Return a validated decision and state, or None during warmup/after a gap."""
        trailing = bars[-self.lookback:]
        if len(trailing) < self.lookback:
            return None
        if interval is not None:
            for left, right in zip(trailing, trailing[1:]):
                before, after = left.timestamp, right.timestamp
                if (not isinstance(before, datetime) or not isinstance(after, datetime)
                    or after - before != interval):
                    return None
        context = TargetContext(symbol, completed_at, trailing, max_quantity,
                                json.loads(self._settings))
        candidate = self.copy_state(state)
        target = self.decide(context, candidate)
        if type(target) is not int or not 0 <= target <= max_quantity:
            raise ValueError(f"Strategy target must be a whole quantity in [0, {max_quantity}]")
        return target, self.copy_state(candidate)

    @staticmethod
    def copy_state(state: dict[str, Any]) -> dict[str, Any]:
        return json.loads(_json_object(state))


def _above(context: TargetContext, state: dict[str, Any]) -> int:
    return context.max_quantity if above_sma(
        (bar.close for bar in context.bars), context.settings["window"],
    )[-1] else 0


def _crossover(context: TargetContext, state: dict[str, Any]) -> int:
    closes = [bar.close for bar in context.bars]
    return context.max_quantity if fmean(closes[-context.settings["fast"]:]) > fmean(closes) else 0


def _momentum(context: TargetContext, state: dict[str, Any]) -> int:
    first, last = context.bars[0].close, context.bars[-1].close
    return context.max_quantity if first > 0 and last > first else 0


def _mean_reversion(context: TargetContext, state: dict[str, Any]) -> int:
    close = context.bars[-1].close
    mean = fmean(bar.close for bar in context.bars)
    threshold = context.settings["entry_fraction"]
    holding = state.get("holding", False)
    holding = close < mean if holding else close < mean * (1 - threshold)
    state["holding"] = holding
    return context.max_quantity if holding else 0


def builtin_strategy(
    name: str, *, window: int = 20, fast: int = 10, entry_fraction: float = 0.01,
) -> CompletedBarStrategy:
    """Construct a registered strategy without importing user code from a profile."""
    if type(window) is not int or window < 1:
        raise ValueError("window must be a positive whole number")
    if name == "above_sma":
        return CompletedBarStrategy(name, "1", window, _above, settings={"window": window})
    if name == "sma_crossover":
        if type(fast) is not int or not 0 < fast < window:
            raise ValueError("fast must be a positive whole number below window")
        return CompletedBarStrategy(name, "1", window, _crossover,
                                    settings={"fast": fast, "window": window})
    if name == "momentum":
        return CompletedBarStrategy(name, "1", window + 1, _momentum, settings={"window": window})
    if name == "mean_reversion":
        if type(entry_fraction) not in (int, float) or not 0 < entry_fraction < 1:
            raise ValueError("entry_fraction must be between zero and one")
        return CompletedBarStrategy(name, "1", window, _mean_reversion,
                                    settings={"window": window, "entry_fraction": entry_fraction})
    raise ValueError(f"Unknown built-in strategy: {name}")
