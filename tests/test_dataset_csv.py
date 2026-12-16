"""Offline CSV exchange for frozen datasets and labelled inputs."""

import hashlib
import json
import os
from datetime import UTC, date, datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from pyibquant import Bar, BarDataset, BarDatasetCollection, BarSeries
from pyibquant.backtest import backtest_equity

HEADER = "timestamp,open,high,low,close,volume"


def _series(interval="1d"):
    series = BarSeries("DEMO", interval)
    series.instrument_id = 123
    series.asset_type = "equity"
    series.currency = "USD"
    series.multiplier = 1
    series.data_type = "TRADES"
    series.adjustment = "splits_only"
    series.session_timezone = "America/New_York"
    series.download_complete = True
    stamps = [date(2026, 1, day) for day in (5, 6, 7)]
    if interval == "1min":
        stamps = [datetime(2026, 1, 5, 9, minute, tzinfo=timezone(timedelta(hours=-5)))
                  for minute in (30, 31, 32)]
    series.requested_start = stamps[0]
    series.requested_end = stamps[-1] + timedelta(days=1)
    series.warnings.append("Fixture provenance.")
    series.update(Bar(stamps[0], 10, 12.0, 9, 11.0, None))
    series.update(Bar(stamps[1], 11.0, 13, 10.0, 12, 9007199254740993, trade_count=0))
    series.update(Bar(stamps[2], 12, 13, 10, 11, 0.0, trade_count=42))
    return series


@pytest.mark.parametrize("interval", ["1d", "1min"])
def test_sidecar_roundtrip_preserves_full_fingerprint_and_numeric_types(tmp_path, interval):
    series = _series(interval)
    source = BarDataset.from_series(series)
    sidecar = tmp_path / "provenance" / "demo.json"
    path = source.to_csv(tmp_path / "data" / "demo.csv", metadata_path=sidecar)
    restored = BarDataset.from_csv(path, metadata_path=sidecar, symbol="DEMO", interval=interval)
    assert restored.metadata() == source.metadata()
    assert restored.fingerprint() == source.fingerprint()
    assert path.read_text().splitlines()[0] == HEADER + ",trade_count"
    first, second, last = restored.snapshot()
    assert type(first.open) is int and type(first.close) is float
    assert first.volume is None and first.trade_count is None
    assert type(second.volume) is int and second.volume == 9007199254740993
    assert (second.trade_count, last.trade_count) == (0, 42)
    assert type(last.volume) is float and last.volume == 0
    if interval == "1min":
        assert first.timestamp == datetime(2026, 1, 5, 14, 30, tzinfo=UTC)
        assert first.timestamp.tzinfo is UTC
    else:
        assert type(first.timestamp) is date


