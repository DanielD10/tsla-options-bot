from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from tslabot import indicators as ind
from tslabot.alerts import format_result, should_send
from tslabot.backtest import modeled_chain, report, run, summarize
from tslabot.engine import NY, market_open, scan
from tslabot.regime import STRATEGY_MAP, TrendRead, VolRead, pick_strategy, read_trend
from tslabot.trades import Context, build_trade, score

from .conftest import FakeProvider, synthetic_history


def test_rsi_extremes():
    up = pd.Series(np.arange(1, 60, dtype=float))
    assert ind.rsi(up).iloc[-1] == pytest.approx(100.0)
    down = pd.Series(np.arange(60, 1, -1, dtype=float))
    assert ind.rsi(down).iloc[-1] == pytest.approx(0.0, abs=1e-9)


def test_rank_and_percentile():
    s = pd.Series(list(range(100)) + [50])
    rank, pct = ind.rank_and_percentile(s, 252)
    assert rank == pytest.approx(50.5, abs=0.6) and pct == pytest.approx(50.0, abs=1)


def test_levels_split_around_price(hist):
    lv = ind.swing_levels(hist)
    price = hist["close"].iloc[-1]
    assert all(x < price for x in lv["support"]) and all(x > price for x in lv["resistance"])


def test_strategy_map_is_defined_risk_and_neutral_low_sits_out():
    assert ("neutral", "low") not in STRATEGY_MAP and ("neutral", "mid") not in STRATEGY_MAP
    assert set(STRATEGY_MAP.values()) <= {"long_call", "long_put", "bull_call_debit", "bear_put_debit",
                                          "bull_put_credit", "bear_call_credit", "iron_condor"}


def _ctx(direction, regime, spot=250.0, today=date(2026, 1, 5)):
    score_ = {"bull": 0.7, "bear": -0.7, "neutral": 0.0}[direction]
    rank = {"low": 15.0, "mid": 40.0, "high": 75.0}[regime]
    tr = TrendRead(score=score_, direction=direction, adx=28, rsi=58 if direction == "bull" else 42 if direction == "bear" else 50)
    vol = VolRead(iv=0.55, hv20=0.5, iv_rank=rank, iv_percentile=rank, regime=regime, source="iv_history", iv_hv_ratio=1.1)
    return Context(spot=spot, today=today, r=0.04, atr=9.0, support=[235.0, 220.0],
                   resistance=[265.0, 280.0], events=[], trend=tr, vol=vol)


@pytest.mark.parametrize("key", list(STRATEGY_MAP))
def test_every_strategy_builds_a_sane_trade(key, cfg):
    ctx = _ctx(*key)
    chain, exps = modeled_chain(ctx.spot, 0.55, ctx.today, ctx.r)
    t = build_trade(STRATEGY_MAP[key], chain, exps, ctx, cfg)
    assert t is not None, key
    score(t, ctx, cfg)
    assert t.max_loss > 0 and 0 <= t.pop <= 1 and 0 <= t.confidence <= 100
    assert t.entry_low <= t.entry_mid <= t.entry_high + 1e-9
    lo, hi, _ = cfg["dte"]["long_option" if "long" in t.strategy else
                           "debit_spread" if "debit" in t.strategy else
                           "iron_condor" if t.strategy == "iron_condor" else "credit_spread"]
    assert lo * 0.7 <= t.dte <= hi * 1.3
    if t.is_credit:
        assert t.take_profit < t.entry_mid < t.stop
        assert t.max_loss == pytest.approx((t.width - t.entry_mid) * 100, abs=1.0)
    else:
        assert t.stop < t.entry_mid < t.take_profit
    if t.strategy == "bull_put_credit":
        short, long_ = t.legs
        assert short.side == -1 and long_.side == 1 and long_.strike < short.strike < ctx.spot
    if t.strategy == "iron_condor":
        assert t.legs[1].strike < t.legs[0].strike < ctx.spot < t.legs[2].strike < t.legs[3].strike


def test_earnings_inside_expiry_costs_confidence(cfg):
    ctx = _ctx("bull", "high")
    chain, exps = modeled_chain(ctx.spot, 0.55, ctx.today, ctx.r)
    clean = score(build_trade("bull_put_credit", chain, exps, ctx, cfg), ctx, cfg)
    ctx.events = [ctx.today + timedelta(days=d) for d in range(8, 70)]  # every expiry spans one
    dirty = score(build_trade("bull_put_credit", chain, exps, ctx, cfg), ctx, cfg)
    assert dirty.spans_event and dirty.confidence < clean.confidence


def test_scan_end_to_end(cfg, tmp_path, monkeypatch):
    import tslabot.engine as eng
    monkeypatch.setattr(eng, "IV_HISTORY", tmp_path / "iv.csv")
    hist = synthetic_history(seed=2)
    res = scan(FakeProvider(hist, today=date(2026, 1, 6)), cfg, now=datetime(2026, 1, 6, 11, 0, tzinfo=NY), record_iv=False)
    text = format_result(res)
    assert "TSLA" in text and "You place every trade yourself" in text
    if res.best:
        assert res.best.confidence >= cfg["min_confidence"]
        assert "Max loss" in text and res.paper  # no risk limits set yet
    else:
        assert res.reason_no_trade


def test_dedupe(cfg, tmp_path):
    cfg["triggers"]["require"] = False
    hist = synthetic_history(seed=2)
    res = scan(FakeProvider(hist, today=date(2026, 1, 6)), cfg, now=datetime(2026, 1, 6, 11, 0, tzinfo=NY), record_iv=False)
    if res.best is None:
        pytest.skip("no trade on this path")
    from tslabot.alerts import remember
    state = tmp_path / "s.json"
    now = datetime(2026, 1, 6, 11, 0, tzinfo=NY)
    assert should_send(res, cfg, now, state)
    remember(res, now, state)
    assert not should_send(res, cfg, now + timedelta(hours=1), state)
    assert should_send(res, cfg, now + timedelta(hours=30), state)


def test_market_hours():
    assert market_open(datetime(2026, 12, 23, 11, 0, tzinfo=NY))
    assert not market_open(datetime(2026, 12, 26, 11, 0, tzinfo=NY))  # Saturday
    assert not market_open(datetime(2026, 12, 23, 8, 0, tzinfo=NY))


def test_backtest_runs_without_lookahead(cfg):
    hist = synthetic_history(n=900, seed=5)
    fills = run(hist, cfg)
    for f in fills:
        assert f.exit_date > f.entry_date
        assert f.r_mult >= -1.0 - 1e-9
    # Changing the future must not change decisions made before it.
    cut = hist.index[700]
    altered = hist.copy()
    altered.loc[altered.index > cut, ["open", "high", "low", "close"]] *= 1.5
    early = [f for f in fills if pd.Timestamp(f.exit_date) <= cut]
    early_alt = [f for f in run(altered, cfg) if pd.Timestamp(f.exit_date) <= cut]
    assert [(f.entry_date, f.strategy, f.r_mult) for f in early] == \
           [(f.entry_date, f.strategy, f.r_mult) for f in early_alt]


def test_report_renders(cfg):
    text, data = report(synthetic_history(n=900, seed=5), cfg, seeds=3)
    assert "Honest read" in text and "overall" in data
    s = summarize([])
    assert s == {"trades": 0}
