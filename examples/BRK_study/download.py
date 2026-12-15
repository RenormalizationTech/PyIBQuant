"""Freeze historical PyIBQuant datasets. Use --events for the 30-second study."""

import argparse

from inputs import ENDS, requests, source_path

from pyibquant import BarDataset, Market


def download(market, interval):
    for symbol, kind in requests(interval):
        for end in ENDS:
            path = source_path(interval, symbol, kind, end)
            if path.exists():
                BarDataset.load(path)  # Verify the saved digest before reusing it.
                continue
            bars = market.bars(symbol.replace(".", " "), interval=interval, data_type=kind,
                               duration="1 M", end=end)
            data = BarDataset.from_series(bars)
            if not len(data):
                raise ValueError(f"Empty response for {path.name}")
            data.save(path)
            print(path.name, len(data), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--events", action="store_true")
    args = parser.parse_args()
    with Market.ibkr(client_id=494 if args.events else 493, timeout=90, reconnect=False) as market:
        download(market, "30s" if args.events else "1min")


if __name__ == "__main__":
    main()
