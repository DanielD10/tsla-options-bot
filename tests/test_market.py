from datetime import date, datetime

import numpy as np
import pandas as pd

from tslabot import indicators as ind
from tslabot.engine import NY
from tslabot.market import (Pick, choose_expiry, choose_strike, detect, fresh, near_close,
                            price_pick)

EXITS = {"long_first_target": 0.5, "long_take_profit": 1.0, "long_stop": 0.5, "time_exit_dte": 21}


def _trend_history(n=400, run=0.15):
    dates = pd.bdate_range("2025-01-02", periods=n)
    base = np.linspace(100, 120, n - 20)
    # zig-zag run: up two days, down one, so RSI stays below overbought
    steps = np.array([1.0, 1.0, -0.9] * 7)[:20]
    tail = base[-1] * np.cumprod(1 + steps * run / 7.5)
    close = np.r_[base, tail]
    close = close + np.random.default_rng(0).normal(0, 0.15, n)
    return pd.DataFrame({"open": close, "high": close * 1.005, "low": close * 0.995,
                         "close": close, "volume": 1e6}, index=dates)


def test_momentum_setup_fires_on_a_strong_run_to_highs():
    d = ind.add_all(_trend_history())
    assert bool(detect(d)["momentum_call"].iloc[-1])


def test_no_setup_in_a_flat_market():
    h = _trend_history(run=0.0)
    h["close"] = 100 + np.random.default_rng(1).normal(0, 0.5, len(h))
    h["high"], h["low"], h["open"] = h["close"] * 1.005, h["close"] * 0.995, h["close"]
    d = ind.add_all(h)
    sig = detect(d)
    assert not bool(sig["momentum_call"].iloc[-1]) and not bool(sig["trend_call"].iloc[-1])


def test_expiry_prefers_before_earnings():
    today = date(2026, 12, 28)
    exps = [date(2027, 1, 15), date(2027, 1, 22), date(2027, 1, 29), date(2027, 2, 19)]
    assert choose_expiry(exps, today, [25, 60, 45], date(2027, 2, 1)) == date(2027, 1, 29)
    assert choose_expiry(exps, today, [25, 60, 45], None) == date(2027, 2, 19)
    # earnings too soon for any expiry before it: fall back to the target
    assert choose_expiry(exps, today, [25, 60, 45], date(2027, 1, 10)) == date(2027, 2, 19)


def test_strike_skips_illiquid_rows():
    chain = pd.DataFrame({"strike": [95, 100, 105, 110], "bid": [6, 0, 2.0, 1.0],
                          "ask": [6.2, 0, 2.1, 1.05], "openInterest": [500, 500, 400, 50]})
    r = choose_strike(chain, 99.0, {"max_spread_pct": 0.10, "min_open_interest": 100})
    assert r["strike"] == 105


def test_pricing_and_cooldown():
    today = date(2026, 12, 28)
    p = Pick("PLTR", "momentum_call", 40, 208.16, date(2027, 1, 29), 32, 210, 9.9, 10.3, 688, 0.43,
             date(2027, 2, 1), False, stats={"ret_20d": 0.27, "rsi14": 69, "adx": 22})
    p = price_pick(p, EXITS, today)
    assert p.cost == 1030 and p.first_target == 15.45 and p.stop == 5.15
    assert p.move_for_50_in_14d and 215 < p.move_for_50_in_14d < 230
    q = Pick("AMZN", "trend_call", 30, 274.2, date(2027, 1, 29), 32, 280, 7.1, 7.25, 864, 0.29,
             None, False, stats={})
    out = fresh([p, q], {"PLTR": "2026-12-22"}, today, 10, 3)
    assert [x.symbol for x in out] == ["AMZN"]


def test_near_close_window():
    assert near_close(datetime(2026, 12, 28, 15, 30, tzinfo=NY))
    assert not near_close(datetime(2026, 12, 28, 14, 30, tzinfo=NY))
    assert not near_close(datetime(2026, 12, 26, 15, 30, tzinfo=NY))
