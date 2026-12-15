# Does BRK.B respond after an exceptional Apple or Alphabet move?

**No consistent delayed response covered the spread.** In the 20 evaluation
sessions, all 48 combinations of model, stock, threshold and direction had
negative average directional returns after estimated spreads. Different
combinations often use the same observations. These are exploratory comparisons.

## Exceptional moves

Below, a shock exceeds three calibration standard deviations in the indicated
direction after removing SPY, TLT and SHY (model D). Returns are in basis points
(1 bp = 0.01%). The first three return columns measure BRK.B after removing the
same factors. The last two measure a separate, unhedged directional position.

| Shock | Events | Same 30 s | Next 30 s | Next 5 min | Delayed midpoint | After spread |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| AAPL up | 29 | +2.02 | −1.11 | −1.15 | +0.29 | −4.43 |
| AAPL down | 38 | −0.89 | −0.58 | −0.26 | −0.67 | −5.51 |
| GOOGL up | 65 | −1.11 | −0.69 | +0.18 | +0.95 | −3.69 |
| GOOGL down | 59 | +0.98 | −0.15 | −1.90 | +1.36 | −3.06 |
| GOOG up | 64 | −1.17 | −0.60 | −0.01 | +0.72 | −4.05 |
| GOOG down | 58 | +1.00 | −0.56 | −2.94 | +2.02 | −2.24 |

The Apple response after a positive shock looks like a partial reversal.
The next 30 seconds averaged −1.11 bp, but the 95% day-bootstrap interval
was −2.37 to +0.49 bp. A reversal remains uncertain. For positive GOOGL
shocks the interval was −1.31 to −0.07 bp. That isolated result warrants
caution given multiple comparisons and two closely related Alphabet classes.

## Does the choice of controls matter?

Correlation between **all** 30-second stock returns and BRK.B one bar later,
using each model's residuals on the evaluation dates:

| Model | Controls | AAPL | GOOGL | GOOG |
| --- | --- | ---: | ---: | ---: |
| A | None | +0.0476 | +0.0243 | +0.0236 |
| B | SPY | +0.0240 | −0.0129 | −0.0139 |
| C | SPY, TLT | +0.0236 | −0.0120 | −0.0131 |
| D | SPY, TLT, SHY | +0.0231 | −0.0121 | −0.0133 |

SPY accounts for much of the apparent lead. Adding the Treasury ETFs
changed these correlations little. SHY had an unchanged midpoint in 96.7%
of intraday intervals over all 60 days. This limits what the experiment can
say about interest rates. SPY itself contains the stocks being studied.
Residuals can still include industry news, measurement noise and common shocks.

## Method and limits

- IBKR historical data, September 21–December 15, 2026. Use the same 60 full
  sessions as the [basket study](README.md), excluding the first and last
  15 minutes. The 43,200 observations per instrument are bar closes.
  Retain only within-day log returns. The first 40 sessions fit the model.
  The final 20 begin November 16. These dates were already explored in the
  basket study, so fresh dates are needed for independent confirmation.
- Fit each stock including BRK.B separately by ordinary least squares with
  intercept for models B–D. Freeze coefficients and standardize using the
  training residual mean and standard deviation. Model A uses raw returns.
- Independently for each symbol, model and threshold (2σ or 3σ), keep the
  first qualifying bar of either sign and skip the next 20 bars. Require
  ten minutes left in the daily grid. Thresholds are inclusive and samples
  overlap across specifications. A 3σ event may be suppressed in the 2σ run.
- Measure cumulative subsequent BRK.B residual returns through 30, 60, 120,
  300 and 600 seconds. Same-bar returns are separate. Future factor returns
  enter only the response measurement. The output timestamps label bar starts,
  so a 10:00:00 shock is first observable at 10:00:30.
- For the spread test, enter 30 seconds after the shock closes and exit
  300 seconds after it closes (270 seconds held). Buy on positive shocks.
  For negative shocks model a hypothetical short. Cross the spread on both
  legs using separate IBKR BID and ASK closes. These quotes may be asynchronous.
  Exclude fees, slippage, borrow costs and fill risk. No orders are sent.
- Resample whole evaluation days 5,000 times and take percentile intervals
  for the event mean. These intervals are pointwise and do not adjust for
  multiple comparisons. The two Alphabet tickers are not independent evidence.

## Reproduce

Use the [same environment and TWS setup](README.md#reproduce) as the first study.

```sh
python examples/BRK_study/download.py --events
python examples/BRK_study/events.py
open charts/BRK_study/events/report.html
```

The second command runs offline. The report compares both thresholds and signs.
The same directory contains event-level observations (`events.csv`), estimates
and bootstrap intervals (`summary.csv`), and correlations (`lags.csv`).
