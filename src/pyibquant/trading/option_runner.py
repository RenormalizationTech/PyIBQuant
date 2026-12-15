"""Selected long-option automation from completed underlying bars.

Shares lifecycle, risk, ownership and checkpoints with EquityRunner. Contract
selection is explicit; no rolling, expiry-day execution or multi-leg lifecycle.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import ROUND_DOWN, ROUND_UP, Decimal, InvalidOperation
from typing import Any

from ..bars import BarSeries
from ..broker import BrokerError, OrderCheck, PaperBroker, money
from ..quotes import Option, Quote
from ..strategy import CompletedBarStrategy
from .funding import NY
from .option_order import round_limit, tick_at
from .runner import EquityRunner, RunnerConfig

ENTRY_SIGNALS = ("above_sma", "below_sma", "breakout_up", "breakout_down",
                 "rebound_low", "reversal_high")


@dataclass(frozen=True)
class PremiumLimits:
    """Absolute per-unit USD bid exit levels and rounded buy limit ceiling."""

    exit_below: Decimal | None = None
    exit_above: Decimal | None = None
    max_entry: Decimal | None = None

    def __post_init__(self) -> None:
        for level in (self.exit_below, self.exit_above, self.max_entry):
            if level is not None and (
                not isinstance(level, Decimal) or money(level) is None or level <= 0
            ):
                raise ValueError("Premium thresholds must be positive finite Decimals")
        if self.exit_below is not None:
            for ceiling in (self.exit_above, self.max_entry):
                if ceiling is not None and self.exit_below >= ceiling:
                    raise ValueError("Lower bid exit must be below upper exit and entry cap")

    def checkpoint(self) -> dict[str, str | None]:
        return {k: str(v) if v is not None else None for k, v in asdict(self).items()}

    @classmethod
    def restore(cls, value: Any) -> PremiumLimits:
        if not isinstance(value, dict) or value.keys() != {"exit_below", "exit_above", "max_entry"}:
            raise ValueError("Invalid premium limit checkpoint")
        if any(v is not None and not isinstance(v, str) for v in value.values()):
            raise ValueError("Invalid premium threshold")
        return cls(**{k: Decimal(v) if v is not None else None for k, v in value.items()})


class OptionRunner(EquityRunner):
    """One selected long contract with underlying signals and optional premium limits.

    Completion/warmup uses the independent underlying one-minute bar feed.
    Execution uses the exact selected option's live quote and SMART tick ladder.
    Observation is the default via RunnerConfig.dry_run. Stops retain holdings.
    """

    def __init__(self, broker: PaperBroker, config: RunnerConfig, selector: Option,
                 *, entry_when: str | None = None, premium_grid: Decimal = Decimal(".05"),
                 strategy: CompletedBarStrategy | None = None,
                 limits: PremiumLimits = PremiumLimits()) -> None:
        if selector.symbol != config.symbol or config.quantity != 1:
            raise ValueError("Option runner requires a matching underlying and one contract")
        if strategy is None:
            if entry_when is None:
                entry_when = "above_sma"
            if entry_when not in ENTRY_SIGNALS:
                raise ValueError(f"entry_when must be one of {ENTRY_SIGNALS}")
            if entry_when not in {"above_sma", "below_sma"} and config.window < 3:
                raise ValueError("Breakout and reversal signals require at least three closes")
        elif entry_when is not None:
            raise ValueError("Choose either entry_when or strategy")
        if not isinstance(limits, PremiumLimits):
            raise ValueError("Expected PremiumLimits")
        if (not isinstance(premium_grid, Decimal) or not premium_grid.is_finite()
            or premium_grid <= 0):
            raise ValueError("premium_grid must be a positive finite Decimal")
        super().__init__(broker, config, strategy=strategy)
        self.limits = limits
        self._exit_latched = False
        self.premium_grid = premium_grid
        self.selector, self.entry_when = selector, entry_when
        self._option_id: int | None = None
        self._multiplier: Decimal | None = None
        self._rules: tuple[tuple[Decimal, Decimal], ...] = ()

    @property
    def trade_instrument_id(self) -> int | None:
        return self._option_id

    def _prepare_contract(self, series: BarSeries) -> None:
        contract, rules = self.broker._adapter.resolve_option(self.selector)
        multiplier = money(contract.multiplier)
        if (type(contract.conId) is not int or contract.conId <= 0
            or multiplier is None or multiplier <= 0):
            raise BrokerError("Option runner requires resolved contract identity and multiplier")
        if ((self._option_id is not None and self._option_id != contract.conId)
            or (self._multiplier is not None and self._multiplier != multiplier)):
            raise BrokerError("Resolved option differs from the persisted trading contract")
        tick_at(Decimal(0), rules)
        self._option_id, self._multiplier, self._rules = contract.conId, multiplier, rules

    def _check_lifecycle(self, at: datetime) -> None:
        if self.selector.expiry <= at.astimezone(NY).date():
            raise BrokerError("Expiry-day and expired option strategies are unsupported")

    def _quote_matches(self, quote: Quote) -> bool:
        q = quote.instrument
        return (super()._quote_matches(quote) and q.asset_type == "option" and q.currency == "USD"
                and money(q.multiplier) == self._multiplier
                and q.expiry == self.selector.expiry.strftime("%Y%m%d")
                and money(q.strike) == money(self.selector.strike)
                and q.right == self.selector.right
                and (not self.selector.trading_class
                     or q.trading_class == self.selector.trading_class))

    def _limit_price(self, quote: Quote, side: str) -> Decimal:
        raw = Decimal(str(quote.ask if side == "BUY" else quote.bid))
        # TWS paper options do not reliably simulate penny fills. Use a coarser
        # explicit grid and still require the result to satisfy the real SMART rule.
        price = (raw / self.premium_grid).to_integral_value(
            rounding=ROUND_UP if side == "BUY" else ROUND_DOWN,
        ) * self.premium_grid
        if price <= 0:
            raise BrokerError("Option premium is below the configured execution grid")
        price = round_limit(price, side, self._rules)
        if price % self.premium_grid:
            raise BrokerError("Option premium grid conflicts with the broker tick ladder")
        if side == "BUY" and self.limits.max_entry is not None and price > self.limits.max_entry:
            raise BrokerError("Rounded option buy limit exceeds the maximum entry premium")
        return price

    def _notional(self, price: Decimal, quantity: Decimal) -> Decimal:
        if self._multiplier is None:
            raise BrokerError("Option multiplier is unresolved")
        return price * quantity * self._multiplier

    def _submit_order(self, side: str, quantity: int, price: Decimal, quote: Quote,
                      *, key: str, check: OrderCheck) -> int:
        return self.broker.submit_option_limit(self.selector, side, quantity, float(price),
                                               quote=quote, tag=self.run_id, key=key, _check=check)

    def _target(self, closes: list[float]) -> int:
        if self.entry_when == "above_sma":
            return super()._target(closes)
        window = closes[-self.config.window:]
        last = window[-1]
        if self.entry_when == "below_sma":
            return int(last < sum(window) / self.config.window)
        if self.entry_when == "breakout_up":
            return int(last > max(window[:-1]))
        if self.entry_when == "breakout_down":
            return int(last < min(window[:-1]))
        prior = window[-2]
        if self.entry_when == "rebound_low":
            return int(prior < min(window[:-2]) and last > prior)
        if self.entry_when == "reversal_high":
            return int(prior > max(window[:-2]) and last < prior)
        raise ValueError("Unrecognized option signal")

    def _adjust_target(self, target: int, quote: Quote) -> int:
        if target == 0:
            self._exit_latched = False
            return 0
        if self._exit_latched:
            return 0
        bid = money(quote.bid)
        if bid is None or bid <= 0:
            raise BrokerError("Invalid option bid")
        lower, upper = self.limits.exit_below, self.limits.exit_above
        if (lower is not None and bid <= lower) or (upper is not None and bid >= upper):
            self._exit_latched = True
            self._log("premium_exit", bid=str(bid), limits=self.limits.checkpoint())
            return 0
        return target

    def _execution_checkpoint(self) -> dict[str, Any]:
        return dict(kind="option", version=3, selector={**asdict(self.selector),
                    "expiry": self.selector.expiry.isoformat()}, entry_when=self.entry_when,
                    instrument_id=self._option_id,
                    multiplier=str(self._multiplier) if self._multiplier is not None else None,
                    premium_grid=str(self.premium_grid),
                    limits=self.limits.checkpoint(),
                    exit_latched=self._exit_latched,
                    rules=[[str(edge), str(tick)] for edge, tick in self._rules])

    @classmethod
    def from_execution_checkpoint(cls, broker: PaperBroker, config: RunnerConfig,
                                  value: dict[str, Any], *,
                                  strategy: CompletedBarStrategy | None = None) -> OptionRunner:
        try:
            selector = Option(**{**value["selector"],
                                 "expiry": date.fromisoformat(value["selector"]["expiry"])})
            if (value["entry_when"] is None) != (strategy is not None):
                raise ValueError("Option signal and strategy mismatch")
            if "version" not in value and "limits" not in value and "exit_latched" not in value:
                limits = PremiumLimits()
                latched = False
            elif type(value.get("version")) is int and value["version"] in (2, 3):
                limits = PremiumLimits.restore(value["limits"])
                if value["version"] == 3:
                    latched = value["exit_latched"]
                    if type(latched) is not bool:
                        raise ValueError("Invalid premium exit latch")
                else:
                    # Earlier checkpoints lacked evidence that a premium exit had reset.
                    latched = limits.exit_below is not None or limits.exit_above is not None
            else:
                raise ValueError("Unsupported option checkpoint version")
            runner = cls(
                broker, config, selector, entry_when=value["entry_when"], strategy=strategy,
                limits=limits, premium_grid=Decimal(value.get("premium_grid", ".05")),
            )
            runner._exit_latched = latched
            identity, multiplier = value["instrument_id"], money(value["multiplier"])
            rules = tuple((Decimal(e), Decimal(t)) for e, t in value["rules"])
            if type(identity) is not int or identity <= 0 or multiplier is None or multiplier <= 0:
                raise ValueError("invalid resolved option identity/multiplier")
            tick_at(Decimal(0), rules)
        except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise BrokerError(f"Invalid option runner checkpoint: {exc}") from exc
        runner._option_id, runner._multiplier, runner._rules = identity, multiplier, rules
        return runner
