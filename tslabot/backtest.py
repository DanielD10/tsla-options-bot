"""Backtest the live rules on daily TSLA history.

Free sources don't carry historical TSLA option chains, so option prices are modeled with
Black-Scholes. Implied volatility is proxied from realized volatility (TSLA's IV usually sits
a little above realized), with a mild put skew and a bid-ask cost on every fill. That makes
these results an estimate of the rules' logic, not a replay of real fills. In particular the
model has no earnings volatility crush and no real skew changes.

Decisions are made on day t's close with data up to t only, and entries fill at t's close.
One position at a time, exits checked on each later close.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from . import greeks as G
from . import indicators as ind
from . import triggers as trig
from .regime import VolRead, classify_vol, read_trend, strategy_for
from .trades import Context, Trade, build_trade, score

IV_PREMIUM = 1.10   # model IV = blended realized vol x this
SKEW = 0.25         # extra IV per unit of log-moneyness below spot
MIN_TICK = 0.01


def strike_step(spot: float) -> float:
    if spot < 25:
        return 0.5
    if spot < 100:
        return 1.0
    if spot < 250:
        return 2.5
    return 5.0


def model_iv(base: float, spot: float, strike: float) -> float:
    m = math.log(strike / spot)
    return max(0.05, base * (1 - SKEW * m if m < 0 else 1 - 0.5 * SKEW * m))


def half_spread(mid: float) -> float:
    return max(MIN_TICK, min(0.01 * mid + 0.01, 0.5 * mid))


def modeled_chain(spot: float, base_iv: float, today: date, r: float,
                  dte_lo: int = 18, dte_hi: int = 65) -> tuple[pd.DataFrame, list[date]]:
    step = strike_step(spot)
    first_fri = today + timedelta(days=(4 - today.weekday()) % 7)
    exps = [first_fri + timedelta(weeks=w) for w in range(0, 11)]
    exps = [e for e in exps if dte_lo <= (e - today).days <= dte_hi]
    lo, hi = spot * 0.72, spot * 1.32
    strikes = np.arange(math.floor(lo / step) * step, hi + step, step)
    rows = []
    for e in exps:
        T = (e - today).days / 365.0
        for k in strikes:
            iv = model_iv(base_iv, spot, k)
            for kind in ("call", "put"):
                g = G.bs_greeks(spot, float(k), T, r, iv, kind)
                if g.price < MIN_TICK:
                    continue
                hs = half_spread(g.price)
                rows.append((f"", e, kind, float(k), max(MIN_TICK, g.price - hs), g.price + hs,
                             g.price, 500, 2000, iv, g.price, iv, g.delta))
    cols = ["symbol", "expiry", "kind", "strike", "bid", "ask", "last", "volume", "oi", "iv", "mid", "iv_calc", "delta"]
    return pd.DataFrame(rows, columns=cols), exps


def mark(trade: Trade, spot: float, base_iv: float, today: date, r: float, side: str) -> float:
    """Position value per share (positive number) if closed now, including the bid-ask cost."""
    total = 0.0
    for l in trade.legs:
        T = max((l.expiry - today).days, 0) / 365.0
        p = G.bs_price(spot, l.strike, T, r, model_iv(base_iv, spot, l.strike), l.kind)
        hs = half_spread(p) if T > 0 else 0.0
        # closing: sell what we own at the bid, buy back what we sold at the ask
        total += l.side * (p - hs) if l.side > 0 else l.side * (p + hs)
    return -total if trade.is_credit else total


@dataclass
class Fill:
    strategy: str
    entry_date: date
    exit_date: date
    entry: float
    exit: float
    max_loss: float      # per share
    pnl: float           # per share
    r_mult: float        # pnl / max_loss
    reason: str
    confidence: float
    direction: str
    entry_pct_spot: float = 0.0   # premium as a share of the stock price, to translate cost into today's dollars


def _exit_loop(trade: Trade, dfi: pd.DataFrame, start_i: int, base_iv: pd.Series, r: float, cfg: dict):
    entry = trade.entry_high if not trade.is_credit else trade.entry_low  # pay up a little / accept less
    max_loss_ps = trade.max_loss / 100.0
    if trade.is_credit:
        max_loss_ps = trade.width - entry
    else:
        max_loss_ps = entry
    idx = dfi.index
    X = cfg["exits"]
    stop = trade.stop
    long_single = trade.strategy in ("long_call", "long_put", "range_call")
    first = entry * (1 + X.get("long_first_target", 9e9)) if long_single else None
    first_hit = False
    for j in range(start_i + 1, len(dfi)):
        d = idx[j].date()
        s = float(dfi["close"].iloc[j])
        iv = float(base_iv.iloc[j])
        val = mark(trade, s, iv, d, r, "close")
        reason = None
        inv = trade.invalidation
        if inv is not None and trade.invalidation_side == "below" and s < inv:
            reason = "invalidation"
        elif inv is not None and trade.invalidation_side == "above" and s > inv:
            reason = "invalidation"
        elif trade.strategy == "iron_condor" and (s < trade.legs[0].strike or s > trade.legs[2].strike):
            reason = "short strike breached"
        if reason is None:
            if trade.is_credit:
                if val >= trade.stop:
                    reason = "stop"
                elif val <= trade.take_profit:
                    reason = "target"
            else:
                if first is not None and not first_hit and val >= first and first < trade.take_profit:
                    first_hit = True
                    stop = max(stop, entry * (1 + X.get("long_trail_lock", 0.0)))
                if val <= stop:
                    reason = "trail stop" if first_hit else "stop"
                elif val >= trade.take_profit:
                    reason = "target"
        if reason is None and getattr(trade, "range_top", None) and s >= trade.range_top:
            reason = "range top"
        if reason is None and d >= trade.time_exit:
            reason = "time"
        if reason is None and d >= trade.expiry:
            reason = "expiry"
        if reason:
            pnl = (entry - val) if trade.is_credit else (val - entry)
            pnl = max(pnl, -max_loss_ps)
            return j, val, pnl, max_loss_ps, reason, entry
    return None


def run(hist: pd.DataFrame, cfg: dict, start: str | None = None, end: str | None = None,
        r: float = 0.03, flip_direction_seed: int | None = None,
        min_confidence: float | None = None) -> list[Fill]:
    """Walk the history and trade the rules. With flip_direction_seed set, the direction of each
    trade is chosen at random instead (same timing, same structures): the baseline the real
    signal has to beat."""
    df = ind.add_all(hist)
    blended = (0.5 * (df["hv20"] + df["hv60"])).bfill()
    base_iv = blended * IV_PREMIUM
    min_conf = cfg["min_confidence"] if min_confidence is None else min_confidence
    rng = random.Random(flip_direction_seed) if flip_direction_seed is not None else None

    warm = 260
    i0 = warm
    if start:
        i0 = max(warm, int(df.index.searchsorted(pd.Timestamp(start))))
    i_end = len(df) if not end else int(df.index.searchsorted(pd.Timestamp(end)))
    fills: list[Fill] = []
    i = i0
    while i < i_end:
        row = df.iloc[i]
        trend = read_trend(row, cfg)
        iv_now = float(base_iv.iloc[i])
        hv_hist = df["hv20"].iloc[: i].dropna().iloc[-251:]
        rank, pct = ind.rank_and_percentile(pd.concat([hv_hist, pd.Series([iv_now])], ignore_index=True), 252)
        if rank is None:
            i += 1
            continue
        vol = VolRead(iv=iv_now, hv20=float(row["hv20"]), iv_rank=rank, iv_percentile=pct,
                      regime=classify_vol(rank, cfg), source="hv_proxy", iv_hv_ratio=IV_PREMIUM)
        direction = trend.direction
        if cfg["triggers"]["require"] and strategy_for(direction, vol.regime, cfg):
            if not trig.for_direction(trig.find(df.iloc[max(0, i - 59): i + 1]), direction):
                i += 1
                continue
        if rng is not None and direction != "neutral":
            direction = rng.choice(["bull", "bear"])
            trend = type(trend)(**{**trend.__dict__, "direction": direction,
                                   "score": abs(trend.score) * (1 if direction == "bull" else -1)})
        strat = strategy_for(direction, vol.regime, cfg)
        if strat is None:
            i += 1
            continue
        today = df.index[i].date()
        spot = float(row["close"])
        levels = ind.swing_levels(hist.iloc[: i + 1])
        ctx = Context(spot=spot, today=today, r=r, atr=float(row["atr14"]),
                      support=levels["support"], resistance=levels["resistance"],
                      events=[], trend=trend, vol=vol)
        chain, exps = modeled_chain(spot, iv_now, today, r)
        trade = build_trade(strat, chain, exps, ctx, cfg)
        if trade is None:
            i += 1
            continue
        score(trade, ctx, cfg, liquidity_known=False)
        if trade.confidence < min_conf:
            i += 1
            continue
        out = _exit_loop(trade, df, i, base_iv, r, cfg)
        if out is None:
            break
        j, val, pnl, max_loss_ps, reason, entry = out
        fills.append(Fill(strategy=strat, entry_date=today, exit_date=df.index[j].date(),
                          entry=round(entry, 4), exit=round(val, 4), max_loss=round(max_loss_ps, 4),
                          pnl=round(pnl, 4), r_mult=round(pnl / max_loss_ps, 4) if max_loss_ps > 0 else 0.0,
                          reason=reason, confidence=trade.confidence, direction=direction,
                          entry_pct_spot=round(entry / spot, 5)))
        i = j + 1
    return fills


def summarize(fills: list[Fill], risk_per_trade: float = 0.02) -> dict:
    if not fills:
        return {"trades": 0}
    r = np.array([f.r_mult for f in fills])
    wins, losses = r[r > 0], r[r <= 0]
    equity = [1.0]
    for x in r:
        equity.append(equity[-1] * (1 + risk_per_trade * x))
    eq = np.array(equity)
    peak = np.maximum.accumulate(eq)
    dd = float(((eq - peak) / peak).min())
    days = (fills[-1].exit_date - fills[0].entry_date).days or 1
    cagr = eq[-1] ** (365.0 / days) - 1 if eq[-1] > 0 else -1.0
    # bootstrap a 90% interval on expectancy so a small sample isn't oversold
    rng = np.random.default_rng(7)
    boots = [rng.choice(r, size=len(r), replace=True).mean() for _ in range(2000)]
    lo, hi = np.percentile(boots, [5, 95])
    return {
        "trades": int(len(r)),
        "win_rate": float(len(wins) / len(r)),
        "avg_win_R": float(wins.mean()) if len(wins) else 0.0,
        "avg_loss_R": float(losses.mean()) if len(losses) else 0.0,
        "expectancy_R": float(r.mean()),
        "expectancy_R_90ci": [float(lo), float(hi)],
        "profit_factor": float(wins.sum() / -losses.sum()) if len(losses) and losses.sum() < 0 else float("inf"),
        "max_drawdown": dd,
        "cagr_at_2pct_risk": float(cagr),
        "final_equity_multiple": float(eq[-1]),
        "avg_days_held": float(np.mean([(f.exit_date - f.entry_date).days for f in fills])),
    }


def by_strategy(fills: list[Fill]) -> dict[str, dict]:
    out = {}
    for s in sorted({f.strategy for f in fills}):
        out[s] = summarize([f for f in fills if f.strategy == s])
    return out


def report(hist: pd.DataFrame, cfg: dict, split: str | None = None, seeds: int = 20) -> tuple[str, dict]:
    """Full report: all trades, in/out-of-sample halves, per strategy, and the random-direction baseline."""
    fills = run(hist, cfg)
    overall = summarize(fills)
    if split is None and fills:
        split = fills[int(len(fills) * 0.6)].entry_date.isoformat() if len(fills) > 5 else None
    first = summarize([f for f in fills if split and f.entry_date.isoformat() < split])
    second = summarize([f for f in fills if split and f.entry_date.isoformat() >= split])
    strat = by_strategy(fills)
    base = [summarize(run(hist, cfg, flip_direction_seed=s)) for s in range(seeds)]
    base_exp = [b.get("expectancy_R", 0.0) for b in base if b.get("trades")]
    base_win = [b.get("win_rate", 0.0) for b in base if b.get("trades")]
    baseline = {
        "seeds": len(base_exp),
        "expectancy_R_mean": float(np.mean(base_exp)) if base_exp else None,
        "win_rate_mean": float(np.mean(base_win)) if base_win else None,
        "share_of_seeds_beating_signal": float(np.mean([e >= overall.get("expectancy_R", 0) for e in base_exp])) if base_exp else None,
    }
    bh = float(hist["close"].iloc[-1] / hist["close"].iloc[260] - 1) if len(hist) > 261 else None
    data = {"overall": overall, "first_part": first, "second_part": second, "split": split,
            "by_strategy": strat, "random_direction_baseline": baseline,
            "buy_and_hold_return": bh,
            "period": [str(hist.index[260].date()) if len(hist) > 260 else None, str(hist.index[-1].date())],
            "fills": [f.__dict__ for f in fills]}
    return _render(data), data


def _pct(x):
    return "n/a" if x is None else f"{x:.0%}"


def _r(x):
    return "n/a" if x is None else f"{x:+.2f}R"


def _row(name: str, s: dict) -> str:
    if not s.get("trades"):
        return f"| {name} | 0 | | | | | |"
    pf = s["profit_factor"]
    pf_txt = "inf" if pf == float("inf") else f"{pf:.2f}"
    return (f"| {name} | {s['trades']} | {_pct(s['win_rate'])} | {_r(s['expectancy_R'])} "
            f"({_r(s['expectancy_R_90ci'][0])} to {_r(s['expectancy_R_90ci'][1])}) | {pf_txt} | "
            f"{_pct(s['max_drawdown'])} | {_pct(s['cagr_at_2pct_risk'])} |")


def _render(d: dict) -> str:
    o = d["overall"]
    lines = ["# TSLA options rules: backtest", "",
             f"Period: {d['period'][0]} to {d['period'][1]}. Option prices are modeled (see notes), "
             "so treat this as a test of the rules, not of real fills.", "",
             "R = profit or loss as a multiple of the trade's max loss. Drawdown and CAGR assume 2% of the "
             "account risked per trade.", "",
             "| Slice | Trades | Win rate | Expectancy (90% range) | Profit factor | Max drawdown | CAGR |",
             "|---|---|---|---|---|---|---|",
             _row("All trades", o),
             _row(f"Before {d['split']}", d["first_part"]),
             _row(f"From {d['split']}", d["second_part"])]
    for k, s in d["by_strategy"].items():
        lines.append(_row(k, s))
    b = d["random_direction_baseline"]
    lines += ["", "## Does the signal beat a coin flip?",
              f"Same entry days and structures, random direction, {b['seeds']} runs: average expectancy "
              f"{_r(b['expectancy_R_mean'])}, average win rate {_pct(b['win_rate_mean'])}. "
              f"Share of random runs that did as well as the signal: {_pct(b['share_of_seeds_beating_signal'])}.",
              "", f"Buy-and-hold TSLA over the same period: {_pct(d['buy_and_hold_return'])}.", "",
              "## Honest read"]
    lines.append(_verdict(d))
    lines += ["", "## Model limits",
              "- No free source has historical TSLA option chains, so prices come from Black-Scholes with IV "
              f"set to {IV_PREMIUM:.2f}x blended realized volatility and a simple put skew.",
              "- No earnings volatility crush, no intraday stops, fills at the close with a modeled bid-ask cost.",
              "- IV rank here is realized-vol rank, the same proxy the live bot uses until it has 60 days of "
              "real IV snapshots.", ""]
    return "\n".join(lines)


def _verdict(d: dict) -> str:
    o, b = d["overall"], d["random_direction_baseline"]
    if not o.get("trades"):
        return "No trades passed the filters, so there's nothing to judge."
    lo, hi = o["expectancy_R_90ci"]
    parts = []
    if o["trades"] < 40:
        parts.append(f"Only {o['trades']} trades, which is too few to trust any edge.")
    if lo > 0:
        parts.append("Expectancy stays positive across the 90% range.")
    elif hi < 0:
        parts.append("Expectancy is negative across the 90% range: the rules lose money as modeled.")
    else:
        parts.append("The 90% range on expectancy crosses zero, so the edge is not proven.")
    share = b.get("share_of_seeds_beating_signal")
    if share is not None:
        if share <= 0.1:
            parts.append("Direction calls clearly beat random direction.")
        elif share >= 0.4:
            parts.append("Random direction did about as well, so the trend signal adds little on its own; "
                         "most of the result comes from structure and exits.")
        else:
            parts.append("Direction calls beat random direction in most runs, but not decisively.")
    fp, sp = d["first_part"], d["second_part"]
    if fp.get("trades") and sp.get("trades") and (fp["expectancy_R"] > 0) != (sp["expectancy_R"] > 0):
        parts.append("The two halves of the period disagree, so results depend on the market regime.")
    return " ".join(parts)


# ---------------------------------------------------------------- exit-style comparison

def _variant(cfg: dict, **over) -> dict:
    import copy
    c = copy.deepcopy(cfg)
    for path, val in over.items():
        node = c
        keys = path.split(".")
        for k in keys[:-1]:
            node = node[k]
        node[keys[-1]] = val
    return c


def variants(cfg: dict) -> list[tuple[str, dict]]:
    return [
        ("Spreads picked by IV, +60% on long options (old rules)",
         _variant(cfg, mode="all", **{"exits.long_take_profit": 0.60, "exits.long_first_target": 9.0})),
        ("Buy 1 option, sell at +50%",
         _variant(cfg, **{"exits.long_take_profit": 0.50, "exits.long_first_target": 9.0})),
        ("Buy 1 option, hold for +100%, stop -50%",
         _variant(cfg, **{"exits.long_first_target": 9.0})),
        ("Buy 1 option, +50% alert then stop to +25%, target +100% (new default)", cfg),
        ("New default with 0.50 delta (cheaper, more leverage)",
         _variant(cfg, **{"delta.long_option": 0.50})),
        ("New default with no entry trigger required",
         _variant(cfg, **{"triggers.require": False})),
    ]


def compare(hist: pd.DataFrame, cfg: dict) -> tuple[str, dict]:
    spot_now = float(hist["close"].iloc[-1])
    rows, data = [], {}
    for name, c in variants(cfg):
        fills = run(hist, c)
        s = summarize(fills)
        longs = [f for f in fills if f.strategy in ("long_call", "long_put", "range_call")]
        if longs:
            r = np.array([f.r_mult for f in longs])
            s["hit_50pct"] = float((r >= 0.5).mean())
            s["hit_100pct"] = float((r >= 0.95).mean())
            s["worst_pct"] = float(r.min())
            s["cost_today"] = float(np.median([f.entry_pct_spot for f in longs]) * spot_now * 100)
        data[name] = s
        rows.append((name, s))
    lines = ["# Exit styles compared on real TSLA history", "",
             f"Same triggers and data as the main backtest. One contract per trade. For long options, "
             f"R is the return on the premium paid (+1.00R = doubled). Cost is the median premium for one "
             f"contract scaled to today's TSLA price (${spot_now:,.2f}).", "",
             "| Rules | Trades | Win rate | Avg per trade | 90% range | Hit +50% | Hit +100% | Worst | 1 contract costs |",
             "|---|---|---|---|---|---|---|---|---|"]
    for name, s in rows:
        if not s.get("trades"):
            lines.append(f"| {name} | 0 | | | | | | | |")
            continue
        lo, hi = s["expectancy_R_90ci"]
        lines.append(
            f"| {name} | {s['trades']} | {s['win_rate']:.0%} | {s['expectancy_R']:+.2f}R | {lo:+.2f} to {hi:+.2f} | "
            f"{s.get('hit_50pct', 0):.0%} | {s.get('hit_100pct', 0):.0%} | {s.get('worst_pct', 0):+.0%} | "
            f"${s.get('cost_today', 0):,.0f} |")
    lines += ["", "Option prices are modeled with Black-Scholes (see backtest.md for the limits).", ""]
    return "\n".join(lines), data


# ---------------------------------------------------------------- recent-window check

def diagnose(hist: pd.DataFrame, cfg: dict, since: str, r: float = 0.03) -> tuple[str, list[dict]]:
    """Every day since `since` with a fresh bullish trigger: would the bot have alerted, and what would
    one call bought that day have done under the current exits? Ignores the one-trade-at-a-time rule
    so every trigger is shown."""
    df = ind.add_all(hist)
    base_iv = (0.5 * (df["hv20"] + df["hv60"])).bfill() * IV_PREMIUM
    rows = []
    start = int(df.index.searchsorted(pd.Timestamp(since)))
    for i in range(max(start, 260), len(df)):
        row = df.iloc[i]
        bull = trig.for_direction(trig.find(df.iloc[max(0, i - 59): i + 1]), "bull")
        if not bull:
            continue
        trend = read_trend(row, cfg)
        iv_now = float(base_iv.iloc[i])
        hv_hist = df["hv20"].iloc[: i].dropna().iloc[-251:]
        rank, pct = ind.rank_and_percentile(pd.concat([hv_hist, pd.Series([iv_now])], ignore_index=True), 252)
        vol = VolRead(iv=iv_now, hv20=float(row["hv20"]), iv_rank=rank, iv_percentile=pct,
                      regime=classify_vol(rank, cfg), source="hv_proxy", iv_hv_ratio=IV_PREMIUM)
        today, spot = df.index[i].date(), float(row["close"])
        levels = ind.swing_levels(hist.iloc[: i + 1])
        ctx = Context(spot=spot, today=today, r=r, atr=float(row["atr14"]), support=levels["support"],
                      resistance=levels["resistance"], events=[], trend=trend, vol=vol)
        chain, exps = modeled_chain(spot, iv_now, today, r)
        t = build_trade("long_call", chain, exps, ctx, cfg)
        if t is None:
            continue
        score(t, ctx, cfg, liquidity_known=False)
        blocked = []
        if trend.direction != "bull":
            blocked.append(f"trend {trend.direction} (score {trend.score:+.2f}, ADX {trend.adx:.0f})")
        if t.confidence < cfg["min_confidence"]:
            blocked.append(f"confidence {t.confidence:.0f}")
        out = _exit_loop(t, df, i, base_iv, r, cfg)
        entry = t.entry_high
        if out is None:
            j = len(df) - 1
            val = mark(t, float(df["close"].iloc[j]), float(base_iv.iloc[j]), df.index[j].date(), r, "close")
            pnl, reason, exit_d = val - entry, "still open", df.index[j].date()
        else:
            j, val, pnl, _, reason, entry = out
            exit_d = df.index[j].date()
        # best value reached while held, to show how far it ran
        peak = max(mark(t, float(df["close"].iloc[k]), float(base_iv.iloc[k]), df.index[k].date(), r, "close")
                   for k in range(i + 1, j + 1)) if j > i else val
        rows.append({
            "date": str(today), "spot": round(spot, 2), "triggers": [x.name for x in bull],
            "strike": t.legs[0].strike, "expiry": str(t.expiry), "cost": round(entry * 100),
            "bot_alerts": not blocked, "blocked_by": "; ".join(blocked),
            "exit_date": str(exit_d), "exit_reason": reason, "pnl": round(pnl * 100),
            "pct": round(pnl / entry * 100), "peak_pct": round((peak - entry) / entry * 100),
        })
    lines = [f"# Bullish triggers since {since}", "",
             "One call per trigger day under the current exits (+50% first target with the stop raised "
             "to +25%, +100% target, -50% stop). Option prices are modeled, not real fills.", "",
             "| Day | TSLA | Trigger | Call | Cost | Bot alerts? | Result | P&L | Best it got |",
             "|---|---|---|---|---|---|---|---|---|"]
    for x in rows:
        alert = "yes" if x["bot_alerts"] else f"no: {x['blocked_by']}"
        lines.append(f"| {x['date']} | ${x['spot']:,.2f} | {', '.join(x['triggers'])} | ${x['strike']:g} exp {x['expiry']} | "
                     f"${x['cost']:,} | {alert} | {x['exit_reason']} {x['exit_date']} | ${x['pnl']:+,} ({x['pct']:+}%) | "
                     f"{x['peak_pct']:+}% |")
    return "\n".join(lines) + "\n", rows
