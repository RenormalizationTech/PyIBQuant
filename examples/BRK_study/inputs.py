"""Frozen monthly PyIBQuant inputs shared by the Berkshire examples."""

from datetime import UTC, datetime
from pathlib import Path

ROOT = Path("charts/BRK_study")
ENDS = [datetime(2026, m, 15, 22, tzinfo=UTC) for m in (10, 11, 12)]
TARGET = "BRK.B"
HOLDINGS = {
    "AAPL": 227_917_808, "AXP": 151_610_700, "KO": 400_000_000, "GOOGL": 78_791_167,
    "BAC": 483_394_015, "CVX": 84_375_856, "OXY": 264_941_431, "CB": 34_249_183,
    "MCO": 24_669_778, "GOOG": 27_188_433,
}
NAMES = ["AAPL", "GOOGL", "GOOG"]
FACTORS = ["SPY", "TLT", "SHY"]


def requests(interval):
    if interval == "30s":
        return [(s, "MIDPOINT") for s in NAMES + FACTORS] + [(TARGET, "BID"), (TARGET, "ASK")]
    return [(s, kind) for s in [TARGET, *HOLDINGS, "SPY"] for kind in ("TRADES", "BID", "ASK")]


def source_path(interval, symbol, kind, end):
    return ROOT / "datasets" / interval / f"{symbol}-{kind}-{end:%Y%m%d}.json"


def aligned(interval):
    """Verify identity and exact timestamps before handing the panel to pandas."""
    import pandas as pd

    from pyibquant import BarDataset, BarDatasetCollection

    ids, months = {}, []
    for end in ENDS:
        sources = {}
        for symbol, kind in requests(interval):
            path = source_path(interval, symbol, kind, end)
            data = BarDataset.load(path)
            meta = data.metadata()
            contract = meta["instrument_id"]
            if (not contract or ids.setdefault(symbol, contract) != contract
                    or meta["symbol"] != symbol.replace(".", " ")
                    or meta["data_type"] != kind or meta["interval"] != interval
                    or meta["provider"] != "IBKR" or meta["currency"] != "USD"
                    or not meta["regular_hours"] or meta["query"]["end"] != end.isoformat()
                    or meta["query"]["duration"] != "1 M"):
                raise ValueError(f"Unexpected source: {path}")
            sources[f"{symbol}:{kind}"] = data

        panel = BarDatasetCollection(sources).align(join="outer").to_dataframe()
        if interval == "1min":
            trades = BarDatasetCollection({s: sources[f"{s}:TRADES"] for s in ids})
            for field in ("volume", "trade_count"):
                values = trades.align(field=field, join="outer").to_dataframe()
                panel = panel.join(values.add_suffix(f":{field}"))
        months.append(panel)

    # The monthly requests can overlap. Only collapse identical observations.
    frame = pd.concat(months).sort_index()
    overlap = frame.loc[frame.index.duplicated(keep=False)]
    if (overlap.groupby(level=0).nunique(dropna=False) > 1).any().any():
        raise ValueError("Conflicting historical bars across monthly windows")
    frame = frame.loc[~frame.index.duplicated()].tz_convert("America/New_York")
    price_cols = frame.filter(regex=":(BID|ASK|MIDPOINT|TRADES)$")
    if (price_cols <= 0).any().any():
        raise ValueError("Nonpositive historical price")
    return frame


def study_grid(seconds):
    """Fixed full sessions, omitting the holiday and early close."""
    import pandas as pd

    dates = pd.bdate_range("2026-09-21", "2026-12-15", tz="America/New_York",
                           freq="C", holidays=["2026-11-26", "2026-11-27"])
    return pd.DatetimeIndex([d + pd.Timedelta(seconds=s) for d in dates
                             for s in range(35100, 56700, seconds)])
