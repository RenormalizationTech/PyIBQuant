"""Does a large five-minute BRK.B gap close? Use saved one-minute midpoints."""

import numpy as np
import pandas as pd
from study import ROOT, TARGET, market, moves, shift

WINDOW = 30
MINUTES = (1, 2, 5, 10, 15, 20, 30)


def first_hit(progress, fraction):
    hits = np.flatnonzero(progress >= fraction)
    return int(hits[0]) if hits.size else np.nan


def paths(mid, spacing=6):
    five = moves(mid, 5)
    gap = five.brk - five.basket
    cutoff = mid.index.normalize().unique()[40]
    train = gap[gap.index < cutoff]
    z = (gap - train.mean()) / train.std()
    # Accumulate the dollar changes in disclosed holdings per equivalent B share.
    increments = moves(mid, 1).basket * shift(mid[TARGET], 1) / 1e4
    basket = increments.groupby(mid.index.normalize()).cumsum().fillna(0)
    records = []
    for day, prices in mid.loc[cutoff:, TARGET].groupby(lambda t: t.normalize()):
        b = basket.loc[prices.index].to_numpy()
        p = prices.to_numpy()
        free = 0
        for i in np.flatnonzero(z.loc[prices.index].abs() >= 2):
            if i < free or i + WINDOW >= len(p):
                continue
            free = i + spacing
            # Keep the original pre-shock anchor even after the shock rolls out.
            initial = (p[i] - p[i-5]) - (b[i] - b[i-5])
            scale = np.sign(initial) * 1e4 / p[i-5]
            path = slice(i, i + WINDOW + 1)
            stock_part = (p[i] - p[path]) * scale
            basket_part = (b[path] - b[i]) * scale
            closure = stock_part + basket_part
            progress = closure / (initial * scale)
            records.append(dict(
                day=day, stamp=prices.index[i], side="high" if initial > 0 else "low",
                gap_bp=initial * scale, half=first_hit(progress, .5),
                full=first_hit(progress, 1), reverse_half=first_hit(-progress, .5),
                reverse_full=first_hit(-progress, 1),
                **{f"close_{h}": closure[h] for h in MINUTES},
                **{f"stock_{h}": stock_part[h] for h in MINUTES},
            ))
    return pd.DataFrame(records)


def summarize(events, days):
    rows = []
    draws = np.random.default_rng(42).integers(len(days), size=(5000, len(days)))
    for h in MINUTES:
        change = events[f"close_{h}"]
        stock = events[f"stock_{h}"]
        half, full = events.half <= h, events.full <= h
        opposite = events.reverse_full <= h
        # Compare the true closing direction with its mirror on the identical path.
        stats = pd.DataFrame(dict(bp=change, excess=100*(full*1 - opposite*1), n=1))
        daily = stats.groupby(events.day).sum().reindex(days, fill_value=0)
        totals = daily.to_numpy()[draws].sum(axis=1)
        active = totals[totals[:, 2] > 0]
        lo, hi = np.quantile(active[:, :2] / active[:, 2:], [.025, .975], axis=0)
        rows.append(dict(minutes=h, close_bp=change.mean(), low=lo[0], high=hi[0],
                         brk_bp=stock.mean(), basket_bp=(change-stock).mean(),
                         half_pct=100*half.mean(), full_pct=100*full.mean(),
                         opposite_pct=100*opposite.mean(), diff_low=lo[1], diff_high=hi[1]))
    return pd.DataFrame(rows)


def main():
    mid, _, _ = market()
    days = mid.index.normalize().unique()[40:]
    events = paths(mid)
    events.to_csv(ROOT / "reversion_events.csv", index=False)
    result = summarize(events, days)
    result.to_csv(ROOT / "reversion.csv", index=False)
    print(result.round(2).to_string(index=False))
    for label, frame in [("all", events), *events.groupby("side"), ("spaced", paths(mid, 31))]:
        print(label, len(frame), "days", frame.day.nunique())
        print(frame[["gap_bp", "half", "full", "reverse_half", "reverse_full",
                     "close_5", "close_30"]].agg(["count", "mean", "median"]).round(2).to_string())


if __name__ == "__main__":
    main()
