"""Technical indicators on a daily OHLCV DataFrame (columns: open, high, low, close, volume)."""
from __future__ import annotations

import numpy as np
import pandas as pd


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder's RSI."""
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()
    avg_loss = loss.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    out = 100.0 - 100.0 / (1.0 + rs)
    return out.where(avg_loss != 0.0, 100.0)


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return pd.DataFrame({"macd": line, "signal": sig, "hist": line - sig})


def true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    return pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev_close).abs(),
        (df["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    return true_range(df).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def adx(df: pd.DataFrame, n: int = 14) -> pd.DataFrame:
    """Average Directional Index with +DI / -DI."""
    up = df["high"].diff()
    down = -df["low"].diff()
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = true_range(df)
    atr_n = tr.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()
    plus_di = 100 * pd.Series(plus_dm, index=df.index).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean() / atr_n
    minus_di = 100 * pd.Series(minus_dm, index=df.index).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean() / atr_n
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan)
    return pd.DataFrame({"adx": dx.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean(),
                         "plus_di": plus_di, "minus_di": minus_di})


def bollinger(close: pd.Series, n: int = 20, k: float = 2.0) -> pd.DataFrame:
    mid = sma(close, n)
    sd = close.rolling(n, min_periods=n).std(ddof=0)
    return pd.DataFrame({"mid": mid, "upper": mid + k * sd, "lower": mid - k * sd,
                         "pct_b": (close - (mid - k * sd)) / (2 * k * sd)})


def hist_vol(close: pd.Series, n: int = 20) -> pd.Series:
    """Annualized close-to-close realized volatility."""
    log_ret = np.log(close / close.shift(1))
    return log_ret.rolling(n, min_periods=n).std(ddof=1) * np.sqrt(252.0)


def rank_and_percentile(series: pd.Series, lookback: int = 252) -> tuple[float | None, float | None]:
    """IV-rank style stats for the last value of `series` over `lookback` points.

    rank = (current - min) / (max - min); percentile = share of days below current.
    """
    s = series.dropna().iloc[-lookback:]
    if len(s) < 20:
        return None, None
    cur = float(s.iloc[-1])
    lo, hi = float(s.min()), float(s.max())
    rank = 100.0 * (cur - lo) / (hi - lo) if hi > lo else 50.0
    pct = 100.0 * float((s.iloc[:-1] < cur).mean()) if len(s) > 1 else 50.0
    return rank, pct


def swing_levels(df: pd.DataFrame, window: int = 5, lookback: int = 180,
                 tolerance: float = 0.015) -> dict[str, list[float]]:
    """Support and resistance from swing highs/lows, clustered within `tolerance` (fraction of price).

    Returns levels below price as support (nearest first) and above as resistance (nearest first).
    Each cluster is weighted by how many swings touched it; we keep clusters touched at least twice
    when there are enough, otherwise all clusters.
    """
    d = df.iloc[-lookback:]
    highs, lows = d["high"].values, d["low"].values
    pivots: list[float] = []
    for i in range(window, len(d) - window):
        if highs[i] == highs[i - window:i + window + 1].max():
            pivots.append(float(highs[i]))
        if lows[i] == lows[i - window:i + window + 1].min():
            pivots.append(float(lows[i]))
    if not pivots:
        return {"support": [], "resistance": []}
    pivots.sort()
    clusters: list[list[float]] = [[pivots[0]]]
    for p in pivots[1:]:
        if abs(p - np.mean(clusters[-1])) / np.mean(clusters[-1]) <= tolerance:
            clusters[-1].append(p)
        else:
            clusters.append([p])
    strong = [c for c in clusters if len(c) >= 2]
    use = strong if len(strong) >= 3 else clusters
    levels = [float(np.mean(c)) for c in use]
    price = float(d["close"].iloc[-1])
    support = sorted([lv for lv in levels if lv < price], reverse=True)
    resistance = sorted([lv for lv in levels if lv > price])
    return {"support": support, "resistance": resistance}


def add_all(df: pd.DataFrame) -> pd.DataFrame:
    """Return a copy of df with every indicator the engine uses."""
    out = df.copy()
    c = out["close"]
    out["sma20"], out["sma50"], out["sma200"] = sma(c, 20), sma(c, 50), sma(c, 200)
    out["ema9"], out["ema21"] = ema(c, 9), ema(c, 21)
    out["rsi14"] = rsi(c, 14)
    out = out.join(macd(c))
    out["atr14"] = atr(out, 14)
    out = out.join(adx(out, 14))
    bb = bollinger(c)
    out["bb_upper"], out["bb_lower"], out["bb_pct_b"] = bb["upper"], bb["lower"], bb["pct_b"]
    out["hv20"] = hist_vol(c, 20)
    out["hv60"] = hist_vol(c, 60)
    out["ret_20d"] = c.pct_change(20)
    out["vol_ratio"] = out["volume"] / out["volume"].rolling(20, min_periods=20).mean()
    return out
