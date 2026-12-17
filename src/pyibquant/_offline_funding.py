"""Cash accounting shared by the offline execution engines."""

from __future__ import annotations

from datetime import date, datetime
from math import isfinite
from typing import Any, Literal

from .trading.funding import NY, SettlementPolicy

FundingMode = Literal['immediate', 'cash']
Product = Literal['STK', 'OPT']


def _day(stamp: date) -> date:
    return stamp.astimezone(NY).date() if isinstance(stamp, datetime) else stamp


def _finite(value: float) -> float:
    if not isfinite(value):
        raise ValueError('Funding calculation overflowed; inspect prices, sizing and costs')
    return value


def funding_settings(mode: FundingMode, policy: SettlementPolicy | None) -> dict[str, Any]:
    return dict(funding_mode=mode, settlement_policy=policy.to_dict() if policy else None)


def format_backtest_curve(result: dict[str, Any]) -> None:
    """Keep fixed-size curve rows compatible with the original immediate-mode format."""
    mode = result.pop('funding_mode')
    result.pop('settlement_policy')  # Both settings are recorded under execution.
    for row in result['equity_curve']:
        available = row.pop('_available_cash')
        if mode == 'cash':
            row['available_cash'] = row['cash'] if available is None else available


class Funding:
    """Total cash includes receivables. Only settled funds can finance new purchases."""

    def __init__(self, initial_cash: float, mode: FundingMode,
                 policy: SettlementPolicy | None) -> None:
        if mode not in ('immediate', 'cash'):
            raise ValueError('funding_mode must be immediate or cash')
        if policy is not None and not isinstance(policy, SettlementPolicy):
            raise ValueError('settlement_policy must be a SettlementPolicy')
        if mode == 'immediate' and policy is not None:
            raise ValueError('settlement_policy requires funding_mode=cash')
        self.policy = None
        if mode == 'cash':
            self.policy = (SettlementPolicy.from_dict(policy.to_dict()) if policy is not None
                           else SettlementPolicy())
        self._settled_balance = initial_cash
        self._receivables: dict[date, float] = {}
        self._day: date | None = None

    @property
    def cash(self) -> float:
        if not self._receivables:
            return self._settled_balance
        return _finite(self._settled_balance + sum(self._receivables.values()))

    @property
    def available_cash(self) -> float:
        return max(0.0, self._settled_balance)

    def _settlement_date(self, day: date, asset_type: Product) -> date:
        assert self.policy is not None
        try:
            # check_calendar validates the feed currency before any fills.
            return self.policy.settlement_date(day, asset_type, 'USD')
        except OverflowError as exc:
            raise ValueError('Settlement date outside calendar coverage') from exc

    def check_calendar(
        self, first_open: date, last_open: date, *, currency: str | None, asset_type: Product,
        last_event: date | None = None,
    ) -> None:
        if self.policy is None:
            return
        if currency != 'USD':
            raise ValueError('Cash funding requires USD equities or options')
        start = _day(first_open)
        end = _day(last_event if last_event is not None else last_open)
        if not self.policy.start <= start <= end <= self.policy.end:
            raise ValueError('Input date outside settlement calendar coverage')
        self._settlement_date(_day(last_open), asset_type)

    def advance(self, stamp: date) -> None:
        if self.policy is None:
            return
        day = _day(stamp)
        if day != self._day:
            self._settled_balance = _finite(self._settled_balance + sum(
                self._receivables.pop(due) for due in tuple(self._receivables) if due <= day
            ))
            self._day = day

    def fill(self, side: Literal['buy', 'sell'], notional: float, fee: float,
             *, asset_type: Product) -> bool:
        if self.policy is not None and side == 'sell':
            assert self._day is not None
            due = self._settlement_date(self._day, asset_type)
            # A sale fee can reduce the settled balance below zero against a receivable.
            settled = _finite(self._settled_balance - fee)
            receivables = self._receivables | {
                due: _finite(self._receivables.get(due, 0) + notional)
            }
            if _finite(settled + sum(receivables.values())) < 0:
                return False
            self._receivables = receivables
        else:
            settled = _finite(
                self._settled_balance + (notional if side == 'sell' else -notional) - fee
            )
            if settled < 0:
                return False
        self._settled_balance = settled
        return True
