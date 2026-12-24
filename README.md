# TSLA options alert bot

Scans TSLA every 30 minutes during market hours, reads trend, momentum and implied volatility,
picks the defined-risk options setup that fits, and sends an alert with the exact contracts,
entry range, profit target, stop, time exit, max loss and a confidence score.

**It only alerts. It never connects to a broker and never places, changes or cancels an order.**

## What it looks at

| Area | What's computed |
|---|---|
| Trend | 20/50/200-day SMAs, 9/21 EMAs, MACD, ADX with +DI/-DI, combined into a score from -1 to +1 |
| Momentum | RSI(14) confirmation, overbought/oversold filter so it doesn't chase |
| Levels | Support and resistance from clustered swing highs and lows |
| Volatility | 30-day ATM implied vol, IV rank and IV percentile, 20/60-day realized vol, IV/HV ratio, expected move |
| Greeks | Black-Scholes delta, gamma, theta, vega, rho, with IV recomputed from each contract's bid/ask |
| Liquidity | Open interest, bid-ask spread (% and $) on every leg |
| Events | Earnings dates (and any dates you add to `config.toml`); expiries that span one lose confidence |

## Strategy by regime

Every trade has a fixed maximum loss. No naked short options.

| Trend \ IV rank | Low (<30) | Mid | High (>50) |
|---|---|---|---|
| Bullish | Long call (~0.60 delta, 30-60 days) | Bull call debit spread | Bull put credit spread |
| Bearish | Long put | Bear put debit spread | Bear call credit spread |
| Neutral | No trade | No trade | Iron condor (~0.16 delta shorts outside the expected move) |

"No trade" is a real output. Most scans should end there.

## Exit rules

- Long options: take profit at +60%, stop at -50% or if TSLA closes past the invalidation level, out at 21 days left.
- Debit spreads: take 50% of max profit, stop at -50% of the debit, out at 7 days left.
- Credit spreads and condors: buy back at 50% of the credit, stop when it costs 2x the credit or TSLA closes past a short strike, out at 21 days left.

All of it lives in `config.toml`.

## Confidence score (0-100)

Trend strength 30, momentum 15, volatility fit 15, probability of profit 15, payoff shape 10,
liquidity 10, structure vs support/resistance 5. Minus 15 if the expiry spans earnings, minus 5
while IV rank is still estimated from realized vol. Alerts go out at 60 and above.

## Data

| Source | Cost | Key | Notes |
|---|---|---|---|
| Yahoo Finance (`yfinance`) | Free | None | Default. About 15 min delayed. Greeks computed here. |
| Tradier | Brokerage customers only | `TRADIER_TOKEN` | Sandbox is 15 min delayed, no Greeks. Set `provider = "tradier"`. |
| Alpaca, Massive (Polygon) | Free/paid tiers | API key | Not wired in yet. Easy to add as another provider in `tslabot/data.py`. |

Yahoo doesn't keep implied-volatility history, so the bot saves one 30-day IV reading per day to
`data/iv_history.csv`. Until 60 days are saved, IV rank is estimated from realized-vol rank.

## Alerts

Each new alert:
- is written to `reports/latest_scan.md` and `.json`,
- opens a GitHub issue labeled `alert` (the Claude channel can read these and post them),
- goes to your phone if you set `NTFY_TOPIC` (install the free ntfy app and subscribe to a private topic name),
- goes to Discord if you set `DISCORD_WEBHOOK_URL`.

The same setup won't be re-sent inside 20 hours unless its confidence rises 10 points.

## Risk limits

Set `account_size` and `max_loss_per_trade` in `config.toml`. Until then every alert is marked
PAPER and shows risk per contract with no position size.

## Run it

```bash
pip install -r requirements.txt
python -m tslabot scan              # one scan, printed
python -m tslabot backtest          # backtest on 12 years of daily TSLA, writes reports/backtest.md
python -m pytest -q                 # tests
```

On GitHub, `.github/workflows/scan.yml` runs the scan on a schedule and `backtest.yml` reruns
the tests and the backtest whenever the rules change.

## Backtest caveats

No free source has historical TSLA option chains, so the backtest prices options with
Black-Scholes, using realized volatility x1.10 as implied vol, a simple put skew and a bid-ask
cost on every fill. It tests the rules' logic, not real fills, and it can't see earnings IV crush.
It also runs every setup with a random direction 20 times to check whether the trend call adds
anything beyond a coin flip.
