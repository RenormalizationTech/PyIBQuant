"""Thirty-second event study. Run download.py --events first, then this file."""

import numpy as np
import pandas as pd
from inputs import FACTORS, NAMES, TARGET, aligned, study_grid
from inputs import ROOT as STUDY_DIR

ROOT = STUDY_DIR / "events"
HORIZONS = (1, 2, 4, 10, 20)  # 30-second bars


def load():
    panel = aligned("30s").reindex(study_grid(30))
    data = pd.DataFrame({s: panel[f"{s}:MIDPOINT"] for s in NAMES + FACTORS})
    data["bid"], data["ask"] = panel[f"{TARGET}:BID"], panel[f"{TARGET}:ASK"]
    data["BRK"] = (data.bid + data.ask) / 2
    if data.isna().any().any() or (data.ask < data.bid).any():
        raise ValueError("Missing or crossed quote in the 30-second study grid")
    return data


def residuals(returns, factors, train):
    """Fit each stock independently, sharing the same training design matrix."""
    stocks = returns[NAMES + ["BRK"]]
    if not factors:
        return stocks
    x = returns[factors].assign(intercept=1).to_numpy()
    beta = np.linalg.lstsq(x[train], stocks.to_numpy()[train], rcond=None)[0]
    return stocks - x @ beta


def selected(z, threshold):
    """First shock of either sign wins. Require ten minutes left in this session."""
    kept = []
    for i in np.flatnonzero(np.abs(z) >= threshold):
        if i + 20 < len(z) and (not kept or i - kept[-1] > 20):
            kept.append(int(i))
    return kept


def responses(data, residual, z, threshold):
    records = []
    for _, scores in z.groupby(z.index.normalize()):
        brk = residual.loc[scores.index].to_numpy()
        quotes = data.loc[scores.index]
        for i in selected(scores.to_numpy(), threshold):
            entry, exit_ = quotes.iloc[i + 1], quotes.iloc[i + 10]
            direction = 1 if scores.iloc[i] > 0 else -1
            pnl = (exit_.bid - entry.ask if direction == 1 else entry.bid - exit_.ask)
            records.append(dict(
                time=scores.index[i], z=scores.iloc[i], same=brk[i],
                sign="positive" if direction == 1 else "negative",
                delayed_mid=direction * 1e4 * (exit_.BRK / entry.BRK - 1),
                after_spread=1e4 * pnl / (entry.ask if direction == 1 else entry.bid),
                **{f"{30*h}s": brk[i+1:i+h+1].sum() for h in HORIZONS},
            ))
    return pd.DataFrame(records)


def summarize(events, days, draws):
    groups = events.groupby(events.time.dt.normalize())
    daily = groups[["after_spread", "30s"]].sum().assign(n=groups.size())
    totals = daily.reindex(days, fill_value=0).to_numpy()[draws].sum(axis=1)
    active = totals[totals[:, 2] > 0]
    lo, hi = np.quantile(active[:, :2] / active[:, 2:], [.025, .975], axis=0)
    means = events.drop(columns=["z"]).mean(numeric_only=True)
    return dict(n=len(events), days=len(daily), low=lo[0], high=hi[0],
                response_low=lo[1], response_high=hi[1], **means)


def analyze(data):
    # First bar of each day has no return. No price or lag crosses a session.
    changes = np.log(data).groupby(data.index.normalize()).diff().dropna() * 1e4
    days = changes.index.normalize().unique()
    train = changes.index < days[40]
    n = len(days[40:])
    draws = np.random.default_rng(42).integers(n, size=(5000, n))
    tables, lags, summary = [], [], []
    for k, model in enumerate("ABCD"):
        r = residuals(changes, FACTORS[:k], train)
        test = r.loc[~train]
        grouped = test.BRK.groupby(test.index.normalize())
        for ticker in NAMES:
            calibration = r.loc[train, ticker]
            z = (test[ticker] - calibration.mean()) / calibration.std()
            for lag in range(-20, 21):
                corr = test[ticker].corr(grouped.shift(-lag))
                lags.append(dict(model=model, ticker=ticker, seconds=30*lag, corr=corr))
            for threshold in (2, 3):
                key = dict(model=model, ticker=ticker, threshold=threshold)
                events = responses(data, test.BRK, z, threshold)
                if events.empty:
                    continue
                tables.append(events.assign(**key))
                for sign, subset in events.groupby("sign"):
                    summary.append(dict(**key, sign=sign, **summarize(subset, days[40:], draws)))
    if not tables:
        raise ValueError("No eligible shocks in the evaluation period")
    return pd.DataFrame(summary), pd.DataFrame(lags), pd.concat(tables, ignore_index=True)


def main():
    summary, lags, events = analyze(load())
    for name, df in (("summary", summary), ("lags", lags), ("events", events)):
        df.to_csv(ROOT / f"{name}.csv", index=False)
    print(summary.query('model == "D" and threshold == 3').round(3).to_string(index=False))
    from event_report import write_report
    write_report(summary, lags, ROOT / "report.html")


if __name__ == "__main__":
    main()
