"""Compare co-movement and hypothetical two-sided basket convergence offline."""

import numpy as np
import pandas as pd
from events import load as load_events
from study import HOLDINGS, ROOT, TARGET, basket_weights, market, moves


def correlations():
    prices = load_events()[["BRK", "SPY", "AAPL"]]
    for bars in (1, 2, 10):
        r = np.log(prices).groupby(prices.index.normalize()).diff(bars).dropna()
        test = r.loc[r.index.normalize().unique()[40]:]
        c = test.corr()
        spy, apple, shared = c.BRK.SPY, c.BRK.AAPL, c.SPY.AAPL
        extra = (apple - shared * spy)**2 / (1 - shared**2)
        print(f"{30*bars}s: SPY {spy:.4f}, AAPL {apple:.4f}, "
              f"SPY R² {spy**2:.2%}, extra R² from AAPL {extra:.2%}")


def convergence():
    mid, spreads, _ = market()
    brk_spread = spreads[TARGET]
    spread = spreads[list(HOLDINGS)]
    f = moves(mid, 5)
    gap = f.brk - f.basket
    cutoff = mid.index.normalize().unique()[40]
    train = gap[gap.index < cutoff]
    z = (gap - train.mean()) / train.std()
    rows = []
    for day, scores in z.loc[cutoff:].groupby(z.loc[cutoff:].index.normalize()):
        weights = basket_weights(day.date().isoformat() >= "2026-11-17")
        free = 0
        for i in np.flatnonzero(scores.abs() >= 2):
            if i < free or i + 6 >= len(scores):
                continue
            free = i + 6
            a, b = scores.index[i+1], scores.index[i+6]
            side = -np.sign(scores.iloc[i])
            delta = mid.loc[b] - mid.loc[a]
            scale = 1e4 / mid.at[a, TARGET]
            gross = side * (delta[TARGET] - delta[weights.index] @ weights)
            cost = (brk_spread[a] + brk_spread[b] + (spread.loc[a] + spread.loc[b]) @ weights) / 2
            rows.append(dict(time=scores.index[i], side="long" if side > 0 else "short",
                             gross_bp=gross*scale, spread_bp=cost*scale, net_bp=(gross-cost)*scale))
    trades = pd.DataFrame(rows)
    trades.to_csv(ROOT / "convergence.csv", index=False)
    print(trades.groupby("side").net_bp.size(), trades.groupby("side").mean(numeric_only=True))
    print(trades.mean(numeric_only=True))


if __name__ == "__main__":
    correlations()
    convergence()
