# Range setup: backtest on real TSLA history

One call per trade, one trade at a time. R is the return on the premium paid (+1.00R = doubled). Dollar figures are for one contract scaled to today's TSLA price ($393.52). Option prices are modeled, not real fills.

## Full history (about 11 years)

| Rules | Trades | Win rate | Avg per trade | 90% range | Hit +50% | Doubled | Avg $ per trade |
|---|---|---|---|---|---|---|---|
| Trend calls only (current bot) | 31 | 45% | +0.25R | -0.01 to +0.52 | 32% | 32% | $+744 |
| Range only: Strict (current) | 5 | 20% | -0.14R | -0.63 to +0.35 | 20% | 20% | $-663 |
| Trend + range: Strict (current) | 35 | 43% | +0.21R | -0.02 to +0.46 | 31% | 31% | $+598 |
| Range only: Looser: ADX < 25, RSI dip 45, bottom 35%, 2 touches | 16 | 19% | -0.24R | -0.49 to +0.06 | 19% | 12% | $-603 |
| Trend + range: Looser: ADX < 25, RSI dip 45, bottom 35%, 2 touches | 46 | 37% | +0.10R | -0.10 to +0.31 | 28% | 26% | $+317 |
| Range only: Loosest: ADX < 30, RSI dip 50, bottom 40%, 2 touches, width to 50% | 29 | 28% | -0.12R | -0.33 to +0.10 | 21% | 10% | $-371 |
| Trend + range: Loosest: ADX < 30, RSI dip 50, bottom 40%, 2 touches, width to 50% | 57 | 39% | +0.10R | -0.08 to +0.28 | 28% | 23% | $+302 |

## Trades since 2026-06-26 (trend + range, one at a time)

**Strict (current)**
None.

**Looser: ADX < 25, RSI dip 45, bottom 35%, 2 touches**
None.

**Loosest: ADX < 30, RSI dip 50, bottom 40%, 2 touches, width to 50%**
None.

## Days since 2026-06-26 in the bottom 40% of the range (strict rules)

