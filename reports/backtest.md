# TSLA options rules: backtest

Period: 2016-01-08 to 2026-12-24. Option prices are modeled (see notes), so treat this as a test of the rules, not of real fills.

R = profit or loss as a multiple of the trade's max loss. Drawdown and CAGR assume 2% of the account risked per trade.

| Slice | Trades | Win rate | Expectancy (90% range) | Profit factor | Max drawdown | CAGR |
|---|---|---|---|---|---|---|
| All trades | 31 | 45% | +0.25R (-0.01R to +0.52R) | 2.10 | -3% | 2% |
| Before 2021-04-13 | 18 | 44% | +0.27R (-0.07R to +0.61R) | 2.15 | -3% | 2% |
| From 2021-04-13 | 13 | 46% | +0.22R (-0.17R to +0.69R) | 2.02 | -3% | 1% |
| long_call | 31 | 45% | +0.25R (-0.01R to +0.52R) | 2.10 | -3% | 2% |

## Does the signal beat a coin flip?
Same entry days and structures, random direction, 20 runs: average expectancy +0.16R, average win rate 44%. Share of random runs that did as well as the signal: 5%.

Buy-and-hold TSLA over the same period: 2698%.

## Honest read
Only 31 trades, which is too few to trust any edge. The 90% range on expectancy crosses zero, so the edge is not proven. Direction calls clearly beat random direction.

## Model limits
- No free source has historical TSLA option chains, so prices come from Black-Scholes with IV set to 1.10x blended realized volatility and a simple put skew.
- No earnings volatility crush, no intraday stops, fills at the close with a modeled bid-ask cost.
- IV rank here is realized-vol rank, the same proxy the live bot uses until it has 60 days of real IV snapshots.
