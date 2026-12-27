"""Range setup: buy a call near the bottom of a sideways range, sell near the top.

The trend rules sit out when TSLA chops sideways (low ADX), which is most of the time lately:
it swung between roughly $330 and $420 for months. This setup trades exactly that.

Rules (all on daily closes, no future data):
- Range: over the last 60 sessions, the 5th-95th percentile of closes spans 10-40% of price,
  ADX is under 22 (no trend), and price has touched both the bottom and the top zone at least 3 times.
- Entry trigger ("range bounce"): close in the bottom 30% of the range, not more than 3% below its
  floor, RSI dipped to 42 or lower in the last 4 sessions, and today closed up with RSI rising.
- Contract: one call around 0.55 delta, 21-45 days out (target 30).
- Exits: the usual +50% first target (stop then rises to +25%) and +100% target, -50% stop, plus
  sell when TSLA reaches the top of the range, sell if it closes more than half an ATR below the
  range floor (the range broke), and sell with 10 days left.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, replace
from datetime import date

import numpy as np
import pandas as pd

from . import indicators as ind
from .triggers import Trigger
from .trades import Context, Trade, build_trade, score, size

DEFAULTS = {"enabled": True, "lookback": 60, "min_width": 0.10, "max_width": 0.40, "max_adx": 22,
            "entry_zone": 0.30, "min_touches": 3, "rsi_dip": 42, "delta": 0.55, "dte": [21, 45, 30],
            "time_exit_dte": 10}


def settings(cfg: dict) -> dict:
    return {**DEFAULTS, **cfg.get("range", {})}


@dataclass
class Range:
    low: float
    high: float
    width: float     # (high - low) / low
    pos: float       # where today's close sits, 0 = floor, 1 = ceiling
    adx: float
    ok: bool
    why_not: str = ""


def read_range(df: pd.DataFrame, cfg: dict) -> Range | None:
    s = settings(cfg)
    n = s["lookback"]
    if len(df) < n + 1:
        return None
    past = df["close"].iloc[-(n + 1):-1]          # the range is drawn from history before today
    last = df.iloc[-1]
    lo, hi = float(past.quantile(0.05)), float(past.quantile(0.95))
    if hi <= lo:
        return None
    width = (hi - lo) / lo
    pos = (float(last["close"]) - lo) / (hi - lo)
    adx = float(last["adx"]) if last["adx"] == last["adx"] else 99.0
    band = 0.25 * (hi - lo)
    touches_lo = int((past <= lo + band).sum())
    touches_hi = int((past >= hi - band).sum())
    why = []
    if not s["min_width"] <= width <= s["max_width"]:
        why.append(f"range width {width:.0%} outside {s['min_width']:.0%}-{s['max_width']:.0%}")
    if adx >= s["max_adx"]:
        why.append(f"ADX {adx:.0f} says it's trending")
    if touches_lo < s["min_touches"] or touches_hi < s["min_touches"]:
        why.append("hasn't tested both ends of the range enough")
    return Range(lo, hi, width, pos, adx, ok=not why, why_not="; ".join(why))


def bounce(df: pd.DataFrame, rng: Range, cfg: dict) -> Trigger | None:
    s = settings(cfg)
    if not rng.ok or len(df) < 6:
        return None
    last, prev = df.iloc[-1], df.iloc[-2]
    if rng.pos > s["entry_zone"] or float(last["close"]) < rng.low * 0.97:
        return None
    dipped = float(df["rsi14"].iloc[-4:].min()) <= s["rsi_dip"]
    turning = last["close"] > prev["close"] and last["rsi14"] > prev["rsi14"]
    if dipped and turning:
        return Trigger("range_bounce", "range",
                       f"bounced off the bottom of the ${rng.low:,.0f}-${rng.high:,.0f} range "
                       f"(RSI turned up from {float(df['rsi14'].iloc[-4:].min()):.0f})")
    return None


def build(chain: pd.DataFrame, exps: list[date], ctx: Context, rng: Range, cfg: dict,
          liquidity_known: bool = True) -> Trade | None:
    s = settings(cfg)
    c2 = copy.deepcopy(cfg)
    c2["delta"]["long_option"] = s["delta"]
    c2["dte"]["long_option"] = s["dte"]
    c2["exits"]["time_exit_dte"] = s["time_exit_dte"]
    # Levels for the build: the range itself is the support/resistance that matters.
    ctx2 = replace(ctx, support=[rng.low] + [x for x in ctx.support if x < rng.low],
                   resistance=[rng.high] + [x for x in ctx.resistance if x > rng.high])
    t = build_trade("long_call", chain, exps, ctx2, c2)
    if t is None:
        return None
    score(t, ctx2, c2, liquidity_known=liquidity_known)
    # Re-weight the parts that assume a trend: here a flat trend is the point.
    p = t.confidence_parts
    p["trend"] = round(30 * max(0.0, 1 - abs(ctx.trend.score) / 0.6), 1)
    p["momentum"] = 15.0
    room = (rng.high - ctx.spot) / ctx.spot
    p["levels"] = 5.0 if room >= 0.06 else 2.0
    t.confidence = round(max(0.0, min(100.0, sum(p.values()))), 1)
    t.strategy = "range_call"
    atr = ctx.atr if ctx.atr == ctx.atr and ctx.atr > 0 else ctx.spot * 0.03
    t.invalidation = round(rng.low - 0.5 * atr, 2)
    t.invalidation_side = "below"
    t.range_top = round(rng.high, 2)
    t.target_underlying = round(rng.high, 2)
    t.notes.append(f"Range ${rng.low:,.2f}-${rng.high:,.2f}: sell when TSLA gets to the top (${rng.high:,.2f}) "
                   f"even if the option hasn't doubled")
    return size(t, cfg)


def try_range(res, cfg: dict) -> None:
    """Hook for the live scan: if the trend rules found no trade, look for a range bounce."""
    s = settings(cfg)
    if not s["enabled"] or res.best is not None or getattr(res, "df", None) is None:
        return
    if "bull" not in cfg.get("directions", ["bull"]):
        return
    rng = read_range(res.df, cfg)
    if rng is None:
        return
    res.range = rng
    if not rng.ok:
        res.reason_no_trade += f" Range setup: not a clean range ({rng.why_not})."
        return
    trg = bounce(res.df, rng, cfg)
    if trg is None:
        res.reason_no_trade += (f" Range setup: TSLA is in a ${rng.low:,.0f}-${rng.high:,.0f} range, "
                                f"{rng.pos:.0%} of the way up. Watching for a bounce in the bottom "
                                f"{s['entry_zone']:.0%}, below ${rng.low + s['entry_zone'] * (rng.high - rng.low):,.0f}.")
        return
    if res.chain is None or len(res.chain) == 0:
        return
    t = build(res.chain, res.exps, res.ctx, rng, cfg)
    if t is None:
        res.reason_no_trade += " Range bounce fired but no call passed the liquidity filters."
        return
    res.candidates.insert(0, t)
    res.triggers = [trg]
    if t.confidence >= cfg["min_confidence"]:
        res.best = t
        res.waiting_on_trigger = False
        res.reason_no_trade = ""
    else:
        res.reason_no_trade += f" Range bounce fired but the call scored {t.confidence:.0f}."


# ---------------------------------------------------------------- backtest

def _day_context(df, hist, i, base_iv, r, cfg):
    from .backtest import modeled_chain
    from .regime import VolRead, classify_vol, read_trend
    row = df.iloc[i]
    trend = read_trend(row, cfg)
    iv_now = float(base_iv.iloc[i])
    hv_hist = df["hv20"].iloc[:i].dropna().iloc[-251:]
    rank, pct = ind.rank_and_percentile(pd.concat([hv_hist, pd.Series([iv_now])], ignore_index=True), 252)
    if rank is None:
        return None
    vol = VolRead(iv=iv_now, hv20=float(row["hv20"]), iv_rank=rank, iv_percentile=pct,
                  regime=classify_vol(rank, cfg), source="hv_proxy", iv_hv_ratio=1.1)
    today, spot = df.index[i].date(), float(row["close"])
    levels = ind.swing_levels(hist.iloc[: i + 1])
    ctx = Context(spot=spot, today=today, r=r, atr=float(row["atr14"]), support=levels["support"],
                  resistance=levels["resistance"], events=[], trend=trend, vol=vol)
    chain, exps = modeled_chain(spot, iv_now, today, r)
    return ctx, chain, exps


def run(hist: pd.DataFrame, cfg: dict, with_trend: bool = False, since: str | None = None,
        one_at_a_time: bool = True, r: float = 0.03) -> list:
    """Range entries only (or range + the trend rules when with_trend=True), one position at a time."""
    from . import triggers as trig
    from .backtest import IV_PREMIUM, Fill, _exit_loop, mark
    from .regime import strategy_for

    df = ind.add_all(hist)
    base_iv = (0.5 * (df["hv20"] + df["hv60"])).bfill() * IV_PREMIUM
    i = max(260, int(df.index.searchsorted(pd.Timestamp(since))) if since else 260)
    fills = []
    while i < len(df):
        window = df.iloc[max(0, i - 260): i + 1]
        trade, kind = None, None
        if with_trend:
            from .regime import read_trend
            trend = read_trend(df.iloc[i], cfg)
            if strategy_for(trend.direction, "mid", cfg) == "long_call" and \
                    trig.for_direction(trig.find(window.iloc[-60:]), "bull"):
                got = _day_context(df, hist, i, base_iv, r, cfg)
                if got:
                    ctx, chain, exps = got
                    t = build_trade("long_call", chain, exps, ctx, cfg)
                    if t is not None and score(t, ctx, cfg, liquidity_known=False).confidence >= cfg["min_confidence"]:
                        trade, kind = t, "trend"
        if trade is None:
            rng = read_range(window, cfg)
            if rng is not None and rng.ok and bounce(window, rng, cfg):
                got = _day_context(df, hist, i, base_iv, r, cfg)
                if got:
                    ctx, chain, exps = got
                    t = build(chain, exps, ctx, rng, cfg, liquidity_known=False)
                    if t is not None and t.confidence >= cfg["min_confidence"]:
                        trade, kind = t, "range"
        if trade is None:
            i += 1
            continue
        out = _exit_loop(trade, df, i, base_iv, r, cfg)
        spot = float(df["close"].iloc[i])
        if out is None:
            j = len(df) - 1
            val = mark(trade, float(df["close"].iloc[j]), float(base_iv.iloc[j]), df.index[j].date(), r, "close")
            entry = trade.entry_high
            fills.append(Fill(strategy=trade.strategy, entry_date=df.index[i].date(), exit_date=df.index[j].date(),
                              entry=entry, exit=val, max_loss=entry, pnl=val - entry, r_mult=(val - entry) / entry,
                              reason="still open", confidence=trade.confidence, direction=kind,
                              entry_pct_spot=entry / spot))
            break
        j, val, pnl, max_loss_ps, reason, entry = out
        fills.append(Fill(strategy=trade.strategy, entry_date=df.index[i].date(), exit_date=df.index[j].date(),
                          entry=round(entry, 4), exit=round(val, 4), max_loss=round(max_loss_ps, 4),
                          pnl=round(pnl, 4), r_mult=round(pnl / max_loss_ps, 4) if max_loss_ps > 0 else 0.0,
                          reason=reason, confidence=trade.confidence, direction=kind,
                          entry_pct_spot=round(entry / spot, 5)))
        i = (j + 1) if one_at_a_time else (i + 1)
    return fills


VARIANTS = [
    ("Strict (current)", {}),
    ("Looser: ADX < 25, RSI dip 45, bottom 35%, 2 touches",
     {"max_adx": 25, "rsi_dip": 45, "entry_zone": 0.35, "min_touches": 2}),
    ("Loosest: ADX < 30, RSI dip 50, bottom 40%, 2 touches, width to 50%",
     {"max_adx": 30, "rsi_dip": 50, "entry_zone": 0.40, "min_touches": 2, "max_width": 0.50}),
]


def _with(cfg: dict, over: dict) -> dict:
    c = copy.deepcopy(cfg)
    c["range"] = {**settings(cfg), **over}
    return c


def _row(name, fills, spot_now):
    from .backtest import summarize
    closed = [f for f in fills if f.reason != "still open"]
    s = summarize(closed)
    if not s.get("trades"):
        return f"| {name} | 0 | | | | | | |", s
    r = np.array([f.r_mult for f in closed])
    dollars = np.mean([f.r_mult * f.entry_pct_spot * spot_now * 100 for f in closed])
    lo, hi = s["expectancy_R_90ci"]
    return (f"| {name} | {s['trades']} | {s['win_rate']:.0%} | {s['expectancy_R']:+.2f}R | "
            f"{lo:+.2f} to {hi:+.2f} | {(r >= 0.5).mean():.0%} | {(r >= 0.95).mean():.0%} | ${dollars:+,.0f} |"), s


def day_log(hist: pd.DataFrame, cfg: dict, since: str) -> list[dict]:
    """Every session since `since` where TSLA sat in the bottom 40% of its 60-day range, and why the
    strict rules did or didn't fire."""
    df = ind.add_all(hist)
    out = []
    for i in range(int(df.index.searchsorted(pd.Timestamp(since))), len(df)):
        w = df.iloc[max(0, i - 260): i + 1]
        rng = read_range(w, cfg)
        if rng is None or rng.pos > 0.40:
            continue
        trg = bounce(w, rng, cfg)
        out.append({"date": str(df.index[i].date()), "close": round(float(w["close"].iloc[-1]), 2),
                    "range": f"{rng.low:,.0f}-{rng.high:,.0f}", "pos": round(rng.pos, 2),
                    "adx": round(rng.adx, 1), "rsi_low4": round(float(w["rsi14"].iloc[-4:].min()), 1),
                    "up_day": bool(w["close"].iloc[-1] > w["close"].iloc[-2]),
                    "range_ok": rng.ok, "why_not": rng.why_not, "fires": trg is not None})
    return out


