# Exit styles compared on real TSLA history

Same triggers and data as the main backtest. One contract per trade. For long options, R is the return on the premium paid (+1.00R = doubled). Cost is the median premium for one contract scaled to today's TSLA price ($393.52).

| Rules | Trades | Win rate | Avg per trade | 90% range | Hit +50% | Hit +100% | Worst | 1 contract costs |
|---|---|---|---|---|---|---|---|---|
| Spreads picked by IV, +60% on long options (old rules) | 87 | 60% | +0.11R | +0.01 to +0.21 | 33% | 8% | -51% | $2,648 |
| Buy 1 option, sell at +50% | 12 | 58% | +0.22R | -0.08 to +0.53 | 50% | 8% | -51% | $3,112 |
| Buy 1 option, hold for +100%, stop -50% | 31 | 42% | +0.21R | -0.04 to +0.48 | 32% | 32% | -58% | $3,626 |
| Buy 1 option, +50% alert then stop to +25%, target +100% (new default) | 31 | 45% | +0.25R | -0.01 to +0.52 | 32% | 32% | -58% | $3,626 |
| New default with 0.50 delta (cheaper, more leverage) | 28 | 46% | +0.21R | -0.07 to +0.55 | 29% | 29% | -66% | $2,724 |
| New default with no entry trigger required | 50 | 44% | +0.20R | +0.01 to +0.42 | 30% | 30% | -61% | $3,351 |

Option prices are modeled with Black-Scholes (see backtest.md for the limits).
