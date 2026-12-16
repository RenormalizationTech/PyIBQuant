"""Run python examples/csv_roundtrip.py to try CSV exchange without a broker."""

from pathlib import Path
from tempfile import TemporaryDirectory

from pyibquant import BarDataset, BarDatasetCollection


def main() -> None:
    with TemporaryDirectory() as directory:
        root = Path(directory)
        # Stand in for two files supplied by an external data source.
        header = "timestamp,open,high,low,close,volume,trade_count\n"
        first = root / "AAA.csv"
        second = root / "BBB.csv"
        first.write_text(header + "2026-01-05,10,13,9,12,500,42\n", encoding="utf-8")
        second.write_text(header + "2026-01-05,20,23,19,22,,\n", encoding="utf-8")

        # A plain CSV needs an explicit identity. Missing volume stays unknown.
        dataset = BarDataset.from_csv(first, symbol="AAA", interval="1d")
        print("AAA trade count", dataset.snapshot()[0].trade_count)
        inputs = BarDatasetCollection.from_csv(
            {"AAA": first, "BBB": second},
            identities={"AAA": ("AAA", "1d"), "BBB": ("BBB", "1d")},
        )
        assert inputs["BBB"].snapshot()[0].volume is None
        print("Daily closes", inputs.align(field="close", join="inner").to_records())

        # Preserve the import metadata, including the source file digests.
        # A plain CSV's original broker and download completeness remain unknown.
        paths = {name: root / "export" / f"{name}.csv" for name in inputs}
        metadata = {name: path.with_suffix(".csv.json") for name, path in paths.items()}
        inputs.to_csv(paths, metadata_paths=metadata)
        restored = BarDatasetCollection.from_csv(paths, metadata_paths=metadata)
        assert restored.fingerprint() == inputs.fingerprint()
        print("Verified both datasets and their metadata.")

        # Edit only the temporary export, then try loading its original metadata.
        exported = paths["AAA"]
        exported.write_bytes(exported.read_bytes().replace(b",12,", b",11,"))
        try:
            BarDataset.from_csv(exported, metadata_path=metadata["AAA"])
        except ValueError as error:
            print("Edited CSV rejected", error)
        else:
            raise AssertionError("Expected a checksum failure after changing the close")


if __name__ == "__main__":
    main()