def test_series_still_exports_six_columns_and_bare_csv_requires_identity(tmp_path):
    series = _series()
    path = series.to_csv(tmp_path / "demo.csv")
    lines = path.read_text().splitlines()
    assert lines[0] == HEADER
    assert lines[1] == "2026-01-05,10,12.0,9,11.0,"
    with pytest.raises(ValueError, match="symbol"):
        BarDataset.from_csv(path, interval="1d")
    with pytest.raises(ValueError, match="interval"):
        BarDataset.from_csv(path, symbol="DEMO")
    bare = BarDataset.from_csv(path, symbol="DEMO", interval="1d")
    assert bare.metadata()["source"] == {
        "kind": "csv", "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    assert bare.metadata()["provider"] is None
    assert bare.metadata()["query"]["mode"] == "unknown"
    assert bare.metadata()["download"]["complete"] is None
    assert bare.metadata()["coverage"]["rows"] == len(series)
    assert all(bar.trade_count is None for bar in bare.snapshot())
    with pytest.raises(ValueError, match="split-adjusted"):
        backtest_equity(bare, [False] * len(bare), finalized_through=date(2026, 1, 7),
                        initial_cash=1000, shares=1)


@pytest.mark.parametrize("interval", ["1d ", " 1min", "0s", "-2h", "1.5h", "daily", "2d", ""])
def test_bare_interval_validation(tmp_path, interval):
    path = tmp_path / "demo.csv"
    path.write_text(HEADER + "\n")
    with pytest.raises(ValueError, match="interval"):
        BarDataset.from_csv(path, symbol="DEMO", interval=interval)


@pytest.mark.parametrize("interval", ["1d", "1w", "1y", "7s", "12min", "18h"])
def test_bare_interval_timestamp_kind(tmp_path, interval):
    path = tmp_path / "demo.csv"
    path.write_text(HEADER + "\n")
    loaded = BarDataset.from_csv(path, symbol="DEMO", interval=interval)
    assert loaded.metadata()["timestamp_kind"] == ("date" if interval[-1] in "dwy" else "datetime")


def test_verified_sidecar_retains_metadata_for_strict_backtest(tmp_path):
    series = _series()
    series.update(Bar(date(2026, 1, 5), 10, 12, 9, 11, 500))
    source = BarDataset.from_series(series)
    sidecar = tmp_path / "demo.json"
    path = source.to_csv(tmp_path / "demo.csv", metadata_path=sidecar)
    restored = BarDataset.from_csv(path, metadata_path=sidecar)
    result = backtest_equity(restored, [True, False, False], finalized_through=date(2026, 1, 7),
                             initial_cash=1000, shares=1)
    assert len(result.fills) == 2


def test_bare_import_normalizes_aware_times_and_allows_reordered_header(tmp_path):
    path = tmp_path / "input.csv"
    path.write_text(
        "\ufefftrade_count,volume,close,open,high,low,timestamp\n"
        "0,,1.1,1,2,.5,2026-01-05T09:30:00-05:00\n"
        ",2.5e2,1.3,1.1,2,1,2026-01-05T14:31:00Z\n",
        encoding="utf-8",
    )
    bars = BarDataset.from_csv(path, symbol="DEMO", interval="1min").snapshot()
    assert bars == (
        Bar(datetime(2026, 1, 5, 14, 30, tzinfo=UTC), 1, 2, .5, 1.1, None, 0),
        Bar(datetime(2026, 1, 5, 14, 31, tzinfo=UTC), 1.1, 2, 1, 1.3, 250.0),
    )


@pytest.mark.parametrize(("content", "interval", "error"), [
    (HEADER + "\n", "1d", None),
    ("timestamp,open,high,low,close,close\n", "1d", "requires"),
    (HEADER + ",symbol\n", "1d", "requires"),
    (HEADER + "\n2026-01-05,1,2,1,2\n", "1d", "number of columns"),
    (HEADER + '\n"2026-01-05,1,2,1,2,3\n', "1d", "line"),
    (HEADER + "\n2026-01-05,1,2,1,2,3,4\n", "1d", "number of columns"),
    (HEADER + "\n2026-02-30,1,2,1,2,3\n", "1d", "line"),
    (HEADER + "\n2026-01-05T09:30:00,1,2,1,2,3\n", "1min", "timestamp"),
    (HEADER + "\n2026-01-05T09:30:00Z,1,2,1,2,3\n", "1d", "timestamp"),
    (HEADER + "\n2026-01-05,1,2,1,2,3\n", "1min", "timestamp"),
    (HEADER + "\n2026-01-05T09:30:00+01:99,1,2,1,2,3\n", "1min", "timestamp"),
    (HEADER + "\n2026-01-05T09:30:00.0000001Z,1,2,1,2,3\n", "1min", "timestamp"),
    (HEADER + "\n2026-01-06,1,2,1,2,3\n2026-01-05,1,2,1,2,3\n", "1d", "increasing"),
    (HEADER + "\n2026-01-05,1,2,1,2,3\n2026-01-05,1,2,1,2,3\n", "1d", "unique"),
    (HEADER + "\n2026-01-05T09:30:00-05:00,1,2,1,2,3\n"
              "2026-01-05T14:30:00Z,1,2,1,2,3\n", "1min", "unique"),
])
def test_csv_structure_and_timestamp_validation(tmp_path, content, interval, error):
    path = tmp_path / "input.csv"
    path.write_text(content)
    if error is None:
        assert not BarDataset.from_csv(path, symbol="DEMO", interval=interval).snapshot()
    else:
        with pytest.raises(ValueError, match=error):
            BarDataset.from_csv(path, symbol="DEMO", interval=interval)


@pytest.mark.parametrize(("field", "value", "error"), [
    ("open", "", "open"), ("open", "True", "open"), ("low", "1_000", "low"),
    ("close", "nan", "close"), ("close", "1e999", "finite"),
    ("volume", "inf", "volume"), ("volume", "unknown", "volume"),
    ("trade_count", "-1", "nonnegative"), ("trade_count", "0.0", "trade_count"),
])
def test_rejects_bad_numbers(tmp_path, field, value, error):
    path = tmp_path / "input.csv"
    row = dict(timestamp="2026-01-05", open="1", high="2", low="1", close="2",
               volume="3", trade_count="")
    row[field] = value
    path.write_text(",".join(row) + "\n" + ",".join(row.values()) + "\n")
    with pytest.raises(ValueError, match=error):
        BarDataset.from_csv(path, symbol="DEMO", interval="1d")


def test_sidecar_rejects_csv_changes_wrong_pair_and_metadata_changes(tmp_path):
    source = BarDataset.from_series(_series())
    sidecar = tmp_path / "demo.json"
    path = source.to_csv(tmp_path / "demo.csv", metadata_path=sidecar)
    original = path.read_bytes()
    with pytest.raises(ValueError, match="symbol"):
        BarDataset.from_csv(path, metadata_path=sidecar, symbol="OTHER")
    with pytest.raises(ValueError, match="interval"):
        BarDataset.from_csv(path, metadata_path=sidecar, interval="1min")
    path.write_bytes(original.replace(b"\r\n", b"\n"))
    with pytest.raises(ValueError, match="CSV SHA-256"):
        BarDataset.from_csv(path, metadata_path=sidecar)
    other = BarDataset.from_series(_series("1min")).to_csv(tmp_path / "other.csv")
    with pytest.raises(ValueError, match="CSV SHA-256"):
        BarDataset.from_csv(other, metadata_path=sidecar)
    path.write_bytes(original)
    doc = json.loads(sidecar.read_text())
    doc["metadata"]["warnings"].append("modified")
    sidecar.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="Dataset SHA-256"):
        BarDataset.from_csv(path, metadata_path=sidecar)


