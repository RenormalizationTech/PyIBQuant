# BRK.B liquidity and delayed response

**BRK.B traded less frequently than Apple, Alphabet or Coca-Cola. The
five-minute catch-up tests did not cover the estimated spread.**

[Method, sources and reproduction](README.md) · [Analysis](study.py)

## Sample

IBKR historical bars from September 21 through December 15, 2026. The design
uses 40 full sessions for calibration and 20 for evaluation starting November 16.
It excludes November 27 (short session). All twelve symbols had complete trade
and uncrossed or locked quote pairs across 21,600 retained minutes per symbol.
One basis point (bp) is 0.01%.

## Liquidity

Medians across retained minutes, calculated separately for each metric.

| Symbol | Spread (bp) | Trades/min | Approx. USD/min |
| --- | ---: | ---: | ---: |
| BRK.B | 2.81 | 43 | 1.99M |
| AAPL | 1.14 | 392 | 12.59M |
| GOOGL | 1.37 | 301 | 9.18M |
| GOOG | 1.77 | 196 | 5.97M |
| KO | 1.07 | 83 | 1.28M |

BRK.B traded more dollars per minute than KO despite fewer trades and wider
spreads. Market depth and quote update speed remain unmeasured.

## Does the basket move first?

On the holdout, one-minute correlation was **0.471** in the same minute,
**0.016** with the holdings leading by one minute and **−0.002** at two minutes.
Adding the basket to a BRK.B and SPY forecast barely changed five-minute
prediction error (8.3056 to 8.3042 bp RMSE). Five-minute BRK.B moves had
8.61 bp standard deviation versus 1.90 bp for the physical basket. Much of
the gap therefore reflects movement in Berkshire itself.

## Could a delayed purchase capture a rebound?

Both tests buy only BRK.B after waiting one minute and hold five minutes.
Within each test the events do not overlap. A spread estimate uses ask at
entry and bid at exit. All values below are means in bp per event.

| Signal | Events | Prior BRK.B | Prior basket | Forward midpoint | After spread |
| --- | ---: | ---: | ---: | ---: | ---: |
| Gap z below −2 | 83 | −20.82 | −1.84 | −1.21 | −5.54 |
| Strong rising basket, BRK.B behind | 93 | −3.30 | +2.99 | +0.44 | −3.38 |

The first rule mainly bought BRK.B after sharp declines. Its day-bootstrap
95% interval was −3.31 to +0.72 bp at midpoint and −7.51 to −3.61 bp after
spreads. A two-minute delay returned −1.11 bp at midpoint on 82 eligible events.

The second rule was added after seeing the first result. It requires a basket
move at or above its calibration 95th percentile (+2.135 bp) and a negative gap.
This is exploratory evidence from the same dates. It needs fresh data for
confirmation. The two rows are separate experiments and can share events.

The interactive report also shows overlapping conditional observations by gap
bucket. Those counts differ from the spaced events above. The spread proxy
uses separate minute closes and omits fees, slippage and fill uncertainty.
No real or paper orders were submitted. This sample cannot resolve a lag
lasting less than a minute. A follow-up would need timestamped bid/ask updates
and a new evaluation period.

## Hedged comparison

[convergence.py](convergence.py) compares BRK.B with Apple and SPY on the
same evaluation dates. Contemporaneous 30-second correlations were 0.299
and 0.285 respectively. Together they explained 10.26% of sample variation.

For 155 signals with an absolute gap z-score of at least two, take opposite
positions in BRK.B and its disclosed basket. Enter after one minute and
hold five minutes. The average result per BRK.B dollar was −0.92 bp at
midpoints and −6.09 bp after estimated spreads on both legs. This assumes
fractional hedge quantities and excludes fees, borrowing and slippage.
The [recovery study](REVERSION.md) instead tracks the gap for 30 minutes
without simulating trades.
