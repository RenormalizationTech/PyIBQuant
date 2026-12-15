"""Replay equity targets on synthetic completed bars without connecting to IBKR."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from pyibquant import (
    Bar,
    BarDataset,
    BarSeries,
    CompletedBarStrategy,
    TargetContext,
    builtin_strategy,
)
from pyibquant.simulation import CompletedBarTarget, Feed, simulate


def alternating_rises(context: TargetContext, state: dict[str, Any]) -> int:
    """Example of custom sizing and checkpointable state."""
    previous, latest = context.bars
    state["rises"] = state["rises"] + 1 if latest.close > previous.close else 0
    return min(state["rises"], context.max_quantity)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("strategy", nargs="?", default="sma_crossover",
                        choices=["sma_crossover", "momentum", "mean_reversion", "custom"])
    parser.add_argument("--quantity", type=int, default=2)
    args = parser.parse_args()
    strategy = (
        CompletedBarStrategy("alternating_rises", "1", 2, alternating_rises,
                             initial_state={"rises": 0})
        if args.strategy == "custom" else builtin_strategy(args.strategy, window=4, fast=2)
    )
    first = datetime(2026, 10, 19, 14, tzinfo=UTC)
    series = BarSeries("DEMO", "1min")
    series.asset_type, series.currency, series.multiplier = "equity", "USD", 1
    series.data_type, series.adjustment = "TRADES", "splits_only"
    closes = [100, 98, 96, 100, 105, 108, 103, 96, 98, 105, 100]
    for minute, close in enumerate(closes):
        at = first + timedelta(minutes=minute)
        series.update(Bar(at, close, close, close, close, 100))
    final = first + timedelta(minutes=len(closes))
    series.requested_start, series.requested_end = first, final
    series.download_complete = True
    dataset = BarDataset.from_series(series)
    result = simulate(
        {"demo": Feed(dataset, final)}, CompletedBarTarget("demo", strategy, quantity=args.quantity)
    )
    print(json.dumps(result.to_dict(), indent=2, default=str))


if __name__ == "__main__":
    main()
