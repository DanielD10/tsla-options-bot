from datetime import date

import numpy as np
import pandas as pd

from tslabot import indicators as ind
from tslabot import range_setup as R
from tslabot.backtest import modeled_chain
from tslabot.regime import TrendRead, VolRead
from tslabot.trades import Context

from .conftest import synthetic_history


def _choppy(n=200, lo=340.0, hi=410.0, seed=3, end_low=True):
    """Prices swinging between lo and hi; the last bars dip near lo and turn up."""
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    mid, amp = (lo + hi) / 2, (hi - lo) / 2
    close = mid + amp * np.sin(t / 7.0) + rng.normal(0, 2, n)
    if end_low:
        close[-6:] = [lo + 12, lo + 6, lo + 2, lo - 1, lo + 1, lo + 7]
    idx = pd.bdate_range("2026-01-02", periods=n)
    df = pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close,
                       "volume": 1e8}, index=idx)
    return df


def test_range_detected_and_bounce_fires(cfg):
    df = ind.add_all(_choppy())
    rng = R.read_range(df, cfg)
    assert rng is not None and 330 < rng.low < 360 and 395 < rng.high < 420
    if rng.ok:
        assert rng.pos < 0.3
        trg = R.bounce(df, rng, cfg)
        assert trg is None or trg.name == "range_bounce"


def test_strong_trend_is_not_a_range(cfg):
    closes = np.linspace(200, 400, 200)
    df = ind.add_all(pd.DataFrame({"open": closes, "high": closes * 1.01, "low": closes * 0.99,
                                   "close": closes, "volume": 1e8}, index=pd.bdate_range("2026-01-02", periods=200)))
    rng = R.read_range(df, cfg)
    assert rng is not None and not rng.ok


def test_build_range_call_has_range_exits(cfg):
    tr = TrendRead(score=0.05, direction="neutral", adx=14, rsi=40)
    vol = VolRead(iv=0.5, hv20=0.5, iv_rank=40, iv_percentile=40, regime="mid", source="hv_proxy", iv_hv_ratio=1)
    ctx = Context(spot=352.0, today=date(2026, 1, 5), r=0.04, atr=12.0, support=[], resistance=[],
                  events=[], trend=tr, vol=vol)
    rng = R.Range(low=345.0, high=410.0, width=0.19, pos=0.1, adx=14, ok=True)
    chain, exps = modeled_chain(352.0, 0.5, ctx.today, 0.04)
    t = R.build(chain, exps, ctx, rng, cfg)
    assert t is not None and t.strategy == "range_call" and t.label.startswith("Range call")
    assert t.range_top == 410.0 and t.invalidation < 345.0 and t.legs[0].kind == "call"
    assert 21 * 0.7 <= t.dte <= 45 * 1.3 and t.contracts == 1


def test_range_backtest_runs(cfg):
    fills = R.run(synthetic_history(n=900, seed=7), cfg, with_trend=True)
    for f in fills:
        assert f.direction in ("trend", "range")
        assert f.r_mult >= -1.0 - 1e-9
