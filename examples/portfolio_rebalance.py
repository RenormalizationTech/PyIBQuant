"""Rebalance two synthetic equities and compare with a benchmark, entirely offline."""

from datetime import date, timedelta
from math import isclose

from pyibquant import Bar, BarDataset, BarSeries
from pyibquant.portfolio import simulate_portfolio
from pyibquant.simulation import Feed, NextOpen

DAYS = tuple(date(2026, 1, day) for day in (5, 6, 7))


def synthetic_feed(symbol: str, prices: list[tuple[int, int]]) -> Feed:
    series = BarSeries(symbol, "1d")
    series.provider = "synthetic"
    series.asset_type = "equity"
    series.currency = "USD"
    series.multiplier = 1
    series.data_type = "TRADES"
    series.adjustment = "splits_only"
    series.session_timezone = "America/New_York"
    series.requested_start = DAYS[0]
    series.requested_end = DAYS[-1] + timedelta(days=1)
    series.download_complete = True
    for day, (opening, close) in zip(DAYS, prices, strict=True):
        series.update(Bar(day, opening, max(opening, close), min(opening, close), close, 1000))
    series.last_update = None
    return Feed(BarDataset.from_series(series), finalized_through=DAYS[-1], expected_starts=DAYS)


def main() -> None:
    feeds = {
        "A": synthetic_feed("AAA", [(100, 100), (100, 110), (110, 110)]),
        "B": synthetic_feed("BBB", [(50, 50), (50, 50), (50, 52)]),
    }
    schedule = {DAYS[0]: {"A": 0.50, "B": 0.25}, DAYS[1]: {"B": 0.75}}
    benchmark = synthetic_feed("INDEX", [(100, 100), (100, 101), (101, 102)])
    costs = NextOpen(commission=1)
    result = simulate_portfolio(feeds, schedule, initial_cash=1000, execution=costs,
                                benchmark=benchmark)
    # Buy five of each, then sell all five A and buy ten more B.
    portfolio = result.simulation.portfolio
    assert {k: p.quantity for k, p in portfolio.positions.items()} == {"A": 0, "B": 15}
    assert portfolio.cash == 296 and portfolio.equity == 1076
    assert isclose(result.turnover, 750 / 1000 + 1050 / 1048)
    metrics = result.metrics()
    assert metrics["commissions"] == 4
    assert isclose(metrics["excess_return"], 0.056)
    for key in ("final_cash", "final_equity", "commissions", "turnover", "total_return",
                "benchmark_total_return", "excess_return", "tracking_error"):
        print(f"{key} = {metrics[key]:.6f}")

    # Under T+1, yesterday's holdings can be sold but the proceeds are still pending.
    cash = simulate_portfolio(feeds, schedule, initial_cash=1000, execution=costs,
                              benchmark=benchmark, funding_mode="cash")
    assert cash.simulation.orders[-1].reason == "insufficient_cash"
    assert cash.simulation.portfolio.available_cash == 247
    assert cash.simulation.portfolio.equity == 1057
    print("Cash mode kept 5 B shares and $247 available. Final equity = $1,057.")


if __name__ == "__main__":
    main()
