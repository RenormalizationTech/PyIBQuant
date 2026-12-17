"""Frozen, broker-independent research inputs and explicit calendar comparisons."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections.abc import Iterable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from ._bar_csv import read_bars, write_bars
from .bars import _DATE_INTERVALS, Bar, BarSeries, _iso_timestamp

_INTRADAY_INTERVAL = re.compile(r"[1-9][0-9]*(?:s|min|h)")


def _stamp(value: str, kind: str) -> date | datetime:
    if kind == "date":
        return date.fromisoformat(value)
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise ValueError("Dataset datetimes must include a timezone")
    return result.astimezone(UTC)


def _encoded(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _number(value: Any) -> float:
    # Preserve JSON integer/float representation so reload keeps the input digest.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError('Dataset OHLCV values must be JSON numbers (or null volume)')
    return value


def _temporary_file(target: Path) -> Path:
    with NamedTemporaryFile(dir=target.parent, prefix=f".{target.name}.",
                            suffix=".tmp", delete=False) as stream:
        return Path(stream.name)


@contextmanager
def _staged_file(target: Path) -> Iterator[Path]:
    if target.is_dir():
        raise IsADirectoryError(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = _temporary_file(target)
    try:
        yield temporary
    finally:
        temporary.unlink(missing_ok=True)


def _publish_csv_files(files: Sequence[tuple[Path, Path]]) -> None:
    if len(files) == 1:
        staged, target = files[0]
        os.replace(staged, target)
        return

    backups: dict[Path, Path] = {}
    published: list[Path] = []
    try:
        for _, target in files:
            if target.exists():
                backup = backups[target] = _temporary_file(target)
                shutil.copy2(target, backup)
        for staged, target in files:
            os.replace(staged, target)
            published.append(target)
    except Exception as exc:
        rollback_errors: list[Exception] = []
        for target in reversed(published):
            original = backups.pop(target, None)
            try:
                if original is None:
                    target.unlink(missing_ok=True)
                else:
                    os.replace(original, target)
            except Exception as error:
                if original is not None:
                    error.add_note(f"Original file retained at {original}")
                rollback_errors.append(error)
        if rollback_errors:
            raise ExceptionGroup("CSV publication and rollback failed", [exc, *rollback_errors])
        raise
    finally:
        for backup in backups.values():
            backup.unlink(missing_ok=True)


@dataclass(frozen=True)
class CoverageAudit:
    """Comparison to caller-supplied expected bar starts, not an exchange calendar."""

    expected_count: int
    observed_count: int
    missing: tuple[date | datetime, ...]
    unexpected: tuple[date | datetime, ...]
    unconfirmed: tuple[date | datetime, ...]
    finality_checked: bool

    @property
    def matches_calendar(self) -> bool:
        return not self.missing and not self.unexpected


@dataclass(frozen=True, init=False)
class BarDataset:
    """Immutable snapshot with copied provenance; loading never connects to IBKR.

    A single JSON document commits bars and metadata together. Its SHA-256 detects
    accidental edits, not authenticity. File format version is separate from the
    embedded provider metadata schema. Live updates cannot modify a saved dataset.
    """

    _bars: tuple[Bar, ...]
    _metadata_json: str

    @classmethod
    def from_series(cls, series: BarSeries) -> BarDataset:
        # Capture bar rows and their coverage metadata under the same snapshot lock.
        with series._lock:
            return cls._create(series.snapshot(), series.metadata())

    @classmethod
    def _create(cls, bars: tuple[Bar, ...], metadata: dict[str, Any]) -> BarDataset:
        kind = metadata.get("timestamp_kind")
        interval = metadata.get("interval")
        if kind not in {"date", "datetime"} or not isinstance(interval, str) or not interval:
            raise ValueError("Dataset requires an interval and timestamp kind")
        if not isinstance(metadata.get("symbol"), str) or not metadata["symbol"]:
            raise ValueError("Dataset requires a symbol")
        if (interval in _DATE_INTERVALS) != (kind == "date"):
            raise ValueError("Dataset interval and timestamp kind disagree")
        previous = None
        for bar in bars:
            if (isinstance(bar.timestamp, datetime)) != (kind == "datetime"):
                raise ValueError("Dataset contains inconsistent timestamp kinds")
            if previous is not None and bar.timestamp <= previous:
                raise ValueError("Dataset timestamps must be unique and increasing")
            previous = bar.timestamp
        coverage = metadata.get("coverage", {})
        if (coverage.get("rows") != len(bars)
                or coverage.get("first") != (_iso_timestamp(bars[0].timestamp) if bars else None)
                or coverage.get("last") != (_iso_timestamp(bars[-1].timestamp) if bars else None)):
            raise ValueError("Dataset coverage metadata does not match its bars")
        query = metadata.get("query", {})
        if query.get("mode") == "range":
            start, end = _stamp(query["start"], kind), _stamp(query["end"], kind)
            if start >= end or any(not start <= bar.timestamp < end for bar in bars):
                raise ValueError("Dataset bars fall outside the requested range")
        result = object.__new__(cls)
        object.__setattr__(result, "_bars", bars)
        object.__setattr__(result, "_metadata_json", _encoded(metadata))
        return result

    def snapshot(self) -> tuple[Bar, ...]:
        return self._bars

    def __len__(self) -> int:
        return len(self._bars)

    def metadata(self) -> dict[str, Any]:
        """Return an independent provenance copy, including original receipt time."""
        return json.loads(self._metadata_json)

    def describe(self) -> dict[str, Any]:
        """Summarize recorded identity and acquisition semantics, without guessing."""
        metadata = self.metadata()
        return dict(
            fingerprint=self.fingerprint(), rows=len(self), provider=metadata.get('provider'),
            instrument={key: metadata.get(key) for key in (
                'symbol', 'instrument_id', 'asset_type', 'currency', 'exchange',
                'primary_exchange', 'multiplier', 'option',
            )},
            sampling={key: metadata.get(key) for key in (
                'interval', 'data_type', 'adjustment', 'regular_hours',
                'session_timezone', 'timestamp_kind', 'timestamp_timezone',
            )},
            query=metadata.get('query'), coverage=metadata.get('coverage'),
            download=metadata.get('download'),
        )

    def quality_report(
        self, expected: Iterable[date | datetime] | None = None, *,
        finalized_through: date | datetime | None = None,
    ) -> dict[str, Any]:
        """Report observations and optional caller assertions; never certify quality.

        expected contains bar starts from the caller's calendar for this exact
        query/sampling. With no calendar, missing/unexpected counts remain unknown.
        Finality uses audit()'s inclusive BAR-START assertion, not bar-end inference.
        Price/volume counts are descriptive flags, not corrections or validity rules.
        The original provenance and fingerprint are never changed by a report.
        """
        metadata = self.metadata()
        audit = self.audit(expected if expected is not None else (
            bar.timestamp for bar in self._bars), finalized_through=finalized_through)
        calendar = None if expected is None else dict(
            basis='caller_supplied_bar_starts', expected_count=audit.expected_count,
            observed_count=audit.observed_count, matches_calendar=audit.matches_calendar,
            missing=[_iso_timestamp(stamp) for stamp in audit.missing],
            unexpected=[_iso_timestamp(stamp) for stamp in audit.unexpected],
            missing_count=len(audit.missing), unexpected_count=len(audit.unexpected),
        )
        flags = dict(
            null_volume=sum(bar.volume is None for bar in self._bars),
            zero_volume=sum(bar.volume == 0 for bar in self._bars),
            negative_volume=sum(bar.volume is not None and bar.volume < 0 for bar in self._bars),
            nonpositive_price=sum(min(bar.open, bar.high, bar.low, bar.close) <= 0
                                  for bar in self._bars),
            inconsistent_ohlc=sum(not (bar.low <= min(bar.open, bar.close)
                                      <= max(bar.open, bar.close) <= bar.high)
                                  for bar in self._bars),
        )
        warnings = list(metadata.get('warnings', []))
        if not self._bars:
            warnings.append('Dataset has no observed bars.')
        complete = metadata.get('download', {}).get('complete')
        if complete is not True:
            warnings.append('Download is incomplete.' if complete is False
                            else 'Download completeness is unknown.')
        if expected is None:
            warnings.append('No expected calendar supplied; missing market bars are unknown.')
        elif not audit.matches_calendar:
            warnings.append('Observed bar starts do not match the supplied calendar.')
        if audit.unconfirmed:
            warnings.append('Some observed bars lack caller confirmation of finality.')
        for key in ('error', 'schedule_error'):
            if metadata.get(key):
                warnings.append(f'{key}: {metadata[key]}')
        return dict(
            schema_version=1, description=self.describe(), observations=flags,
            calendar=calendar,
            finality=dict(
                basis=('caller_asserted_inclusive_bar_start'
                       if audit.finality_checked else 'unknown'),
                finalized_through=(_iso_timestamp(finalized_through)
                                   if finalized_through is not None else None),
                confirmed_count=len(self) - len(audit.unconfirmed),
                unconfirmed_count=len(audit.unconfirmed),
                unconfirmed=[_iso_timestamp(stamp) for stamp in audit.unconfirmed],
            ),
            warnings=warnings,
        )

    def to_records(self) -> list[dict[str, Any]]:
        return [dict(timestamp=(bar.timestamp.astimezone(UTC)
                                if isinstance(bar.timestamp, datetime) else bar.timestamp),
                     open=bar.open, high=bar.high, low=bar.low, close=bar.close,
                     volume=bar.volume,
                     **({"trade_count": bar.trade_count} if bar.trade_count is not None else {}))
                for bar in self._bars]

    def _payload(self) -> dict[str, Any]:
        return dict(metadata=self.metadata(), bars=[
            {**row, "timestamp": row["timestamp"].isoformat()} for row in self.to_records()
        ])

    def fingerprint(self) -> str:
        """Content digest of frozen bars and provenance, matching the saved file."""
        return hashlib.sha256(_encoded(self._payload()).encode()).hexdigest()

    def to_csv(
        self, path: str | Path, *, metadata_path: str | Path | None = None,
    ) -> Path:
        """Export bars, optionally with an explicit provenance and checksum sidecar."""
        target = Path(path).expanduser().resolve()
        sidecar = Path(metadata_path).expanduser().resolve() if metadata_path is not None else None
        if sidecar == target or (
            sidecar is not None and (sidecar in target.parents or target in sidecar.parents)
        ):
            raise ValueError("CSV and metadata paths must be separate files")
        with ExitStack() as stack:
            _publish_csv_files(self._stage_csv(stack, target, sidecar))
        return target

    def _stage_csv(
        self, stack: ExitStack, target: Path, sidecar: Path | None,
    ) -> list[tuple[Path, Path]]:
        csv_file = stack.enter_context(_staged_file(target))
        with csv_file.open("w", encoding="utf-8", newline="") as stream:
            write_bars(stream, self._bars)
        files = [(csv_file, target)]
        if sidecar is not None:
            with csv_file.open("rb") as stream:
                csv_digest = hashlib.file_digest(stream, "sha256").hexdigest()
            document = dict(format="pyibquant.bars.csv", version=1, csv_sha256=csv_digest,
                            dataset_sha256=self.fingerprint(), metadata=self.metadata())
            metadata_file = stack.enter_context(_staged_file(sidecar))
            metadata_file.write_text(_encoded(document) + "\n", encoding="utf-8")
            files.append((metadata_file, sidecar))
        return files

    @classmethod
    def from_csv(
        cls, path: str | Path, *, symbol: str | None = None, interval: str | None = None,
        metadata_path: str | Path | None = None,
    ) -> BarDataset:
        """Load bars offline, requiring symbol and interval when no sidecar is supplied."""
        if metadata_path is None:
            if not isinstance(symbol, str) or not symbol.strip():
                raise ValueError("Bare CSV import requires a nonblank symbol")
            if not isinstance(interval, str) or (
                interval not in _DATE_INTERVALS and not _INTRADAY_INTERVAL.fullmatch(interval)
            ):
                raise ValueError("Bare CSV import requires an interval: 1d, 1w, 1y, "
                                 "or a positive integer followed by s, min or h")
            kind = "date" if interval in _DATE_INTERVALS else "datetime"
            content = Path(path).expanduser().read_bytes()
            bars = read_bars(content, kind)
            return cls._create(bars, dict(
                schema_version=1, symbol=symbol, interval=interval, provider=None,
                source=dict(kind="csv", sha256=hashlib.sha256(content).hexdigest()),
                timestamp_kind=kind, timestamp_timezone=None if kind == "date" else "UTC",
                query=dict(mode="unknown"), download=dict(complete=None),
                coverage=dict(
                    rows=len(bars), first=_iso_timestamp(bars[0].timestamp) if bars else None,
                    last=_iso_timestamp(bars[-1].timestamp) if bars else None,
                    gaps="not_verified", bar_finality="not_verified",
                ),
            ))

        content = Path(path).expanduser().read_bytes()
        document = json.loads(Path(metadata_path).expanduser().read_text(encoding="utf-8"))
        try:
            if (document["format"] != "pyibquant.bars.csv"
                    or type(document["version"]) is not int or document["version"] != 1):
                raise ValueError("Unsupported CSV metadata format/version")
            if hashlib.sha256(content).hexdigest() != document["csv_sha256"]:
                raise ValueError("CSV SHA-256 check failed for the supplied metadata sidecar")
            metadata = document["metadata"]
            if symbol is not None and symbol != metadata["symbol"]:
                raise ValueError("Requested symbol does not match the CSV metadata")
            if interval is not None and interval != metadata["interval"]:
                raise ValueError("Requested interval does not match the CSV metadata")
            result = cls._create(read_bars(content, metadata["timestamp_kind"]), metadata)
            if result.fingerprint() != document["dataset_sha256"]:
                raise ValueError("Dataset SHA-256 check failed for the supplied CSV metadata")
            return result
        except (KeyError, TypeError, AttributeError, OverflowError) as exc:
            raise ValueError("Malformed CSV metadata sidecar") from exc

    def save(self, path: str | Path) -> Path:
        """Atomically replace one file with all rows, provenance and integrity digest."""
        payload = self._payload()
        digest = hashlib.sha256(_encoded(payload).encode()).hexdigest()
        document = dict(format="pyibquant.bars", version=1, sha256=digest, payload=payload)
        target = Path(path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=target.parent,
                prefix=f".{target.name}.", suffix=".tmp", delete=False,
            ) as stream:
                temporary = Path(stream.name)
                stream.write(_encoded(document) + "\n")
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return target

    @classmethod
    def load(cls, path: str | Path) -> BarDataset:
        """Read a supported dataset; reject corrupt, inconsistent or edited content."""
        return cls._from_document(json.loads(Path(path).expanduser().read_text(encoding="utf-8")))

    def _document(self) -> dict[str, Any]:
        return dict(format="pyibquant.bars", version=1, sha256=self.fingerprint(),
                    payload=self._payload())

    @classmethod
    def _from_document(cls, document: Any) -> BarDataset:
        try:
            if (document["format"] != "pyibquant.bars"
                    or type(document["version"]) is not int or document["version"] != 1):
                raise ValueError("Unsupported dataset format/version")
            payload = document["payload"]
            digest = hashlib.sha256(_encoded(payload).encode()).hexdigest()
            if digest != document["sha256"]:
                raise ValueError("Dataset integrity check failed")
            metadata = payload["metadata"]
            bars = tuple(
                Bar(_stamp(row["timestamp"], metadata["timestamp_kind"]),
                    _number(row['open']), _number(row['high']),
                    _number(row['low']), _number(row['close']),
                    None if row['volume'] is None else _number(row['volume']),
                    row.get('trade_count'))
                for row in payload["bars"]
            )
            return cls._create(bars, metadata)
        except (KeyError, TypeError, AttributeError, OverflowError) as exc:
            raise ValueError("Malformed dataset document") from exc

    def audit(
        self, expected: Iterable[date | datetime], *,
        finalized_through: date | datetime | None = None,
    ) -> CoverageAudit:
        """Compare all rows to explicit expected bar starts (same query/hours).

        Supply trading dates for daily bars or bar starts from a trusted calendar
        for intraday/week/year bars. No weekday/holiday/session assumptions are
        made here. finalized_through is a caller assertion: bars with starts at or
        before it are final. Without it, every observed bar remains unconfirmed.
        This comparison does not change stored provider provenance or certify data.
        """
        kind = self.metadata()["timestamp_kind"]

        def normalize(value: date | datetime) -> date | datetime:
            if not isinstance(value, date) or isinstance(value, datetime) != (kind == "datetime"):
                raise ValueError("Audit timestamps must match the dataset timestamp kind")
            return _stamp(value.isoformat(), kind)

        values = [normalize(value) for value in expected]
        if len(set(values)) != len(values):
            raise ValueError("Expected calendar contains duplicate bar starts")
        expected_set = set(values)
        observed = {normalize(bar.timestamp) for bar in self._bars}
        final = normalize(finalized_through) if finalized_through is not None else None
        return CoverageAudit(
            len(expected_set), len(observed), tuple(sorted(expected_set - observed)),
            tuple(sorted(observed - expected_set)),
            tuple(sorted(value for value in observed if final is None or value > final)),
            final is not None,
        )
