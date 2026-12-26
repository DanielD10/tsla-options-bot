# TSLA options rules: backtest

Period: 2016-01-08 to 2026-12-24. Option prices are modeled (see notes), so treat this as a test of the rules, not of real fills.

R = profit or loss as a multiple of the trade's max loss. Drawdown and CAGR assume 2% of the account risked per trade.

| Slice | Trades | Win rate | Expectancy (90% range) | Profit factor | Max drawdown | CAGR |
|---|---|---|---|---|---|---|
| All trades | 60 | 45% | +0.15R (-0.00R to +0.30R) | 1.69 | -6% | 2% |
| Before 2021-10-07 | 36 | 47% | +0.16R (-0.04R to +0.37R) | 1.73 | -6% | 2% |
| From 2021-10-07 | 24 | 42% | +0.12R (-0.11R to +0.39R) | 1.62 | -5% | 1% |
| long_call | 31 | 45% | +0.25R (-0.01R to +0.52R) | 2.10 | -3% | 2% |
| long_put | 29 | 45% | +0.04R (-0.12R to +0.21R) | 1.20 | -3% | 0% |

## Does the signal beat a coin flip?
Same entry days and structures, random direction, 20 runs: average expectancy +0.00R, average win rate 38%. Share of random runs that did as well as the signal: 0%.

Buy-and-hold TSLA over the same period: 2698%.

## Honest read
The 90% range on expectancy crosses zero, so the edge is not proven. Direction calls clearly beat random direction.

## Model limits
- No free source has historical TSLA option chains, so prices come from Black-Scholes with IV set to 1.10x blended realized volatility and a simple put skew.
- No earnings volatility crush, no intraday stops, fills at the close with a modeled bid-ask cost.
- IV rank here is realized-vol rank, the same proxy the live bot uses until it has 60 days of real IV snapshots.
