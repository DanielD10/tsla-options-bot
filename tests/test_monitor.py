from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from tslabot import indicators as ind
from tslabot import positions as P
from tslabot import triggers as trig
from tslabot.backtest import modeled_chain
from tslabot.engine import NY, scan
from tslabot.regime import STRATEGY_MAP
from tslabot.trades import build_trade, prepare_chain, score

from .conftest import FakeProvider, synthetic_history
from .test_engine import _ctx


def _frame(closes, vol_last=1.0):
    n = len(closes)
    c = pd.Series(closes, index=pd.bdate_range("2024-01-01", periods=n), dtype=float)
    df = pd.DataFrame({"open": c.shift(1).fillna(c.iloc[0]), "high": c * 1.01, "low": c * 0.99,
                       "close": c, "volume": 1e8})
    df.iloc[-1, df.columns.get_loc("volume")] = 1e8 * vol_last
    return ind.add_all(df)


def test_breakout_trigger_fires_on_heavy_volume():
    closes = list(np.linspace(200, 230, 80)) + [230] * 20 + [245]
    names = {t.name for t in trig.find(_frame(closes, vol_last=2.0))}
    assert "breakout" in names
    names_quiet = {t.name for t in trig.find(_frame(closes, vol_last=1.0))}
    assert "breakout" not in names_quiet


def test_breakdown_trigger():
    closes = list(np.linspace(300, 260, 80)) + [260] * 20 + [245]
    assert "breakdown" in {t.name for t in trig.find(_frame(closes, vol_last=2.0))}


def test_scan_waits_for_trigger_and_says_what_it_watches(cfg, tmp_path, monkeypatch):
    import tslabot.engine as eng
    monkeypatch.setattr(eng, "IV_HISTORY", tmp_path / "iv.csv")
    for seed in range(1, 15):
        res = scan(FakeProvider(synthetic_history(seed=seed), today=date(2026, 1, 6)), cfg,
                   now=datetime(2026, 1, 6, 11, 0, tzinfo=NY), record_iv=False)
        if res.waiting_on_trigger:
            assert res.best is None and "Watching for" in res.reason_no_trade
            return
        if res.best:
            assert res.triggers  # an alert always carries the trigger that fired
    pytest.skip("no waiting case in these paths")


def _position(cfg, tmp_path, strategy="long_call"):
    key = next(k for k, v in STRATEGY_MAP.items() if v == strategy)
    ctx = _ctx(*key)
    chain, exps = modeled_chain(ctx.spot, 0.55, ctx.today, ctx.r)
    t = score(build_trade(strategy, chain, exps, ctx, cfg), ctx, cfg)
    path = tmp_path / "positions.json"
    now = datetime.combine(ctx.today, datetime.min.time()).replace(hour=11, tzinfo=NY)
    pos = P.open_from_alert(t, now, issue_number=None, path=path)
    return ctx, t, pos, path


class ChainProvider:
    def __init__(self, spot, iv, today):
        self.c, _ = modeled_chain(spot, iv, today, 0.04, dte_lo=0, dte_hi=90)

    def chain(self, exp):
        return self.c[self.c["expiry"] == exp].drop(columns=["mid", "iv_calc", "delta"])


@pytest.mark.parametrize("move,expect", [(1.25, "target"), (0.90, "stop"), (1.0, None)])
def test_long_call_monitor_calls_the_exit(cfg, tmp_path, move, expect):
    ctx, t, pos, path = _position(cfg, tmp_path)
    day = ctx.today + timedelta(days=3)
    spot = ctx.spot * move
    now = datetime.combine(day, datetime.min.time()).replace(hour=11, tzinfo=NY)
    res = P.monitor(ChainProvider(spot, 0.55, day), None, spot, now, 0.04, cfg, path=path,
                    read_comments=False)
    reasons = [r for _, r, _ in res.exits]
    if expect is None:
        assert reasons == [] and P.load(path)[0]["status"] == "watching"
    else:
        assert reasons == [expect] and P.load(path)[0]["status"] == "exit_alerted"
        pos_, reason, mark = res.exits[0]
        text = P.format_exit(pos_, mark, reason, spot, now)
        assert "Sell to close" in text and "SELL / CLOSE" in text


