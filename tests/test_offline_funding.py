"""Versioned cash funding across the broker-free engines."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from pyibquant import Bar, BarDataset, BarSeries
from pyibquant.backtest import backtest_equity
from pyibquant.option_backtest import backtest_option
from pyibquant.simulation import Feed, NextOpen, TargetStrategy, simulate
from pyibquant.trading.funding import SettlementPolicy


def dataset(stamps, prices, *, option=False, symbol='DEMO', currency='USD'):
    interval = '5min' if isinstance(stamps[0], datetime) else '1d'
    series = BarSeries(symbol, interval)
    series.asset_type = 'option' if option else 'equity'
    series.currency = currency
    series.multiplier = 100 if option else 1
    series.instrument_id = 123 if option else None
    series.data_type = 'MIDPOINT' if option else 'TRADES'
    series.adjustment = None if option else 'splits_only'
    if option:
        series.option_metadata = dict(expiry='20300101', strike=100, right='C')
    series.requested_start, series.requested_end = stamps[0], stamps[-1] + timedelta(days=1)
    series.download_complete = True
    for stamp, price in zip(stamps, prices, strict=True):
        series.update(Bar(stamp, price, price, price, price, None if option else 20))
    series.last_update = None
    return BarDataset.from_series(series)


def at(day, minute=30, *, hour=14, year=2026, month=10):
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def option_run(stamps, prices, targets, **kwargs):
    return backtest_option(dataset(stamps, prices, option=True), targets,
                           finalized_through=stamps[-1], fill_model='next_bar_open', **kwargs)


def test_daily_equity_debits_fee_before_gross_releases_after_a_closure():
    days = [date(2026, 10, day) for day in (7, 8, 9, 12, 13)]
    result = backtest_equity(dataset(days, [100, 100, 100, 98, 98]),
                             [True, False, True, True, True], finalized_through=days[-1],
                             initial_cash=103, commission=1, funding_mode='cash')
    assert [fill.execution_date for fill in result.fills] == [days[i] for i in (1, 2, 4)]
    assert [fill.cash_after for fill in result.fills] == [2, 101, 2]
    assert [(p.cash, p.available_cash) for p in result.equity_curve] == [
        (103, 103), (2, 2), (101, 1), (101, 1), (2, 2),
    ]
    assert result.rejections[0].execution_date == days[3]
    assert result.rejections[0].reason == 'insufficient_cash'
    assert result.metrics()['final_equity'] == 100
    assert result.metrics()['commissions'] == 3
    doc = result.to_dict()
    assert doc['execution']['funding_mode'] == 'cash'
    assert doc['execution']['settlement_constraints'] is True
    assert doc['execution']['settlement_policy'] == SettlementPolicy().to_dict()
    assert doc['equity_curve'][2]['available_cash'] == 1


def test_option_same_day_rebuy_rejected_but_zero_available_allows_sale():
    stamps = [at(9, minute) for minute in (25, 30, 35, 40)] + [at(13)]
    targets = [True, False, True, True, False]
    result = option_run(stamps, [1, 1, 1.05, 1, 1], targets, initial_cash=101,
                        commission_per_contract=1, funding_mode='cash')
    assert [fill.execution_time for fill in result.fills] == [stamps[i] for i in (1, 2, 4)]
    assert [fill.cash_after for fill in result.fills] == [0, 104, 3]
    sold = result.equity_curve[2]
    assert (sold.cash, sold.available_cash, sold.equity) == (104, 0, 104)
    assert result.rejections[0].execution_time == stamps[3]
    assert result.metrics()['final_available_cash'] == 3
    assert result.metrics()['final_equity'] == 103
    assert result.metrics()['commissions'] == 3
    now = option_run(stamps, [1, 1, 1.05, 1, 1], targets, initial_cash=101,
                     commission_per_contract=1)
    assert now.fills[-1].execution_time == stamps[3]
    assert not now.rejections


def test_sale_fee_can_use_receivable_but_cannot_make_total_cash_negative():
    stamps = [at(9, minute) for minute in (25, 30, 35)]
    result = option_run(stamps, [1, 1, 0.01], [True, False, False],
                        initial_cash=102, commission_per_contract=2, funding_mode='cash')
    assert [fill.side for fill in result.fills] == ['buy']
    assert result.rejections[0].side == 'sell'
    assert result.metrics()['final_cash'] == result.metrics()['final_available_cash'] == 0


def test_intraday_trade_day_is_new_york_even_after_utc_midnight():
    stamps = [at(13, 45, hour=23), at(13, 50, hour=23), at(14, 0, hour=0), at(14)]
    result = option_run(stamps, [1, 1, 1.02, 1], [True, False, True, False],
                        initial_cash=101, commission_per_contract=1, funding_mode='cash')
    assert [f.execution_time for f in result.fills] == stamps[1:]
    assert result.metrics()['final_available_cash'] == 0


def test_mixed_feed_settlement_dates_share_available_cash_and_preserve_order():
    times = [at(9, minute) for minute in (25, 30, 35, 40)] + [at(13), at(14)]
    equity = dataset(times, [100, 100, 100, 98, 98, 98], symbol='STOCK')
    option = dataset(times, [2, 2, 2, 1.97, 1.97, 1.97], option=True)
    policy = replace(SettlementPolicy(), version='mixed-test', equity_days=2)
    observed = []

    class Strategy:
        def on_bar(self, context):
            cash = context.portfolio
            observed.append((context.timestamp, cash.cash, cash.available_cash))
            index = len(context.data['opt'].bars)
            if index in (1, 2):
                for key in ('stock', 'opt'):
                    context.submit(key, 'buy' if index == 1 else 'sell', 1)
            if index == 3:
                context.submit('stock', 'buy', 1)
            if index == 4:
                context.submit('opt', 'buy', 1)
                context.submit('stock', 'buy', 1)
            if index == 5:
                context.submit('stock', 'buy', 1)

    feeds = {key: Feed(data, times[-1] + timedelta(minutes=5))
             for key, data in [('stock', equity), ('opt', option)]}
    result = simulate(feeds, Strategy(), initial_cash=304, execution=NextOpen(commission=1),
                      funding_mode='cash', settlement_policy=policy)
    assert [f.cash_after for f in result.fills] == [203, 2, 101, 300, 102, 3]
    assert [(o.instrument, o.status) for o in result.orders[4:]] == [
        ('stock', 'rejected'), ('opt', 'filled'), ('stock', 'rejected'), ('stock', 'filled'),
    ]
    assert (times[3], 300, 0) in observed
    assert result.portfolio.available_cash == result.metrics()['final_available_cash'] == 3
    assert result.portfolio.equity == 298
    assert result.metrics()['commissions'] == 6
    document = result.to_dict()
    assert document['provenance']['settlement_policy'] == policy.to_dict()
    assert document['provenance']['funding_mode'] == 'cash'
    assert document['portfolio']['available_cash'] == 3


def run_engine(engine, stamps, **kwargs):
    data = dataset(stamps, [100] * len(stamps), option=engine == 'option')
    if engine == 'equity':
        return backtest_equity(data, [True, False, True], finalized_through=stamps[-1], **kwargs)
    if engine == 'option':
        return backtest_option(data, [True, False, True], finalized_through=stamps[-1],
                               fill_model='next_bar_open', **kwargs)
    return simulate({'s': Feed(data, stamps[-1])}, TargetStrategy('s', lambda _: 1), **kwargs)


@pytest.mark.parametrize('engine', ['equity', 'option', 'simulate'])
def test_default_compatibility_and_explicit_historical_policy(engine):
    first = at(8, year=2020) if engine == 'option' else date(2020, 10, 8)
    step = timedelta(minutes=10) if engine == 'option' else timedelta(days=1)
    stamps = [first + i * step for i in range(3)]
    default = run_engine(engine, stamps)
    immediate = run_engine(engine, stamps, funding_mode='immediate')
    document = default.to_dict()
    assert document == immediate.to_dict()
    for row in document['equity_curve']:
        assert '_available_cash' not in row
        assert ('available_cash' in row) == (engine == 'simulate')
    assert default.metrics()['final_available_cash'] == default.metrics()['final_cash']
    with pytest.raises(ValueError, match='Input date outside settlement calendar'):
        run_engine(engine, stamps, funding_mode='cash')
    policy = SettlementPolicy(version='historical-test', start=date(2020, 10, 1),
                              end=date(2020, 10, 31), holidays=())
    cash = run_engine(engine, stamps, funding_mode='cash', settlement_policy=policy)
    for row in cash.to_dict()['equity_curve']:
        assert 'available_cash' in row and '_available_cash' not in row
    settings = cash.to_dict()['provenance' if engine == 'simulate' else 'execution']
    assert settings['settlement_policy'] == policy.to_dict()


@pytest.mark.parametrize('engine', ['equity', 'option', 'simulate'])
@pytest.mark.parametrize('mode', ['margin', 'unknown'])
def test_funding_mode_validation(engine, mode):
    first = at(8) if engine == 'option' else date(2026, 10, 8)
    stamps = [first + i * timedelta(days=1) for i in range(3)]
    with pytest.raises(ValueError, match='funding_mode'):
        run_engine(engine, stamps, funding_mode=mode)
    with pytest.raises(ValueError, match='requires funding_mode=cash'):
        run_engine(engine, stamps, settlement_policy=SettlementPolicy())
    with pytest.raises(ValueError, match='must be a SettlementPolicy'):
        run_engine(engine, stamps, funding_mode='cash', settlement_policy={})


@pytest.mark.parametrize('engine', ['equity', 'option', 'simulate'])
def test_prevalidates_settlement_of_latest_open(engine):
    first = at(29, month=12, year=2027) if engine == 'option' else date(2027, 12, 29)
    stamps = [first + i * timedelta(days=1) for i in range(3)]
    with pytest.raises(ValueError, match='Settlement date outside calendar'):
        run_engine(engine, stamps, funding_mode='cash')


def test_latest_possible_sale_checked_before_simulator_callback():
    stamps = [at(29, month=12, year=2027), at(30, month=12, year=2027)]

    class NoCallback:
        def on_bar(self, _context):
            pytest.fail('Settlement calendar should be validated before strategy callbacks')

    feed = Feed(dataset(stamps, [1, 1], option=True), stamps[-1] + timedelta(minutes=5))
    with pytest.raises(ValueError, match='Settlement date outside calendar'):
        simulate({'opt': feed}, NoCallback(), funding_mode='cash')


def test_daily_equity_cash_mode_requires_usd_but_immediate_keeps_dataset_currency():
    stamps = [date(2026, 10, day) for day in (7, 8, 9)]
    source = dataset(stamps, [100, 100, 100], currency='CAD')
    assert backtest_equity(source, [True, False, False],
                          finalized_through=stamps[-1]).currency == 'CAD'
    with pytest.raises(ValueError, match='requires USD'):
        backtest_equity(source, [True, False, False], finalized_through=stamps[-1],
                         funding_mode='cash')


def test_daily_simulator_releases_at_eligible_open_using_original_bar_dates():
    dates = [date(2026, 10, day) for day in (7, 8, 9, 12, 13)]
    feed = Feed(dataset(dates, [100, 100, 100, 98, 98]), dates[-1])
    strategy = TargetStrategy('s', lambda c: [1, 0, 1, 1, 1][len(c.data['s'].bars) - 1])
    result = simulate({'s': feed}, strategy, funding_mode='cash', initial_cash=101,
                      execution=NextOpen(commission=1))
    assert [fill.timestamp.date() for fill in result.fills] == [dates[i] for i in (1, 2, 4)]
    assert [point.available_cash for point in result.equity_curve if point.phase == 'open'] == [
        101, 0, 0, 0, 0,
    ]
    assert result.metrics()['final_equity'] == 98