def test_empty_partial_roundtrip_and_distinct_paths(tmp_path):
    series = BarSeries("EMPTY", "1min")
    series.download_complete = False
    source = BarDataset.from_series(series)
    sidecar = tmp_path / "empty.json"
    path = source.to_csv(tmp_path / "empty.csv", metadata_path=sidecar)
    assert path.read_text().splitlines() == [HEADER]
    restored = BarDataset.from_csv(path, metadata_path=sidecar)
    assert restored.fingerprint() == source.fingerprint()
    assert restored.metadata()["download"]["complete"] is False
    with pytest.raises(ValueError, match="separate"):
        source.to_csv(path, metadata_path=path)


def test_staged_writes_preserve_originals_on_write_and_first_replace_failures(tmp_path):
    source = BarDataset.from_series(_series())
    path, sidecar = tmp_path / "demo.csv", tmp_path / "demo.json"
    path.write_text("original CSV")
    sidecar.write_text("original metadata")
    for operation in ("pyibquant.dataset.Path.write_text", "pyibquant.dataset.os.replace"):
        with (
            patch(operation, side_effect=OSError("denied")),
            pytest.raises(OSError, match="denied"),
        ):
            source.to_csv(path, metadata_path=sidecar)
        assert path.read_text() == "original CSV"
        assert sidecar.read_text() == "original metadata"
        assert set(tmp_path.iterdir()) == {path, sidecar}


