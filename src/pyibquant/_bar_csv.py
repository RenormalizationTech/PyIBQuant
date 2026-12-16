"""CSV encoding for frozen OHLCV data."""

from __future__ import annotations

import csv
import re
from datetime import UTC, date, datetime
from io import StringIO
from typing import TextIO

from .bars import _EXPORT_COLUMNS, Bar, _iso_timestamp

_INTEGER = re.compile(r"[+-]?[0-9]+")
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_DATETIME = re.compile(
    _DATE.pattern + r"[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?"
    r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
_COLUMNS = (*_EXPORT_COLUMNS, "trade_count")


def _timestamp(value: str, kind: str) -> date | datetime:
    if kind == "date" and _DATE.fullmatch(value):
        return date.fromisoformat(value)
    if kind == "datetime" and _DATETIME.fullmatch(value):
        return datetime.fromisoformat(value).astimezone(UTC)
    raise ValueError(f"Invalid timestamp for {kind} bars: {value!r}")


def _numeric(value: str, name: str) -> int | float:
    if _INTEGER.fullmatch(value):
        return int(value)
    if _DECIMAL.fullmatch(value):
        return float(value)
    raise ValueError(f"Invalid {name}: {value!r}")


def _numeric_text(value: float | None) -> str:
    if value is None:
        return ""
    if isinstance(value, int) and not isinstance(value, bool):
        return int.__repr__(value)
    if isinstance(value, float):
        return float.__repr__(value)
    raise ValueError("CSV OHLCV values must be numbers or blank volume")


def read_bars(content: bytes, kind: str) -> tuple[Bar, ...]:
    reader = csv.reader(StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
    bars: list[Bar] = []
    try:
        header = next(reader, [])
        if (len(header) != len(set(header))
                or set(header) not in (set(_EXPORT_COLUMNS), set(_COLUMNS))):
            raise ValueError("CSV requires timestamp, open, high, low, close, volume "
                             "and optionally trade_count")
        for fields in reader:
            if len(fields) != len(header):
                raise ValueError("CSV row has the wrong number of columns")
            row = dict(zip(header, fields))
            count = row.get("trade_count", "")
            if count and not _INTEGER.fullmatch(count):
                raise ValueError(f"Invalid trade_count: {count!r}")
            bars.append(Bar(
                _timestamp(row["timestamp"], kind),
                _numeric(row["open"], "open"),
                _numeric(row["high"], "high"),
                _numeric(row["low"], "low"),
                _numeric(row["close"], "close"),
                _numeric(row["volume"], "volume") if row["volume"] else None,
                int(count) if count else None,
            ))
    except (csv.Error, OverflowError, ValueError) as exc:
        raise ValueError(f"Invalid bar CSV at line {reader.line_num or 1}: {exc}") from exc
    return tuple(bars)


def write_bars(stream: TextIO, bars: tuple[Bar, ...]) -> None:
    include_count = any(bar.trade_count is not None for bar in bars)
    writer = csv.writer(stream)
    writer.writerow(_COLUMNS if include_count else _EXPORT_COLUMNS)
    for bar in bars:
        values = (bar.open, bar.high, bar.low, bar.close, bar.volume)
        row = (_iso_timestamp(bar.timestamp), *map(_numeric_text, values))
        writer.writerow((*row, bar.trade_count) if include_count else row)
