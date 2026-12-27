"""Read the market: trend direction and strength, momentum, and the volatility regime.

Used identically by the live scanner and the backtest so the backtest tests the real rules.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd


@dataclass
class TrendRead:
    score: float               # -1 (strong down) .. +1 (strong up)
    direction: str             # 'bull', 'bear', 'neutral'
    adx: float
    rsi: float
    reasons: list[str] = field(default_factory=list)
    momentum_ok: bool = True   # momentum agrees with direction and price isn't overextended


@dataclass
class VolRead:
    iv: float                  # current 30-day implied vol (or proxy), annualized
    hv20: float
    iv_rank: float             # 0-100
    iv_percentile: float       # 0-100
    regime: str                # 'low', 'mid', 'high'
    source: str                # 'iv_history' or 'hv_proxy'
    iv_hv_ratio: float


def _f(x) -> float:
    try:
        v = float(x)
        return v if math.isfinite(v) else float("nan")
    except (TypeError, ValueError):
        return float("nan")


def read_trend(row: pd.Series, cfg: dict) -> TrendRead:
    """`row` is the latest row of indicators.add_all()."""
    t = cfg["trend"]
    close, sma20, sma50, sma200 = _f(row["close"]), _f(row["sma20"]), _f(row["sma50"]), _f(row["sma200"])
    ema9, ema21 = _f(row["ema9"]), _f(row["ema21"])
    hist, macd_line = _f(row["hist"]), _f(row["macd"])
    rsi, adx_v = _f(row["rsi14"]), _f(row["adx"])
    plus_di, minus_di = _f(row["plus_di"]), _f(row["minus_di"])

    parts: list[tuple[float, float, str]] = []  # (weight, vote, reason)

    def vote(weight: float, cond_up: bool, cond_down: bool, up_txt: str, down_txt: str):
        if cond_up:
            parts.append((weight, 1.0, up_txt))
        elif cond_down:
            parts.append((weight, -1.0, down_txt))
        else:
            parts.append((weight, 0.0, ""))

    vote(0.20, close > sma50, close < sma50, "price above 50-day average", "price below 50-day average")
    vote(0.20, sma50 > sma200, sma50 < sma200, "50-day above 200-day (long-term uptrend)",
         "50-day below 200-day (long-term downtrend)")
    vote(0.15, close > sma20, close < sma20, "price above 20-day average", "price below 20-day average")
    vote(0.15, ema9 > ema21, ema9 < ema21, "9-day EMA above 21-day", "9-day EMA below 21-day")
    vote(0.15, hist > 0, hist < 0, "MACD above its signal line", "MACD below its signal line")
    vote(0.15, plus_di > minus_di, plus_di < minus_di, "buyers in control (+DI > -DI)",
         "sellers in control (-DI > +DI)")

    raw = sum(w * v for w, v, _ in parts)
    # Weak trends (low ADX) get scaled toward zero.
    strength = 1.0 if not math.isfinite(adx_v) else min(1.0, max(0.4, adx_v / 25.0))
    score = max(-1.0, min(1.0, raw * strength))

    direction = "neutral"
    if score >= t["bull_threshold"] and (not math.isfinite(adx_v) or adx_v >= t["min_adx"]):
        direction = "bull"
    elif score <= t["bear_threshold"] and (not math.isfinite(adx_v) or adx_v >= t["min_adx"]):
        direction = "bear"

    reasons = [r for w, v, r in parts if r and ((v > 0 and score > 0) or (v < 0 and score < 0))]
    momentum_ok = True
    if direction == "bull":
        if rsi >= t["overbought_rsi"]:
            momentum_ok = False
            reasons.append(f"RSI {rsi:.0f} is stretched, chasing risk")
        elif rsi < 45:
            momentum_ok = False
            reasons.append(f"RSI {rsi:.0f} hasn't confirmed the move")
        if macd_line < 0:
            reasons.append("MACD still below zero")
    elif direction == "bear":
        if rsi <= t["oversold_rsi"]:
            momentum_ok = False
            reasons.append(f"RSI {rsi:.0f} is washed out, bounce risk")
        elif rsi > 55:
            momentum_ok = False
            reasons.append(f"RSI {rsi:.0f} hasn't confirmed the drop")
    if math.isfinite(adx_v):
        reasons.append(f"ADX {adx_v:.0f} ({'trending' if adx_v >= 25 else 'weak trend' if adx_v >= t['min_adx'] else 'no trend'})")
    return TrendRead(score=score, direction=direction, adx=adx_v, rsi=rsi, reasons=reasons,
                     momentum_ok=momentum_ok)


def classify_vol(iv_rank: float, cfg: dict) -> str:
    v = cfg["volatility"]
    if iv_rank < v["low_iv_rank"]:
        return "low"
    if iv_rank > v["high_iv_rank"]:
        return "high"
    return "mid"


def read_vol(current_iv: float, hv20: float, iv_history: pd.Series | None,
             hv_series: pd.Series, cfg: dict) -> VolRead:
    """IV rank from stored daily IV snapshots when there are enough, else HV rank as a proxy."""
    from .indicators import rank_and_percentile

    need = cfg["volatility"]["min_iv_history_days"]
    source = "hv_proxy"
    rank = pct = None
    if iv_history is not None and len(iv_history.dropna()) >= need:
        s = pd.concat([iv_history.dropna(), pd.Series([current_iv])], ignore_index=True)
        rank, pct = rank_and_percentile(s, 252)
        source = "iv_history"
    if rank is None:
        # No IV history yet: rank today's implied vol against the past year of realized vol.
        # Ranking realized vol against itself would call IV "high" on days when options are
        # actually cheap relative to how much the stock has been moving.
        s = pd.concat([hv_series.dropna().iloc[-251:], pd.Series([current_iv])], ignore_index=True)
        rank, pct = rank_and_percentile(s, 252)
        rank = 50.0 if rank is None else rank
        pct = 50.0 if pct is None else pct
    ratio = current_iv / hv20 if hv20 and hv20 > 0 else float("nan")
    return VolRead(iv=current_iv, hv20=hv20, iv_rank=float(rank), iv_percentile=float(pct),
                   regime=classify_vol(rank, cfg), source=source, iv_hv_ratio=ratio)


STRATEGY_MAP = {
    ("bull", "low"): "long_call",
    ("bull", "mid"): "bull_call_debit",
    ("bull", "high"): "bull_put_credit",
    ("bear", "low"): "long_put",
    ("bear", "mid"): "bear_put_debit",
    ("bear", "high"): "bear_call_credit",
    ("neutral", "high"): "iron_condor",
}


BUY_OPTIONS_MAP = {"bull": "long_call", "bear": "long_put"}


def strategy_for(direction: str, regime: str, cfg: dict | None = None) -> str | None:
    if cfg is not None and direction in ("bull", "bear") and direction not in cfg.get("directions", ["bull", "bear"]):
        return None
    if cfg is not None and cfg.get("mode") == "buy_options":
        return BUY_OPTIONS_MAP.get(direction)
    return STRATEGY_MAP.get((direction, regime))


def pick_strategy(trend: TrendRead, vol: VolRead, cfg: dict | None = None) -> str | None:
    """Defined-risk strategy for the regime, or None when there's no edge to trade."""
    return strategy_for(trend.direction, vol.regime, cfg)


STRATEGY_LABELS = {
    "long_call": "Long call",
    "long_put": "Long put",
    "bull_call_debit": "Bull call debit spread",
    "bear_put_debit": "Bear put debit spread",
    "bull_put_credit": "Bull put credit spread",
    "bear_call_credit": "Bear call credit spread",
    "iron_condor": "Iron condor",
    "range_call": "Range call (bought near the range bottom)",
}
