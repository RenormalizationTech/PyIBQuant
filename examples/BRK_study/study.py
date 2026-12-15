"""Run from the repo root after download.py. All moves are in BRK.B basis points."""

import numpy as np
import pandas as pd
from inputs import HOLDINGS, ROOT, TARGET, aligned, study_grid

HORIZONS = (1, 5, 15, 30, 60)


def market():
    data = aligned("1min").reindex(study_grid(60))
    if data.isna().any().any():
        raise ValueError("Missing quote, trade, volume or trade count in study grid")
    prices, spreads, liquidity = {}, {}, {}
    for symbol in [TARGET, *HOLDINGS, "SPY"]:
        bid, ask = data[f"{symbol}:BID"], data[f"{symbol}:ASK"]
        if (ask < bid).any():
            raise ValueError(f"Crossed quotes for {symbol}")
        mid = prices[symbol] = (bid + ask) / 2
        spreads[symbol] = ask - bid
        liquidity[symbol] = [
            (1e4 * spreads[symbol] / mid).median(),
            data[f"{symbol}:trade_count"].median(),
            (data[f"{symbol}:TRADES"] * data[f"{symbol}:volume"]).median(),
        ]
    table = pd.DataFrame.from_dict(liquidity, orient="index",
                                   columns=["spread_bp", "trades_min", "usd_min"])
    return pd.DataFrame(prices), pd.DataFrame(spreads), table


def shift(values, periods):
    return values.groupby(values.index.normalize()).shift(periods)


def basket_weights(september_filing):
    """Shares of each holding per equivalent Class B share."""
    holdings = pd.Series(HOLDINGS)
    shares = 501_101 * 1500 + 1_395_887_484
    if september_filing:
        holdings["BAC"] = 455_860_908
        shares = 481_584 * 1500 + 1_405_974_025
    return holdings / shares


def moves(mid, minutes):
    old = shift(mid, minutes)
    changes = mid - old
    # First session after the November 16 filing. Both Alphabet classes are held.
    newer = mid.index.strftime("%Y-%m-%d") >= "2026-11-17"
    holdings = changes[list(HOLDINGS)]
    basket = np.where(newer, holdings @ basket_weights(True), holdings @ basket_weights(False))
    return pd.DataFrame({"brk": 1e4 * changes[TARGET] / old[TARGET],
                         "basket": 1e4 * basket / old[TARGET],
                         "spy": 1e4 * changes.SPY / old.SPY})


def separate_events(eligible):
    selected = []
    for stamp in eligible.index:
        if not selected or stamp - selected[-1] >= pd.Timedelta(minutes=6):
            selected.append(stamp)
    return eligible.loc[selected, ["brk", "basket", "z", "5m", "late", "net"]]


def analyze(mid, spread):
    cutoff = mid.index.normalize().unique()[40]
    f = moves(mid, 5)
    f["gap"] = f.brk - f.basket
    train = f.loc[f.index < cutoff, "gap"]
    f["z"] = (f.gap - train.mean()) / train.std()
    entry = shift(mid[TARGET], -1)
    for h in HORIZONS:
        f[f"{h}m"] = 1e4 * (shift(mid[TARGET], -1-h) / entry - 1)
    f["late"] = 1e4 * (shift(mid[TARGET], -7) / shift(mid[TARGET], -2) - 1)
    f["net"] = 1e4 * (shift(mid[TARGET] - spread / 2, -6) /
                       shift(mid[TARGET] + spread / 2, -1) - 1)
    test = f.loc[cutoff:].copy()
    one = moves(mid, 1).loc[cutoff:]
    lags = pd.DataFrame({"corr": {k: one.basket.corr(shift(one.brk, -k))
                                   for k in range(-10, 11)}})
    groups = pd.cut(test.z, [-np.inf, -2, -1, 1, 2, np.inf], right=False,
                    labels=["< -2", "-2 to -1", "-1 to 1", "1 to 2", ">= 2"])
    # Keep the same signal minutes across all horizons.
    grouped = test.dropna(subset=["60m"]).groupby(groups, observed=False)
    outcomes = grouped[[f"{h}m" for h in HORIZONS]].mean()
    outcomes["n"] = grouped["5m"].count()
    print("First, holdout, last:", mid.index[0], cutoff, mid.index[-1])
    print("Gap calibration mean, sd:", train.mean(), train.std())
    print("Holdout 5m move SD:", test[["brk", "basket", "gap"]].std().round(3))
    print("Holdout correlations:", lags.T.round(4).to_string())
    print(outcomes.round(3))
    # Same rows for both regressions. Compare incremental predictive power.
    sample = f.dropna(subset=["brk", "spy", "basket", "5m"])
    before = sample.index < cutoff
    y = sample["5m"].to_numpy()
    for features in (["brk", "spy"], ["brk", "spy", "basket"]):
        x = sample[features].assign(const=1).to_numpy()
        beta = np.linalg.lstsq(x[before], y[before], rcond=None)[0]
        error = y[~before] - x[~before] @ beta
        print(features, "holdout RMSE (bp)", np.mean(error**2)**0.5)
    # Fixed five-minute hold after a one-minute delay. No concurrent trades.
    time_left = test.groupby(test.index.normalize()).cumcount(ascending=False)
    eligible = test[(test.z < -2) & (time_left >= 6)]
    events = separate_events(eligible)
    # Exploratory check chosen after the main test. No independent holdout.
    threshold = f.loc[f.index < cutoff, "basket"].quantile(.95)
    rising = separate_events(test[(test.basket >= threshold) & (test.gap < 0)
                                  & (time_left >= 6)])
    print("Rising basket cutoff (bp):", threshold, "events:", len(rising))
    print(rising[["brk", "basket", "5m", "net"]].mean())
    rising.to_csv(ROOT / "rising.csv")
    print("Signal days:", events.index.normalize().nunique())
    # Resample whole holdout days so clustered signals stay together.
    days = test.index.normalize().unique()
    draws = np.random.default_rng(42).integers(len(days), size=(5000, len(days)))
    for col in ("5m", "net"):
        daily = events[col].groupby(events.index.normalize()).agg(["sum", "count"])
        daily = daily.reindex(days, fill_value=0)
        totals = daily.to_numpy()[draws].sum(axis=1)
        active = totals[totals[:, 1] > 0]
        if len(active):
            interval = np.quantile(active[:, 0] / active[:, 1], [.025, .975])
            print(col, "day bootstrap 95% interval:", interval.round(3))
    print("Non-overlapping long events:", events.describe().round(3))
    return test, lags, outcomes, events


def main():
    mid, spread, liquidity = market()
    print(liquidity.round(2))
    frame, lags, outcomes, events = analyze(mid, spread[TARGET])
    for name, table in zip(("frame", "liquidity", "lags", "outcomes", "events"),
                           (frame, liquidity, lags, outcomes, events), strict=True):
        table.to_csv(ROOT / f"{name}.csv")
    from report import write_report
    write_report(frame, liquidity, lags, outcomes, ROOT / "report.html", events=events)


if __name__ == "__main__":
    main()
