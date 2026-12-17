"""Hand-calculated scheduled portfolios on synthetic daily inputs."""

import json
from datetime import date, datetime
from statistics import stdev

import pytest

from pyibquant import Bar, BarDataset, BarSeries
from pyibquant.portfolio import simulate_portfolio
from pyibquant.simulation import Feed, NextOpen

DAYS = tuple(date(2026, 1, day) for day in (8, 9, 12, 13))


def feed(symbol, prices=(10, 10, 10, 10), days=DAYS, **metadata):
    series = BarSeries(symbol, "1d")
    series.provider = "synthetic"
    series.currency = "USD"
    series.asset_type = "equity"
    series.adjustment = "splits_only"
    series.multiplier = 1
    series.data_type = "TRADES"
    series.download_complete = True
    series.requested_start = DAYS[0]
    series.requested_end = date(2026, 1, 14)
    for key, value in metadata.items():
        setattr(series, key, value)
    for day, price in zip(days, prices, strict=True):
        opening, close = price if isinstance(price, tuple) else (price, price)
        series.update(Bar(day, opening, max(opening, close), min(opening, close), close, 100))
    return Feed(BarDataset.from_series(series), DAYS[-1])


def test_sizing_next_open_costs_turnover_and_relative_risk():
    feeds = {"Z": feed("Z", (10, (11, 12), 13, 13)), "A": feed("A", (20, 20, (19, 21), 22))}
    schedule = {DAYS[0]: {"Z": .55}, DAYS[1]: {"A": .8}}
    options = dict(initial_cash=100, execution=NextOpen(commission=1),
                   benchmark=feed("B", (100, 110, 99, 99)))
    result = simulate_portfolio(feeds, schedule, **options)
    assert result.to_dict() == simulate_portfolio(
        dict(reversed(feeds.items())), dict(reversed(schedule.items())), **options).to_dict()
    assert [(f.timestamp.date(), f.instrument, f.side, f.quantity, f.price, f.cash_after)
            for f in result.simulation.fills] == [
        (DAYS[1], "Z", "buy", 5, 11, 44),
        (DAYS[2], "Z", "sell", 5, 13, 108),
        (DAYS[2], "A", "buy", 4, 19, 31),
    ]
    assert result.turnover == pytest.approx(.55 + (65 + 76) / 104)
    assert result.returns == pytest.approx((.04, 115 / 104 - 1, 119 / 115 - 1))
    assert result.benchmark_returns == pytest.approx((.1, -.1, 0))
    active = (-.06, 115 / 104 - .9, 119 / 115 - 1)
    assert result.active_returns == pytest.approx(active)
    metrics = result.metrics()
    assert metrics["tracking_error"] == pytest.approx(stdev(active))
    assert metrics["excess_return"] == pytest.approx(.20)
    assert metrics["final_equity"] == 119
    assert metrics["commissions"] == 3
    document = json.loads(json.dumps(result.to_dict(), allow_nan=False))
    settings = document["simulation"]["provenance"]["strategy"]
    assert settings["benchmark"]["fingerprint"] == options["benchmark"].dataset.fingerprint()
    assert settings["schedule"][DAYS[0].isoformat()] == {"Z": .55}


@pytest.mark.parametrize("mode,held", [("cash", 0), ("immediate", 10)])
def test_rotation_respects_settlement_and_does_not_retry(mode, held):
    result = simulate_portfolio({"Z": feed("Z"), "A": feed("A")},
                                {DAYS[0]: {"Z": 1}, DAYS[1]: {"A": 1}},
                                initial_cash=100, funding_mode=mode)
    assert result.simulation.portfolio.positions["A"].quantity == held
    assert result.metrics()["rejected_orders"] == int(mode == "cash")
    assert result.metrics()["final_available_cash"] == 100 - 10 * held
    assert result.benchmark_returns is result.active_returns is None
    assert result.metrics()["tracking_error"] is None


def test_decimal_share_boundary_and_explicit_liquidation():
    result = simulate_portfolio({"A": feed("A", (1, 1, 1, 1))},
                                {DAYS[0]: {"A": .29}, DAYS[1]: {}}, initial_cash=100)
    assert [(f.side, f.quantity) for f in result.simulation.fills] == [("buy", 29), ("sell", 29)]


def test_costs_and_gaps_reject_whole_orders_in_label_order():
    result = simulate_portfolio({"Z": feed("Z"), "A": feed("A", (10, 11, 10, 10))},
                                {DAYS[0]: {"Z": .5, "A": .5}}, initial_cash=100,
                                execution=NextOpen(slippage_bps=100, commission_per_unit=.1))
    first, second = result.simulation.orders
    assert first.instrument == "A" and first.status == "filled"
    assert second.instrument == "Z" and second.reason == "insufficient_cash"
    assert result.turnover == pytest.approx(.5555)
    assert result.metrics()["final_cash"] == pytest.approx(43.95)
    assert result.metrics()["slippage_cost"] == pytest.approx(.55)


@pytest.mark.parametrize("weights", [{"A": w} for w in (-1, True, "1", float("nan"),
                                                     float("inf"), 1.1)] +
                         [{"A": .6, "B": .5}, {"unknown": 0}, None])
def test_invalid_weights(weights):
    with pytest.raises(ValueError, match="Weights"):
        simulate_portfolio({"A": feed("A"), "B": feed("B")}, {DAYS[0]: weights})


@pytest.mark.parametrize("day", [DAYS[-1], date(2026, 1, 10), datetime(2026, 1, 8), "2026-01-08"])
def test_invalid_dates(day):
    with pytest.raises(ValueError, match="decision date"):
        simulate_portfolio({"A": feed("A")}, {day: {}})


def test_feed_labels_require_a_mapping():
    with pytest.raises(ValueError, match="mapping"):
        simulate_portfolio(["A"], {DAYS[0]: {"A": 1}})


def test_calendar_alignment_and_short_sample():
    short = feed("B", (10, 11), DAYS[:2])
    schedule = {DAYS[0]: {}}
    with pytest.raises(ValueError, match="synchronized"):
        simulate_portfolio({"A": feed("A"), "B": short}, schedule)
    with pytest.raises(ValueError, match="synchronized"):
        simulate_portfolio({"A": feed("A")}, schedule, benchmark=short)
    with pytest.raises(ValueError, match="Calendar mismatch"):
        simulate_portfolio({"B": Feed(short.dataset, DAYS[-1], DAYS)}, schedule)
    result = simulate_portfolio({"B": short}, schedule, benchmark=short)
    assert result.metrics()["tracking_error"] is result.metrics()["volatility"] is None
    assert result.turnover == 0


@pytest.mark.parametrize("metadata", [dict(currency="EUR"), dict(asset_type="option"),
                                      dict(download_complete=False), dict(regular_hours=False)])
def test_invalid_feed_or_benchmark(metadata):
    bad = feed("bad", **metadata)
    with pytest.raises(ValueError):
        simulate_portfolio({"A": bad}, {DAYS[0]: {}})
    with pytest.raises(ValueError):
        simulate_portfolio({"A": feed("A")}, {DAYS[0]: {}}, benchmark=bad)
