"""Journal-scoped paper account order controls and aggregate budgets."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from .ledger import contract_multiplier

_NY = ZoneInfo("America/New_York")
RISK_EVENTS = frozenset({"intent", "account_limits", "account_order_stop", "account_order_rearm"})


@dataclass(frozen=True)
class AccountLimits:
    """Optional daily intent limits across all runs and clients sharing the account journal."""

    max_daily_orders: int | None = None
    max_daily_notional: float | None = None

    def __post_init__(self) -> None:
        from ..broker import money

        if self.max_daily_orders is not None and (
            type(self.max_daily_orders) is not int or self.max_daily_orders < 1
        ):
            raise ValueError("max_daily_orders must be a positive whole number")
        if self.max_daily_notional is not None and (
            type(self.max_daily_notional) not in (int, float)
            or (money(self.max_daily_notional) or 0) <= 0
        ):
            raise ValueError("max_daily_notional must be a positive finite number")


def account_risk(
    events: Sequence[Mapping[str, Any]], *, at: datetime | None = None,
) -> dict[str, Any]:
    from ..broker import money

    at = at or datetime.now(UTC)
    day = at.astimezone(_NY).date()
    limits = AccountLimits()
    stop = None
    orders = 0
    gross = Decimal(0)
    known = True
    for event in events:
        kind, payload = event["kind"], event["payload"]
        if kind == "account_limits":
            limits = AccountLimits(**payload)
        elif kind == "account_order_stop":
            stop = dict(reason=payload["reason"], since=event["received_at"])
        elif kind == "account_order_rearm":
            stop = None
        elif kind == "intent":
            received = datetime.fromisoformat(event["received_at"])
            if received.astimezone(_NY).date() != day:
                continue
            orders += 1
            price, qty = money(payload.get("limit_price")), money(payload.get("quantity"))
            multiplier = contract_multiplier(payload)
            if price is None or price <= 0 or qty is None or qty <= 0 or multiplier is None:
                known = False
            else:
                gross += price * qty * multiplier
    return dict(
        day=day.isoformat(), limits=asdict(limits), stop=stop, orders=orders,
        gross_notional=str(gross) if known else None,
    )


def order_risk_reason(
    risk: Mapping[str, Any], *, notional: Decimal | None = None, submitting: bool = False,
) -> str | None:
    if risk["stop"] is not None:
        return f'Account order stop is latched: {risk["stop"]["reason"]}'
    limits = AccountLimits(**risk["limits"])
    if limits.max_daily_orders is not None and risk["orders"] >= limits.max_daily_orders:
        return "Account daily order limit reached"
    if limits.max_daily_notional is not None:
        used = risk["gross_notional"]
        cap = Decimal(str(limits.max_daily_notional))
        if used is None or (submitting and notional is None):
            return "Account daily notional limit requires known limit-order notionals"
        if Decimal(used) >= cap or (
            submitting and notional is not None and Decimal(used) + notional > cap
        ):
            return "Account daily gross order notional limit reached"
    return None