| Day | TSLA | Range | Position | ADX | RSI low (4d) | Up day | Fires? | Why not |
|---|---|---|---|---|---|---|---|---|
| 2026-06-26 | $379.71 | $349-442 | 33% | 17.9 | 38.9 | yes | no | no RSI dip or no up day |
| 2026-07-08 | $394.06 | $372-442 | 31% | 14.1 | 46.8 | no | no | no RSI dip or no up day |
| 2026-07-13 | $394.76 | $376-442 | 29% | 12.2 | 47.1 | no | no | no RSI dip or no up day |
| 2026-07-14 | $396.18 | $376-442 | 31% | 12.0 | 47.2 | yes | no | no RSI dip or no up day |
| 2026-07-15 | $394.46 | $376-442 | 28% | 11.5 | 47.1 | no | no | no RSI dip or no up day |
| 2026-07-16 | $391.06 | $376-442 | 23% | 11.3 | 46.0 | no | no | no RSI dip or no up day |
| 2026-07-17 | $380.84 | $376-442 | 8% | 11.7 | 42.6 | no | no | no RSI dip or no up day |
| 2026-07-20 | $369.57 | $376-442 | -9% | 12.4 | 39.2 | no | no | no RSI dip or no up day |
| 2026-07-21 | $378.93 | $375-442 | 6% | 13.1 | 39.2 | yes | yes |  |
| 2026-07-22 | $374.01 | $376-442 | -2% | 13.7 | 39.2 | no | no | no RSI dip or no up day |
| 2026-07-23 | $319.69 | $375-442 | -83% | 16.4 | 29.1 | no | no | no RSI dip or no up day |
| 2026-07-24 | $313.03 | $374-442 | -89% | 19.2 | 28.0 | no | no | no RSI dip or no up day |
| 2026-07-27 | $309.22 | $373-442 | -91% | 21.8 | 27.3 | no | no | no RSI dip or no up day |
| 2026-07-28 | $307.44 | $367-442 | -79% | 24.3 | 27.0 | no | no | ADX 24 says it's trending |
| 2026-07-29 | $298.32 | $319-442 | -17% | 26.8 | 25.4 | no | no | ADX 27 says it's trending |
| 2026-07-30 | $308.85 | $313-442 | -3% | 28.8 | 25.4 | yes | no | range width 41% outside 10%-40%; ADX 29 says it's trending |
| 2026-07-31 | $311.21 | $309-442 | 2% | 30.3 | 25.4 | yes | no | range width 43% outside 10%-40%; ADX 30 says it's trending |
| 2026-08-03 | $322.08 | $309-442 | 10% | 30.8 | 25.4 | yes | no | range width 43% outside 10%-40%; ADX 31 says it's trending |
| 2026-08-04 | $327.35 | $309-442 | 14% | 30.9 | 30.6 | yes | no | range width 43% outside 10%-40%; ADX 31 says it's trending |
| 2026-08-05 | $321.55 | $309-442 | 9% | 31.0 | 31.7 | no | no | range width 43% outside 10%-40%; ADX 31 says it's trending |
| 2026-08-06 | $319.53 | $309-442 | 8% | 31.3 | 36.8 | no | no | range width 43% outside 10%-40%; ADX 31 says it's trending |
| 2026-08-07 | $328.58 | $309-440 | 15% | 30.6 | 36.9 | yes | no | range width 42% outside 10%-40%; ADX 31 says it's trending |
| 2026-08-10 | $330.88 | $309-440 | 17% | 29.9 | 36.9 | yes | no | range width 42% outside 10%-40%; ADX 30 says it's trending |
| 2026-08-11 | $332.81 | $309-436 | 19% | 28.9 | 36.9 | yes | no | range width 41% outside 10%-40%; ADX 29 says it's trending |
| 2026-08-12 | $327.51 | $309-434 | 15% | 28.4 | 41.4 | no | no | range width 40% outside 10%-40%; ADX 28 says it's trending |
| 2026-08-13 | $339.96 | $309-434 | 25% | 27.3 | 41.4 | yes | no | range width 40% outside 10%-40%; ADX 27 says it's trending |
| 2026-08-14 | $342.27 | $309-434 | 27% | 25.5 | 41.4 | yes | no | range width 40% outside 10%-40%; ADX 25 says it's trending |
| 2026-08-17 | $339.30 | $309-434 | 24% | 23.8 | 41.4 | no | no | range width 40% outside 10%-40%; ADX 24 says it's trending |
| 2026-08-18 | $336.87 | $309-434 | 22% | 22.8 | 46.3 | no | no | range width 40% outside 10%-40%; ADX 23 says it's trending |
| 2026-08-19 | $351.12 | $309-434 | 34% | 21.4 | 46.3 | yes | no | range width 40% outside 10%-40% |
| 2026-08-20 | $345.13 | $309-434 | 29% | 20.2 | 46.3 | no | no | range width 40% outside 10%-40% |
| 2026-08-24 | $348.95 | $309-424 | 35% | 20.4 | 50.4 | no | no | no RSI dip or no up day |
| 2026-08-25 | $350.25 | $309-424 | 36% | 20.5 | 50.4 | yes | no | no RSI dip or no up day |
| 2026-08-26 | $345.82 | $309-421 | 33% | 20.0 | 49.8 | no | no | no RSI dip or no up day |
| 2026-08-28 | $348.75 | $309-420 | 36% | 19.7 | 49.8 | no | no | no RSI dip or no up day |
| 2026-11-05 | $343.69 | $340-403 | 6% | 16.0 | 35.8 | no | no | no RSI dip or no up day |
| 2026-11-06 | $358.22 | $342-403 | 26% | 16.8 | 35.8 | yes | yes |  |
| 2026-11-20 | $345.82 | $354-403 | -17% | 11.7 | 37.8 | no | no | no RSI dip or no up day |
| 2026-12-07 | $368.12 | $354-414 | 23% | 11.7 | 43.1 | no | no | no RSI dip or no up day |
| 2026-12-08 | $364.70 | $354-414 | 18% | 12.8 | 42.2 | no | no | no RSI dip or no up day |
| 2026-12-09 | $349.02 | $354-414 | -8% | 13.8 | 38.3 | no | no | no RSI dip or no up day |
| 2026-12-10 | $347.87 | $353-414 | -8% | 14.9 | 38.1 | no | no | no RSI dip or no up day |
| 2026-12-11 | $349.17 | $349-414 | 0% | 16.0 | 38.1 | yes | yes |  |
| 2026-12-14 | $362.57 | $349-414 | 21% | 15.9 | 38.1 | yes | yes |  |
| 2026-12-15 | $366.18 | $349-414 | 26% | 15.4 | 38.1 | yes | yes |  |
| 2026-12-16 | $363.56 | $349-414 | 22% | 15.2 | 38.6 | no | no | no RSI dip or no up day |
