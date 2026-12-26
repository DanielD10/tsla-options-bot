# TSLA options rules: backtest

Period: 2016-01-08 to 2026-12-24. Option prices are modeled (see notes), so treat this as a test of the rules, not of real fills.

R = profit or loss as a multiple of the trade's max loss. Drawdown and CAGR assume 2% of the account risked per trade.

| Slice | Trades | Win rate | Expectancy (90% range) | Profit factor | Max drawdown | CAGR |
|---|---|---|---|---|---|---|
| All trades | 147 | 52% | +0.05R (-0.02R to +0.12R) | 1.29 | -11% | 1% |
| Before 2022-05-20 | 88 | 53% | +0.07R (-0.03R to +0.18R) | 1.36 | -11% | 2% |
| From 2022-05-20 | 59 | 49% | +0.02R (-0.07R to +0.11R) | 1.16 | -5% | 1% |
| bear_call_credit | 33 | 45% | -0.07R (-0.12R to -0.02R) | 0.39 | -5% | -0% |
| bear_put_debit | 15 | 33% | -0.07R (-0.32R to +0.20R) | 0.79 | -6% | -0% |
| bull_call_debit | 16 | 44% | -0.02R (-0.30R to +0.27R) | 0.94 | -6% | -0% |
| bull_put_credit | 31 | 65% | +0.03R (-0.05R to +0.09R) | 1.29 | -2% | 0% |
| iron_condor | 11 | 73% | +0.06R (+0.01R to +0.10R) | 4.34 | -0% | 0% |
| long_call | 25 | 56% | +0.34R (+0.07R to +0.62R) | 2.64 | -3% | 2% |
| long_put | 16 | 44% | +0.07R (-0.15R to +0.30R) | 1.35 | -2% | 0% |

## Does the signal beat a coin flip?
Same entry days and structures, random direction, 20 runs: average expectancy +0.01R, average win rate 50%. Share of random runs that did as well as the signal: 15%.

Buy-and-hold TSLA over the same period: 2698%.

## Honest read
The 90% range on expectancy crosses zero, so the edge is not proven. Direction calls beat random direction in most runs, but not decisively.

## Model limits
- No free source has historical TSLA option chains, so prices come from Black-Scholes with IV set to 1.10x blended realized volatility and a simple put skew.
- No earnings volatility crush, no intraday stops, fills at the close with a modeled bid-ask cost.
- IV rank here is realized-vol rank, the same proxy the live bot uses until it has 60 days of real IV snapshots.