def test_credit_spread_monitor_and_time_exit(cfg, tmp_path):
    ctx, t, pos, path = _position(cfg, tmp_path, "bull_put_credit")
    day = date.fromisoformat(pos["time_exit"])
    now = datetime.combine(day, datetime.min.time()).replace(hour=11, tzinfo=NY)
    res = P.monitor(ChainProvider(ctx.spot, 0.55, day), None, ctx.spot, now, 0.04, cfg, path=path,
                    read_comments=False)
    assert res.exits and res.exits[0][1] in ("target", "time")
    text = P.format_exit(res.exits[0][0], res.exits[0][2], res.exits[0][1], ctx.spot, now)
    assert "Buy to close" in text and "Sell to close" in text


def test_invalidation_only_checked_at_end_of_day(cfg, tmp_path):
    ctx, t, pos, path = _position(cfg, tmp_path)
    spot = pos["invalidation"] - 0.5
    day = ctx.today + timedelta(days=1)
    mark = {"mid": t.entry_mid, "natural": t.entry_mid}  # price unchanged, so only the level can trigger
    noon = datetime.combine(day, datetime.min.time()).replace(hour=12, tzinfo=NY)
    late = noon.replace(hour=15, minute=30)
    assert P.check_exit(pos, mark, spot, noon, cfg) is None
    assert P.check_exit(pos, mark, spot, late, cfg) == "invalidation"


def test_fill_comment_moves_the_exit_levels(cfg, tmp_path):
    ctx, t, pos, path = _position(cfg, tmp_path)
    tp0, _ = P.exit_levels(pos, cfg)
    pos["fill"] = round(pos["alert_mid"] * 1.1, 2)
    tp1, _ = P.exit_levels(pos, cfg)
    assert tp1 > tp0
    assert P.FILL_RE.match("filled 4.35 x3").groups() == ("4.35", "3")
    assert P.SKIP_RE.match("skip") and P.CLOSED_RE.match("closed 6.10").group(1) == "6.10"


def test_first_target_then_trailing_stop(cfg, tmp_path):
    ctx, t, pos, path = _position(cfg, tmp_path)
    day1 = ctx.today + timedelta(days=3)
    up = ctx.spot * 1.12
    now1 = datetime.combine(day1, datetime.min.time()).replace(hour=11, tzinfo=NY)
    r1 = P.monitor(ChainProvider(up, 0.55, day1), None, up, now1, 0.04, cfg, path=path, read_comments=False)
    assert r1.first_targets and not r1.exits
    saved = P.load(path)[0]
    assert saved["first_target_hit"] and saved["status"] == "watching"
    _, stop = P.exit_levels(saved, cfg)
    assert stop > P.entry_basis(saved)  # stop now locks in a gain
    # falls back: the raised stop calls the exit
    day2 = day1 + timedelta(days=2)
    back = ctx.spot * 1.01
    now2 = now1.replace(day=day2.day, month=day2.month, year=day2.year)
    r2 = P.monitor(ChainProvider(back, 0.55, day2), None, back, now2, 0.04, cfg, path=path, read_comments=False)
    assert [r for _, r, _ in r2.exits] == ["trail stop"]


def test_buy_options_mode_only_buys_calls_or_puts(cfg):
    from tslabot.regime import strategy_for
    assert strategy_for("bull", "high", cfg) == "long_call"
    assert strategy_for("bear", "low", cfg) is None  # calls only
    assert strategy_for("bear", "low", {**cfg, "directions": ["bull", "bear"]}) == "long_put"
    assert strategy_for("neutral", "high", cfg) is None
    cfg2 = {**cfg, "mode": "all", "directions": ["bull", "bear"]}
    assert strategy_for("bull", "high", cfg2) == "bull_put_credit"
