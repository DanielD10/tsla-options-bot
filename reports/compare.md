# Exit styles compared on real TSLA history

Same triggers and data as the main backtest. One contract per trade. For long options, R is the return on the premium paid (+1.00R = doubled). Cost is the median premium for one contract scaled to today's TSLA price ($393.52).

| Rules | Trades | Win rate | Avg per trade | 90% range | Hit +50% | Hit +100% | Worst | 1 contract costs |
|---|---|---|---|---|---|---|---|---|
| Spreads picked by IV, +60% on long options (old rules) | 146 | 55% | +0.05R | -0.02 to +0.12 | 33% | 10% | -51% | $3,512 |
| Buy 1 option, sell at +50% | 24 | 50% | +0.13R | -0.07 to +0.34 | 38% | 8% | -52% | $4,080 |
| Buy 1 option, hold for +100%, stop -50% | 57 | 39% | +0.13R | -0.03 to +0.30 | 28% | 25% | -59% | $4,154 |
| Buy 1 option, +50% alert then stop to +25%, target +100% (new default) | 60 | 45% | +0.15R | -0.00 to +0.30 | 27% | 23% | -59% | $4,139 |
| New default with 0.50 delta (cheaper, more leverage) | 52 | 44% | +0.14R | -0.04 to +0.34 | 27% | 23% | -66% | $3,054 |
| New default with no entry trigger required | 94 | 40% | +0.09R | -0.04 to +0.23 | 22% | 21% | -61% | $4,042 |

Option prices are modeled with Black-Scholes (see backtest.md for the limits).
