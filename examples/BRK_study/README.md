# Berkshire Hathaway research with PyIBQuant

**December 15, 2026.** BRK.B traded less frequently than Apple and Alphabet.
The 60-session sample did not establish reliable reversion to the holdings basket.
We stopped at measuring gap recovery. Passive fills, adverse selection and
inventory management remain untested.

| Question | Example | Findings |
| --- | --- | --- |
| What remains after subtracting selected assets? | [fundamental.py](fundamental.py) | Two historical snapshots, no TWS needed |
| Do the holdings lead BRK.B? | [study.py](study.py) | [One-minute liquidity and lag results](RESULTS.md) |
| What happens after an exceptional move? | [events.py](events.py) | [30-second Apple and Alphabet shocks](EVENTS.md) |
| Does hedging the basket help? | [convergence.py](convergence.py) | [Correlation and hedged returns](RESULTS.md#hedged-comparison) |
| How quickly do gaps close? | [reversion.py](reversion.py) | [Recovery times](REVERSION.md) |

## How the example uses PyIBQuant

[download.py](download.py) uses `Market.ibkr()` and `Market.bars()` for three
monthly windows ending at 22:00 UTC on October 15, November 15 and December 15.
`BarDataset.from_series()` freezes prices, activity and source metadata.
[inputs.py](inputs.py) reloads the files, checks contract identities and calls
`BarDatasetCollection.align(join="outer")` before converting aligned data to
pandas. The scripts reject conflicting overlaps and incomplete study grids.

The valuation snapshot uses published figures. The study-specific calculations
use NumPy and pandas. Hypothetical short positions and spread estimates are
research calculations outside the long-only simulator. No example sends orders.

## Theory

Over five minutes, treat shares held as fixed. A dollar move in Apple changes
the gross value of Berkshire's disclosed position by the number of Apple shares
held. Divide by equivalent Class B shares to get dollars per BRK.B. Sum over the
ten largest reported positions, including both Alphabet classes.

    basket = sum(shares held × price change) / (1,500 × Class A shares + Class B shares)
    gap in bp = 10,000 × (BRK.B price change − basket) / starting BRK.B price

A negative gap means Berkshire underperformed that mechanical estimate.
The hypothesis is that BRK.B then rises. A gap can also close through a reversal
in the basket. Measure BRK.B's own forward return to distinguish those cases.
Operating businesses, taxes, cash, rates, other holdings and correlated market
moves can all affect the gap. A large gap alone says little about fair value.

## First experiment

1. Use the last 60 full regular sessions through December 15, 2026. Drop the
   opening and closing 15 minutes. Compare median quoted spreads, reported
   trade counts and estimated dollar volume per minute (close × volume in shares).
2. Align separate IBKR BID and ASK bar closes by New York minute. Average the two
   for a midpoint proxy. Exclude crossed or missing pairs and never carry
   prices across gaps. Bar timestamps label the start of the minute.
3. Estimate the five-minute gap mean and standard deviation on the first 40
   days. Freeze them to standardize gaps on the last 20. Check correlations
   at leads and lags of one to ten minutes using one-minute changes.
4. Wait one minute after each signal, then measure BRK.B midpoint returns at
   1, 5, 15, 30 and 60 minutes. The bucket table uses only signals with all five horizons available.
   Windows may overlap. No overnight returns.
5. For a separate long-only illustration, take the first z below −2 when flat,
   enter one minute later and exit after five minutes. Compare midpoint results
   with paying the displayed ask and selling at the bid. No commissions,
   market impact or guaranteed fills. Resample 20 whole days 5,000 times to
   estimate uncertainty in the average event return.
6. Fit two linear forecasts on the first 40 days for the delayed five-minute
   BRK.B return. Compare holdout errors using trailing BRK.B and SPY moves
   alone and then adding the basket. Require improvement and positive returns
   after costs before pursuing a trading strategy.

## Inputs and timing

- Use the [June holdings](https://the13f.com/filings/0001067983/2026-06-30/)
  and [June share counts](https://www.sec.gov/Archives/edgar/data/1067983/000119312526341032/brka-20260630.htm)
  through November 16. Switch to the [September holdings](https://the13f.com/filings/0001067983/2026-09-30/)
  and [September share counts](https://www.sec.gov/Archives/edgar/data/1067983/000119312526452412/brka-20260930.htm)
  on November 17, the session after the November 16 disclosure. Of these ten
  positions only BAC's reported quantity changed. The denominator also changed.
- The 13F manager totals approximate economic exposure. Actual holdings may
  have changed before disclosure. The basket is neither comprehensive nor
  scaled up to equal Berkshire's market cap.
- Historical bar closes can be asynchronous. They cannot establish queue
  position, subsecond price discovery or available size at the quoted spread.

## Reproduce

Run from the repository root. The valuation example needs only Python 3.11+.

```sh
python examples/BRK_study/fundamental.py
python -m pip install -e '.[pandas]'
```

For historical downloads install the official TWS Python SDK as described
in the [quick start](../../docs/QUICKSTART.md). Open TWS on port 7497 with
US historical data permissions and volume in shares. The 30-second requests
are paced and take several minutes.

```sh
python examples/BRK_study/download.py
python examples/BRK_study/download.py --events
```

All remaining commands run offline. The first two use one-minute data,
the third uses 30-second data and the fourth needs both.

```sh
python examples/BRK_study/study.py
python examples/BRK_study/reversion.py
python examples/BRK_study/events.py
python examples/BRK_study/convergence.py
```

Open `charts/BRK_study/report.html` or `charts/BRK_study/events/report.html`
in a browser. Frozen JSON inputs under `charts/BRK_study/datasets/`, CSV
outputs and HTML reports stay local. The downloader reuses saved datasets
after verifying their integrity. Older raw CSV downloads are no longer used.
