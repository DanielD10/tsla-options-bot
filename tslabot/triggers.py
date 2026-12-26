"""Entry triggers: the specific price events that turn a good setup into a trade today.

A regime (trend + IV) says which structure fits. A trigger says when. Without a fresh trigger
the bot reports the setup as "waiting" and lists what it's watching for, instead of alerting.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

FRESH_BARS = 2  # a trigger counts if it fired on the latest bar or the one before


@dataclass
class Trigger:
    name: str
    direction: str   # 'bull', 'bear', 'neutral'
    text: str


def _crossed_up(a: pd.Series, b: pd.Series | float, bars: int) -> bool:
    b = b if isinstance(b, pd.Series) else pd.Series(b, index=a.index)
    diff = (a - b).dropna()
    if len(diff) < bars + 1:
        return False
    w = diff.iloc[-(bars + 1):]
    return any(w.iloc[i] <= 0 < w.iloc[i + 1] for i in range(len(w) - 1))


def _crossed_down(a: pd.Series, b: pd.Series | float, bars: int) -> bool:
    b = b if isinstance(b, pd.Series) else pd.Series(b, index=a.index)
    return _crossed_up(-a, -b, bars)


def find(df: pd.DataFrame, bars: int = FRESH_BARS) -> list[Trigger]:
    """`df` is indicators.add_all() output, ending at the bar being judged (no future rows)."""
    if len(df) < 30:
        return []
    d = df.iloc[-60:]
    last, prev = d.iloc[-1], d.iloc[-2]
    out: list[Trigger] = []
    c = d["close"]

    # ---- bullish
    recent = d.iloc[-3:]
    if (last["close"] > last["sma50"] and (recent["low"] <= recent["ema21"] * 1.005).any()
            and last["close"] > last["ema21"] and last["close"] > prev["close"]):
        out.append(Trigger("pullback_bounce", "bull",
                           f"pulled back to the 21-day EMA (${last['ema21']:.2f}) and bounced"))
    prior_high = d["high"].iloc[-21:-1].max()
    if last["close"] > prior_high and last["vol_ratio"] >= 1.3:
        out.append(Trigger("breakout", "bull",
                           f"closed above the 20-day high (${prior_high:.2f}) on {last['vol_ratio']:.1f}x volume"))
    if _crossed_up(d["hist"], 0.0, bars):
        out.append(Trigger("macd_cross_up", "bull", "MACD crossed above its signal line"))
    if _crossed_up(d["rsi14"], 50.0, bars):
        out.append(Trigger("rsi_reclaim_50", "bull", "RSI crossed back above 50"))
    if _crossed_up(c, d["sma50"], bars):
        out.append(Trigger("sma50_reclaim", "bull", f"reclaimed the 50-day average (${last['sma50']:.2f})"))

    # ---- bearish
    if (last["close"] < last["sma50"] and (recent["high"] >= recent["ema21"] * 0.995).any()
            and last["close"] < last["ema21"] and last["close"] < prev["close"]):
        out.append(Trigger("rally_fade", "bear",
                           f"rallied into the 21-day EMA (${last['ema21']:.2f}) and turned down"))
    prior_low = d["low"].iloc[-21:-1].min()
    if last["close"] < prior_low and last["vol_ratio"] >= 1.3:
        out.append(Trigger("breakdown", "bear",
                           f"closed below the 20-day low (${prior_low:.2f}) on {last['vol_ratio']:.1f}x volume"))
    if _crossed_down(d["hist"], 0.0, bars):
        out.append(Trigger("macd_cross_down", "bear", "MACD crossed below its signal line"))
    if _crossed_down(d["rsi14"], 50.0, bars):
        out.append(Trigger("rsi_lose_50", "bear", "RSI dropped below 50"))
    if _crossed_down(c, d["sma50"], bars):
        out.append(Trigger("sma50_loss", "bear", f"lost the 50-day average (${last['sma50']:.2f})"))

    # ---- range (iron condor)
    if 0.3 <= last["bb_pct_b"] <= 0.7 and last["adx"] < 20:
        out.append(Trigger("range_middle", "neutral",
                           "sitting mid-range inside the Bollinger Bands with no trend (ADX under 20)"))
    return out


def for_direction(triggers: list[Trigger], direction: str) -> list[Trigger]:
    return [t for t in triggers if t.direction == direction]


WATCH_FOR = {
    "bull": "a pullback to the 21-day EMA that bounces, a close above the 20-day high on heavy volume, "
            "or MACD / RSI 50 crossing up",
    "bear": "a rally into the 21-day EMA that turns down, a close below the 20-day low on heavy volume, "
            "or MACD / RSI 50 crossing down",
    "neutral": "price settling mid-range inside the Bollinger Bands with ADX under 20",
}
