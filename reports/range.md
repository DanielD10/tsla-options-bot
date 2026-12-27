# Range setup: backtest on real TSLA history

One call per trade, one trade at a time. R is the return on the premium paid (+1.00R = doubled). Dollar figures are for one contract scaled to today's TSLA price ($393.52). Option prices are modeled, not real fills.

| Rules | Trades | Win rate | Avg per trade | 90% range | Hit +50% | Doubled | Avg $ per trade |
|---|---|---|---|---|---|---|---|
| Trend calls only (current bot) | 31 | 45% | +0.25R | -0.01 to +0.52 | 32% | 32% | $+744 |
| Range calls only | 5 | 20% | -0.14R | -0.63 to +0.35 | 20% | 20% | $-663 |
| Trend + range calls | 35 | 43% | +0.21R | -0.02 to +0.46 | 31% | 31% | $+598 |

## Trades since 2026-06-26 (trend + range, one at a time)

None.
