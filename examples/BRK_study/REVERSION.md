# Do large BRK.B gaps close, and how long does it take?

Run `python examples/BRK_study/reversion.py` after the [one-minute download](README.md).
The calculations use midpoints only. They measure relative price paths, with no
execution assumptions. Results are exploratory because these dates were already
used in earlier studies.

## Definition

Use the first 40 sessions to estimate the mean and standard deviation of the
five-minute BRK.B move less the ten-stock basket contribution. In the last
20 sessions (November 16 to December 15, 2026), select absolute z-scores
of at least two, at least six minutes apart and with 30 minutes remaining.
Observe 147 signals, 71 high and 76 low. Average initial magnitude was 19.37 bp.

Keep the initial reference price fixed at the BRK.B midpoint five minutes
before the signal. Update its value only by subsequent changes in the disclosed
basket starting at that same reference time. Recalculating a rolling five-minute
gap would mechanically discard the original shock. Cash and other operating
value are treated as constant during each window.

A half or full recovery is the first observed minute close that reaches or
passes the corresponding threshold. The mirror test asks whether the gap
instead widens by its original magnitude. Three paths touched both full
thresholds. Signed progress measures the move toward the target at each horizon,
including overshoots. It can turn negative if the gap widens.

| Minutes | Ever halved | Ever closed | Ever doubled | Mean signed progress (bp) |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 5.4% | 0.0% | 0.0% | +0.73 |
| 5 | 29.9% | 0.7% | 6.8% | −0.71 |
| 10 | 42.9% | 8.2% | 13.6% | −0.69 |
| 15 | 51.0% | 21.8% | 20.4% | +0.17 |
| 30 | 59.2% | 35.4% | 33.3% | +0.34 |

Across all events the median first half-recovery took 15 minutes. Fewer than
half closed fully. Among the 52 that did close, the median was 14 minutes.
At 30 minutes the BRK.B contribution averaged +0.92 bp and the basket
contribution −0.58 bp. The 95% day-bootstrap interval for mean progress was
−2.90 to +2.97 bp (5,000 whole-day resamples).

## Sensitivity

The primary forward paths overlap. Requiring 31 minutes between signals left
77 events. At 30 minutes, 39.0% closed and 27.3% doubled. Mean progress rose to
5.28 bp with a 95% interval of −0.10 to +9.93 bp. The result depends on how
repeated shocks are counted. Neither sample establishes reliable mean reversion.

The ignored charts directory contains reversion_events.csv and reversion.csv.
