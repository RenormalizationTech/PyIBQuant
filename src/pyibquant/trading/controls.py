"""In-process controls for a fixed group of local paper runners."""

from __future__ import annotations

from collections.abc import Iterable
from threading import RLock
from typing import Any

from ..bars import BarSeries
from ..broker import BrokerError, PaperBroker
from .runner import EquityRunner


class PaperControls:
    """Operate only explicitly registered runners. No HTTP command dispatch."""

    def __init__(self, broker: PaperBroker, runners: Iterable[EquityRunner]) -> None:
        self.broker = broker
        self._runners: dict[str, EquityRunner] = {}
        self._lock = RLock()
        self._halted = False
        for runner in runners:
            if runner.broker is not broker:
                raise ValueError("All runners must use the same broker instance")
            if runner.run_id in self._runners:
                raise ValueError("Duplicate run ID")
            self._runners[runner.run_id] = runner

    def status(self) -> dict[str, Any]:
        """Return only local lifecycle information, never callback arguments or state."""
        return {
            "halted": self._halted,
            "runners": [
                dict(
                    run_id=runner.run_id,
                    symbol=runner.config.symbol,
                    mode="observation" if runner.config.dry_run else "paper execution",
                    status=runner.status,
                    reason=runner.reason,
                )
                for runner in self._runners.values()
            ],
        }

    def _check_start(self) -> None:
        if self._halted or self.broker.account_risk()["stop"] is not None:
            raise BrokerError("Emergency stop active")

    def start(self, run_id: str, series: BarSeries) -> None:
        with self._lock:
            self._check_start()
            self._runners[run_id].start(series)

    def pause(self, run_id: str) -> None:
        with self._lock:
            runner = self._runners[run_id]
            with runner._lock:
                if runner.status != "running":
                    raise BrokerError("Only a running strategy can be paused")
                runner.pause()

    def resume(self, run_id: str, series: BarSeries, *, new_session: bool = False) -> None:
        with self._lock:
            self._check_start()
            self._runners[run_id].resume(series, new_session=new_session)

    def stop(self, run_id: str) -> None:
        with self._lock:
            self._runners[run_id].stop()

    def emergency_stop(self, reason: str = "Operator emergency stop") -> None:
        """Latch the account journal and stop registered runs even if one action fails.

        Outstanding orders and positions require separate explicit handling. A failure
        means the caller must verify both broker and local status before recovery.
        """
        # A resume can hold the control lock during network reconciliation.
        # Latch new submissions immediately, then wait for local lifecycle work.
        self._halted = True
        errors = []
        try:
            self.broker.halt_orders(reason.strip() or "Operator emergency stop")
        except Exception as error:
            errors.append(error)
        with self._lock:
            for runner in self._runners.values():
                try:
                    runner.stop()
                except Exception as error:
                    errors.append(error)
            if errors:
                raise ExceptionGroup("Emergency stop incomplete", errors)
