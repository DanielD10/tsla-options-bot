# TSLA options rules: backtest

Period: 2016-01-08 to 2026-12-24. Option prices are modeled (see notes), so treat this as a test of the rules, not of real fills.

R = profit or loss as a multiple of the trade's max loss. Drawdown and CAGR assume 2% of the account risked per trade.

| Slice | Trades | Win rate | Expectancy (90% range) | Profit factor | Max drawdown | CAGR |
|---|---|---|---|---|---|---|
| All trades | 146 | 55% | +0.05R (-0.02R to +0.12R) | 1.33 | -8% | 1% |
| Before 2022-05-31 | 87 | 56% | +0.09R (-0.00R to +0.20R) | 1.60 | -8% | 3% |
| From 2022-05-31 | 59 | 54% | -0.02R (-0.09R to +0.05R) | 0.87 | -4% | -0% |
| bear_call_credit | 40 | 52% | -0.04R (-0.09R to +0.00R) | 0.56 | -4% | -0% |
| bear_put_debit | 14 | 29% | -0.04R (-0.30R to +0.25R) | 0.85 | -4% | -0% |
| bull_call_debit | 17 | 59% | +0.36R (+0.02R to +0.69R) | 2.45 | -5% | 2% |
| bull_put_credit | 40 | 60% | -0.02R (-0.09R to +0.05R) | 0.86 | -4% | -0% |
| iron_condor | 14 | 86% | +0.07R (+0.04R to +0.10R) | 10.31 | -0% | 0% |
| long_call | 12 | 50% | +0.22R (-0.17R to +0.67R) | 2.00 | -2% | 1% |
| long_put | 9 | 44% | +0.06R (-0.22R to +0.36R) | 1.26 | -2% | 0% |

## Does the signal beat a coin flip?
Same entry days and structures, random direction, 20 runs: average expectancy -0.00R, average win rate 53%. Share of random runs that did as well as the signal: 0%.

Buy-and-hold TSLA over the same period: 2698%.

## Honest read
The 90% range on expectancy crosses zero, so the edge is not proven. Direction calls clearly beat random direction. The two halves of the period disagree, so results depend on the market regime.

## Model limits
- No free source has historical TSLA option chains, so prices come from Black-Scholes with IV set to 1.10x blended realized volatility and a simple put skew.
- No earnings volatility crush, no intraday stops, fills at the close with a modeled bid-ask cost.
- IV rank here is realized-vol rank, the same proxy the live bot uses until it has 60 days of real IV snapshots.