@pytest.mark.parametrize("csv_exists", [False, True])
def test_sidecar_replace_failure_rolls_back_csv(tmp_path, csv_exists):
    source = BarDataset.from_series(_series())
    path, sidecar = tmp_path / "demo.csv", tmp_path / "demo.json"
    if csv_exists:
        path.write_text("original CSV")
    sidecar.write_text("original metadata")
    replace = os.replace

    def fail_sidecar(staged, target):
        if target == sidecar:
            raise OSError("sidecar denied")
        replace(staged, target)

    with patch("pyibquant.dataset.os.replace", side_effect=fail_sidecar):
        with pytest.raises(OSError, match="sidecar denied"):
            source.to_csv(path, metadata_path=sidecar)
    assert sidecar.read_text() == "original metadata"
    if csv_exists:
        assert path.read_text() == "original CSV"
    assert set(tmp_path.iterdir()) == ({path, sidecar} if csv_exists else {sidecar})


def test_collection_batch_roundtrip_bare_import_and_path_validation(tmp_path):
    source = BarDatasetCollection({
        "daily": BarDataset.from_series(_series()), "intraday": BarDataset.from_series(
            _series("1min")),
    })
    paths = {label: tmp_path / f"{label}.csv" for label in source}
    sidecars = {label: tmp_path / f"{label}.json" for label in source}
    assert source.to_csv(paths, metadata_paths=sidecars) == paths
    restored = BarDatasetCollection.from_csv(paths, metadata_paths=sidecars)
    assert restored.fingerprint() == source.fingerprint()
    mixed = BarDatasetCollection.from_csv(paths, metadata_paths={"intraday": sidecars["intraday"]},
                                          identities={"daily": ("TEST", "1d")})
    assert mixed["daily"].metadata()["symbol"] == "TEST"
    assert mixed["daily"].metadata()["provider"] is None
    assert mixed["intraday"].fingerprint() == source["intraday"].fingerprint()
    with pytest.raises(ValueError, match="labels"):
        source.to_csv({"daily": paths["daily"]})
    with pytest.raises(ValueError, match="separate"):
        source.to_csv(paths, metadata_paths={"daily": paths["intraday"]})
    with pytest.raises(ValueError, match="unknown"):
        BarDatasetCollection.from_csv(paths, identities={"typo": ("TEST", "1d")})
    with pytest.raises(ValueError, match="Each bare CSV"):
        BarDatasetCollection.from_csv(paths)


def test_collection_stages_all_files_and_rolls_back_later_failure(tmp_path):
    dataset = BarDataset.from_series(_series())
    source = BarDatasetCollection({"first": dataset, "second": dataset})
    paths = {label: tmp_path / f"{label}.csv" for label in source}
    sidecars = {label: tmp_path / f"{label}.json" for label in source}
    originals = {paths["first"]: "old first CSV", sidecars["second"]: "old second sidecar"}
    for path, content in originals.items():
        path.write_text(content)

    with (
        patch("pyibquant.dataset.write_bars", side_effect=[None, OSError("staging denied")]),
        patch("pyibquant.dataset.os.replace") as replace_mock,
        pytest.raises(OSError, match="staging denied"),
    ):
        source.to_csv(paths, metadata_paths=sidecars)
    replace_mock.assert_not_called()

    replace = os.replace
    published = []

    def fail_last(staged, target):
        if target == sidecars["second"]:
            raise OSError("last replacement denied")
        replace(staged, target)
        published.append(target)

    with patch("pyibquant.dataset.os.replace", side_effect=fail_last):
        with pytest.raises(OSError, match="last replacement denied"):
            source.to_csv(paths, metadata_paths=sidecars)
    assert published == [paths["first"], sidecars["first"], paths["second"], paths["first"]]
    assert set(tmp_path.iterdir()) == originals.keys()
    assert all(path.read_text() == content for path, content in originals.items())


def test_bare_session_alignment_preserves_existing_matching_rules(tmp_path):
    known = BarDataset.from_series(_series())
    path = known.to_csv(tmp_path / "input.csv")
    bare = BarDataset.from_csv(path, symbol="DEMO", interval="1d")
    assert len(BarDatasetCollection({"a": bare, "b": bare}).align(join="inner").timestamps) == 3
    with pytest.raises(ValueError, match="regular_hours"):
        BarDatasetCollection({"known": known, "bare": bare}).align(join="inner")
