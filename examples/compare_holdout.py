"""Choose a rule on synthetic training bars and evaluate it once on a fresh holdout."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pyibquant import Bar, BarDataset, BarSeries
from pyibquant.simulation import CompletedBarTarget, Feed, NextOpen, SimulationResult, simulate
from pyibquant.strategy import CompletedBarStrategy, builtin_strategy


def fixture(start: datetime, closes: list[int]) -> Feed:
    series = BarSeries("DEMO", "1min")
    series.provider = "synthetic"
    series.asset_type = "equity"
    series.currency = "USD"
    series.multiplier = 1
    series.data_type = "TRADES"
    series.adjustment = "splits_only"
    series.requested_start = start
    series.requested_end = start + timedelta(minutes=len(closes))
    series.download_complete = True
    series.warnings.append("Invented prices for the train/holdout tutorial.")
    stamps = tuple(start + timedelta(minutes=i) for i in range(len(closes)))
    for i, stamp in enumerate(stamps):
        opening = closes[max(0, i - 1)]
        close = closes[i]
        series.update(Bar(stamp, opening, max(opening, close), min(opening, close), close, 100))
    return Feed(BarDataset.from_series(series), series.requested_end, stamps)


def evaluate(feed: Feed, rule: CompletedBarStrategy) -> SimulationResult:
    return simulate(
        {"demo": feed}, CompletedBarTarget("demo", rule, quantity=2),
        initial_cash=1000, execution=NextOpen(commission=0.25, slippage_bps=5),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("charts/holdout"))
    output = parser.parse_args().output_dir
    training = fixture(
        datetime(2026, 1, 5, 14, 30, tzinfo=UTC),
        [100, 99, 102, 103, 107, 104, 103, 101, 105, 106, 109, 108],
    )
    # Lock candidates, costs and selection criterion before examining the holdout.
    candidates = [builtin_strategy("above_sma", window=3), builtin_strategy("momentum", window=3)]
    scores = []
    for rule in candidates:
        result = evaluate(training, rule)
        result.save(output / f"train-{rule.name}.json")
        scores.append(result.portfolio.equity)
        print(f"Training · {rule.name} · final equity USD {scores[-1]:.2f}")
    winner = candidates[scores.index(max(scores))]  # First candidate wins ties.
    holdout = fixture(
        datetime(2026, 1, 6, 14, 30, tzinfo=UTC),
        [100, 102, 103, 98, 95, 96, 100, 102, 97, 95, 98, 99],
    )
    result = evaluate(holdout, winner)  # Reset cash, positions, warmup and callback state.
    result.save(output / "holdout.json")
    print(f"Holdout · {winner.name} · final equity USD {result.portfolio.equity:.2f}")


if __name__ == "__main__":
    main()