def report(hist: pd.DataFrame, cfg: dict, recent_since: str) -> tuple[str, dict]:
    from .backtest import run as trend_run

    spot_now = float(hist["close"].iloc[-1])
    data = {}
    head = ["| Rules | Trades | Win rate | Avg per trade | 90% range | Hit +50% | Doubled | Avg $ per trade |",
            "|---|---|---|---|---|---|---|---|"]
    lines = ["# Range setup: backtest on real TSLA history", "",
             "One call per trade, one trade at a time. R is the return on the premium paid (+1.00R = doubled). "
             f"Dollar figures are for one contract scaled to today's TSLA price (${spot_now:,.2f}). "
             "Option prices are modeled, not real fills.", "", "## Full history (about 11 years)", ""] + head
    row, data["Trend calls only (current bot)"] = _row("Trend calls only (current bot)", trend_run(hist, cfg), spot_now)
    lines.append(row)
    recent_sets = {}
    for name, over in VARIANTS:
        c = _with(cfg, over)
        row, data[f"Range only: {name}"] = _row(f"Range only: {name}", run(hist, c), spot_now)
        lines.append(row)
        row, data[f"Trend + range: {name}"] = _row(f"Trend + range: {name}", run(hist, c, with_trend=True), spot_now)
        lines.append(row)
        recent_sets[name] = run(hist, c, with_trend=True, since=recent_since)

    lines += ["", f"## Trades since {recent_since} (trend + range, one at a time)", ""]
    for name, fills in recent_sets.items():
        lines.append(f"**{name}**")
        if not fills:
            lines += ["None.", ""]
            continue
        lines += ["| Bought | Setup | Exit | Why | Result | P&L on 1 contract |", "|---|---|---|---|---|---|"]
        total = 0
        for f in fills:
            usd = round(f.pnl * 100)
            total += usd
            lines.append(f"| {f.entry_date} | {f.direction} | {f.exit_date} | {f.reason} | {f.r_mult:+.0%} | ${usd:+,} |")
        lines += [f"Total: ${total:+,} on one contract per trade.", ""]
        data[f"recent: {name}"] = [f.__dict__ for f in fills]

    log = day_log(hist, cfg, recent_since)
    data["day_log"] = log
    lines += [f"## Days since {recent_since} in the bottom 40% of the range (strict rules)", "",
              "| Day | TSLA | Range | Position | ADX | RSI low (4d) | Up day | Fires? | Why not |",
              "|---|---|---|---|---|---|---|---|---|"]
    for d in log:
        lines.append(f"| {d['date']} | ${d['close']:,.2f} | ${d['range']} | {d['pos']:.0%} | {d['adx']} | "
                     f"{d['rsi_low4']} | {'yes' if d['up_day'] else 'no'} | {'yes' if d['fires'] else 'no'} | "
                     f"{d['why_not'] or ('no RSI dip or no up day' if not d['fires'] else '')} |")
    return "\n".join(lines) + "\n", data
