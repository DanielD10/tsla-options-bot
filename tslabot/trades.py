"""Turn a regime read into one concrete, defined-risk trade from an options chain, then score it.

The live scanner passes a real chain. The backtest passes a modeled chain with the same columns,
so both go through exactly this code.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from datetime import date, timedelta

import numpy as np
import pandas as pd

from . import greeks as G
from .regime import TrendRead, VolRead, STRATEGY_LABELS


@dataclass
class Leg:
    side: int          # +1 bought, -1 sold
    kind: str          # 'call' / 'put'
    strike: float
    expiry: date
    bid: float
    ask: float
    mid: float
    iv: float
    delta: float
    oi: int
    volume: int
    symbol: str = ""

    @property
    def spread_pct(self) -> float:
        return (self.ask - self.bid) / self.mid if self.mid > 0 else 1.0

    def describe(self) -> str:
        verb = "Buy" if self.side > 0 else "Sell"
        return f"{verb} {self.expiry:%b %d %Y} ${self.strike:g} {self.kind}"


@dataclass
class Trade:
    strategy: str
    legs: list[Leg]
    spot: float
    expiry: date
    dte: int
    is_credit: bool
    entry_mid: float           # positive dollars per share (debit paid or credit received)
    entry_natural: float       # worst-case fill (pay the ask / hit the bid)
    entry_low: float
    entry_high: float
    width: float               # spread width, 0 for single options
    max_loss: float            # per contract, dollars
    max_profit: float | None   # per contract, dollars (None = open-ended)
    breakevens: list[float]
    pop: float                 # probability of profit at expiry (risk-neutral, from IV)
    take_profit: float         # close at this position price (per share)
    stop: float                # close at this position price (per share)
    time_exit: date
    invalidation: float | None # close if TSLA closes beyond this level
    invalidation_side: str     # 'below' / 'above' / 'outside'
    target_underlying: float | None
    reward_risk: float
    liquidity: float           # 0..1
    spans_event: bool
    notes: list[str] = field(default_factory=list)
    confidence: float = 0.0
    confidence_parts: dict = field(default_factory=dict)
    contracts: int | None = None
    first_target: float | None = None   # long options: the +50% level that raises the stop
    range_top: float | None = None      # range calls: sell when TSLA reaches this

    @property
    def label(self) -> str:
        return STRATEGY_LABELS[self.strategy]

    @property
    def key(self) -> str:
        legs = "|".join(f"{l.side}{l.kind[0]}{l.strike:g}" for l in self.legs)
        return f"{self.strategy}:{self.expiry.isoformat()}:{legs}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["label"] = self.label
        d["key"] = self.key
        return d


# ---------------------------------------------------------------- chain preparation

def years_to(expiry: date, today: date) -> float:
    return max((expiry - today).days, 0.5) / 365.0


def prepare_chain(chain: pd.DataFrame, spot: float, today: date, r: float) -> pd.DataFrame:
    """Add mid, our own IV from the mid price, and BS delta. Yahoo's IV column is a fallback only."""
    c = chain.copy()
    c["mid"] = np.where((c["bid"] > 0) & (c["ask"] > 0), (c["bid"] + c["ask"]) / 2.0, np.nan)
    ivs, deltas = [], []
    for row in c.itertuples(index=False):
        T = years_to(row.expiry, today)
        iv = None
        if row.mid == row.mid and row.mid > 0:
            iv = G.implied_vol(float(row.mid), spot, float(row.strike), T, r, row.kind)
        if iv is None and 0.01 < row.iv < 5:
            iv = float(row.iv)
        ivs.append(iv if iv else np.nan)
        deltas.append(G.bs_greeks(spot, float(row.strike), T, r, iv, row.kind).delta if iv else np.nan)
    c["iv_calc"] = ivs
    c["delta"] = deltas
    return c


def liquid(c: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    L = cfg["liquidity"]
    spread = c["ask"] - c["bid"]
    ok = (
        (c["bid"] > 0) & (c["ask"] > c["bid"]) & c["mid"].notna() & c["iv_calc"].notna()
        & (c["oi"] >= L["min_open_interest"])
        & ((spread <= L["max_spread_abs"]) | (spread / c["mid"] <= L["max_spread_pct"]))
    )
    return c[ok]


def atm_iv(c: pd.DataFrame, spot: float) -> float | None:
    """Average of call and put IV at the strike nearest spot."""
    d = c.dropna(subset=["iv_calc"])
    if d.empty:
        return None
    k = d.iloc[(d["strike"] - spot).abs().argsort()].iloc[0]["strike"]
    vals = d[d["strike"] == k]["iv_calc"]
    return float(vals.mean()) if len(vals) else None


def pick_expiry(expirations: list[date], today: date, window: list[int],
                events: list[date]) -> tuple[date | None, bool]:
    lo, hi, target = window
    cands = [e for e in expirations if lo <= (e - today).days <= hi]
    if not cands:
        # nearest expiry to target as a fallback, inside a looser band
        cands = [e for e in expirations if lo * 0.7 <= (e - today).days <= hi * 1.3]
    if not cands:
        return None, False

    def spans(e: date) -> bool:
        return any(today < ev <= e for ev in events)

    clean = [e for e in cands if not spans(e)]
    pool = clean or cands
    best = min(pool, key=lambda e: abs((e - today).days - target))
    return best, spans(best)


def _leg(row, side: int) -> Leg:
    return Leg(side=side, kind=row["kind"], strike=float(row["strike"]), expiry=row["expiry"],
               bid=float(row["bid"]), ask=float(row["ask"]), mid=float(row["mid"]),
               iv=float(row["iv_calc"]), delta=float(row["delta"]), oi=int(row["oi"]),
               volume=int(row["volume"]), symbol=str(row.get("symbol", "")))


def _by_delta(rows: pd.DataFrame, target: float):
    if rows.empty:
        return None
    return rows.iloc[(rows["delta"].abs() - target).abs().argsort()].iloc[0]


# ---------------------------------------------------------------- trade construction

@dataclass
class Context:
    spot: float
    today: date
    r: float
    atr: float
    support: list[float]
    resistance: list[float]
    events: list[date]
    trend: TrendRead
    vol: VolRead


def build_trade(strategy: str, chain: pd.DataFrame, expirations: list[date],
                ctx: Context, cfg: dict) -> Trade | None:
    window_key = {
        "long_call": "long_option", "long_put": "long_option",
        "bull_call_debit": "debit_spread", "bear_put_debit": "debit_spread",
        "bull_put_credit": "credit_spread", "bear_call_credit": "credit_spread",
        "iron_condor": "iron_condor",
    }[strategy]
    expiry, spans_event = pick_expiry(expirations, ctx.today, cfg["dte"][window_key], ctx.events)
    if expiry is None:
        return None
    c = chain[chain["expiry"] == expiry]
    if c.empty:
        return None
    if "iv_calc" not in c.columns:
        c = prepare_chain(c, ctx.spot, ctx.today, ctx.r)
    liq = liquid(c, cfg)
    calls = liq[liq["kind"] == "call"].sort_values("strike")
    puts = liq[liq["kind"] == "put"].sort_values("strike")
    D = cfg["delta"]
    T = years_to(expiry, ctx.today)
    dte = (expiry - ctx.today).days
    iv_ref = atm_iv(c, ctx.spot) or ctx.vol.iv
    em = G.expected_move(ctx.spot, iv_ref, dte)
    notes: list[str] = []
    legs: list[Leg]

    if strategy in ("long_call", "long_put"):
        rows = calls if strategy == "long_call" else puts
        row = _by_delta(rows, D["long_option"])
        if row is None:
            return None
        legs = [_leg(row, +1)]
    elif strategy in ("bull_call_debit", "bear_put_debit"):
        bull = strategy == "bull_call_debit"
        rows = calls if bull else puts
        long_row = _by_delta(rows, D["debit_long"])
        if long_row is None:
            return None
        k1 = float(long_row["strike"])
        target = _directional_target(ctx, em, bull)
        if bull:
            shorts = rows[(rows["strike"] > k1) & (rows["delta"].abs().between(0.15, 0.40))]
        else:
            shorts = rows[(rows["strike"] < k1) & (rows["delta"].abs().between(0.15, 0.40))]
        if shorts.empty:
            return None
        short_row = shorts.iloc[(shorts["strike"] - target).abs().argsort()].iloc[0]
        legs = [_leg(long_row, +1), _leg(short_row, -1)]
    elif strategy in ("bull_put_credit", "bear_call_credit"):
        bull = strategy == "bull_put_credit"
        rows = puts if bull else calls
        pair = _credit_pair(rows, D["credit_short"], bull, ctx, notes)
        if pair is None:
            return None
        legs = [_leg(pair[0], -1), _leg(pair[1], +1)]
    elif strategy == "iron_condor":
        put_pair = _credit_pair(puts, D["condor_short"], True, ctx, notes, outside=ctx.spot - em)
        call_pair = _credit_pair(calls, D["condor_short"], False, ctx, notes, outside=ctx.spot + em)
        if put_pair is None or call_pair is None:
            return None
        legs = [_leg(put_pair[0], -1), _leg(put_pair[1], +1),
                _leg(call_pair[0], -1), _leg(call_pair[1], +1)]
    else:
        return None

    return _finish(strategy, legs, expiry, dte, T, em, spans_event, ctx, cfg, notes)


def _directional_target(ctx: Context, em: float, bull: bool) -> float:
    """Where the move should get to: the next S/R level if it sits within 0.5-1.5 expected moves."""
    if bull:
        for lv in ctx.resistance:
            if 0.5 * em <= lv - ctx.spot <= 1.5 * em:
                return lv
        return ctx.spot + 0.75 * em
    for lv in ctx.support:
        if 0.5 * em <= ctx.spot - lv <= 1.5 * em:
            return lv
    return ctx.spot - 0.75 * em


def _credit_pair(rows: pd.DataFrame, short_delta: float, put_side: bool, ctx: Context,
                 notes: list[str], outside: float | None = None):
    """Short leg near the target delta (and beyond S/R or the expected move when possible),
    long leg chosen for the best credit-to-width ratio among reasonable widths."""
    if rows.empty:
        return None
    if put_side:
        cand = rows[rows["strike"] < ctx.spot]
        level = ctx.support[0] if ctx.support else None
    else:
        cand = rows[rows["strike"] > ctx.spot]
        level = ctx.resistance[0] if ctx.resistance else None
    cand = cand[cand["delta"].abs().between(short_delta * 0.6, short_delta * 1.5)]
    if cand.empty:
        return None
    # Prefer shorts on the far side of support/resistance or the expected-move edge.
    barrier = outside if outside is not None else level
    if barrier is not None:
        beyond = cand[cand["strike"] <= barrier] if put_side else cand[cand["strike"] >= barrier]
        if not beyond.empty:
            cand = beyond
    short = cand.iloc[(cand["delta"].abs() - short_delta).abs().argsort()].iloc[0]
    ks = float(short["strike"])
    # Width near 3.5% of the stock price ($10-15 on TSLA around $300-400). Narrow spreads on a stock
    # that moves this much get stopped out on noise; much wider ones tie up too much risk.
    target_w = max(ctx.spot * 0.035, 1.0)
    max_width = ctx.spot * 0.07
    if put_side:
        longs = rows[(rows["strike"] < ks) & (ks - rows["strike"] <= max_width)]
    else:
        longs = rows[(rows["strike"] > ks) & (rows["strike"] - ks <= max_width)]
    if longs.empty:
        return None
    best, best_score = None, float("inf")
    for _, lr in longs.iterrows():
        width = abs(ks - float(lr["strike"]))
        credit = float(short["mid"]) - float(lr["mid"])
        if width <= 0 or credit <= 0:
            continue
        ratio = credit / width
        # distance from the target width, with a heavy penalty below a 20% credit-to-width ratio
        score_ = abs(width - target_w) / target_w + (2.0 if ratio < 0.20 else 0.0)
        if score_ < best_score:
            best, best_score = lr, score_
    if best is None:
        return None
    return short, best


def _finish(strategy, legs, expiry, dte, T, em, spans_event, ctx: Context, cfg: dict,
            notes: list[str]) -> Trade | None:
    X = cfg["exits"]
    S, r, iv = ctx.spot, ctx.r, ctx.vol.iv
    net_mid = sum(l.side * l.mid for l in legs)
    net_nat = sum(l.ask if l.side > 0 else -l.bid for l in legs)  # pay asks, receive bids
    is_credit = net_mid < 0
    entry = abs(net_mid)
    natural = abs(net_nat)
    if entry <= 0.05:
        return None
    if is_credit:
        entry_low, entry_high = entry - 0.25 * max(entry - natural, 0.0), entry
    else:
        entry_low, entry_high = entry, entry + 0.25 * max(natural - entry, 0.0)

    strikes = [l.strike for l in legs]
    width = 0.0
    if len(legs) == 2:
        width = abs(strikes[0] - strikes[1])
    elif len(legs) == 4:
        width = max(abs(legs[0].strike - legs[1].strike), abs(legs[2].strike - legs[3].strike))

    leg_iv = float(np.nanmean([l.iv for l in legs])) or iv
    invalidation, side, target_u = None, "below", None
    bull = strategy in ("long_call", "bull_call_debit", "bull_put_credit")

    if strategy in ("long_call", "long_put"):
        K = legs[0].strike
        be = K + entry if strategy == "long_call" else K - entry
        pop = G.prob_above(S, be, T, r, leg_iv)
        if strategy == "long_put":
            pop = 1 - pop
        max_loss, max_profit = entry * 100, None
        tp, stop = entry * (1 + X["long_take_profit"]), entry * (1 - X["long_stop"])
        first = entry * (1 + X.get("long_first_target", X["long_take_profit"]))
        target_u = _underlying_for_value(legs[0], tp, T * (2 / 3), r, S)
        first_u = _underlying_for_value(legs[0], first, T * (5 / 6), r, S)
        rr = (tp - entry) / (entry - stop)
        time_exit = expiry - timedelta(days=X["time_exit_dte"])
        breakevens = [be]
    elif strategy in ("bull_call_debit", "bear_put_debit"):
        k1 = legs[0].strike
        be = k1 + entry if strategy == "bull_call_debit" else k1 - entry
        pop = G.prob_above(S, be, T, r, leg_iv)
        if strategy == "bear_put_debit":
            pop = 1 - pop
        max_loss, max_profit = entry * 100, (width - entry) * 100
        if max_profit <= 0:
            return None
        tp = entry + X["spread_take_profit"] * (width - entry)
        stop = entry * (1 - X["debit_stop"])
        target_u = legs[1].strike
        rr = (tp - entry) / (entry - stop)
        time_exit = expiry - timedelta(days=X["debit_time_exit_dte"])
        breakevens = [be]
        if entry / width > 0.65:
            notes.append(f"Debit is {entry / width:.0%} of the width, so the payoff is thin")
    elif strategy in ("bull_put_credit", "bear_call_credit"):
        ks = legs[0].strike
        be = ks - entry if strategy == "bull_put_credit" else ks + entry
        pop = G.prob_above(S, be, T, r, leg_iv)
        if strategy == "bear_call_credit":
            pop = 1 - pop
        max_loss, max_profit = (width - entry) * 100, entry * 100
        if max_loss <= 0:
            return None
        tp = entry * (1 - X["spread_take_profit"])
        stop = entry * X["credit_stop_multiple"]
        rr = (entry - tp) / (stop - entry)
        time_exit = expiry - timedelta(days=X["time_exit_dte"])
        invalidation, side = ks, ("below" if bull else "above")
        breakevens = [be]
        if entry / width < 0.25:
            notes.append(f"Credit is only {entry / width:.0%} of the width")
    else:  # iron condor
        kp, kc = legs[0].strike, legs[2].strike
        lo_be, hi_be = kp - entry, kc + entry
        pop = G.prob_above(S, lo_be, T, r, leg_iv) - G.prob_above(S, hi_be, T, r, leg_iv)
        max_loss, max_profit = (width - entry) * 100, entry * 100
        if max_loss <= 0:
            return None
        tp = entry * (1 - X["spread_take_profit"])
        stop = entry * X["credit_stop_multiple"]
        rr = (entry - tp) / (stop - entry)
        time_exit = expiry - timedelta(days=X["time_exit_dte"])
        invalidation, side = None, "outside"
        breakevens = [lo_be, hi_be]

    if strategy in ("long_call", "bull_call_debit"):
        invalidation = _invalidation(ctx, bull=True)
        side = "below"
    elif strategy in ("long_put", "bear_put_debit"):
        invalidation = _invalidation(ctx, bull=False)
        side = "above"
    first_target = None
    if strategy in ("long_call", "long_put") and X.get("long_first_target", 0) < X["long_take_profit"]:
        first_target = round(first, 2)
        if first_u:
            notes.append(f"First target ${first:.2f} (+{X['long_first_target']:.0%}) comes around TSLA ${first_u:.2f}")
    if time_exit <= ctx.today:
        time_exit = ctx.today + timedelta(days=max(1, dte // 2))

    L = cfg["liquidity"]
    liq = float(np.mean([max(0.0, 1 - min(l.spread_pct, 1.0) / max(L["max_spread_pct"] * 1.5, 1e-9)) for l in legs]))
    return Trade(
        strategy=strategy, legs=legs, spot=S, expiry=expiry, dte=dte, is_credit=is_credit,
        entry_mid=round(entry, 2), entry_natural=round(natural, 2),
        entry_low=round(entry_low, 2), entry_high=round(entry_high, 2), width=width,
        max_loss=round(max_loss, 2), max_profit=None if max_profit is None else round(max_profit, 2),
        breakevens=[round(b, 2) for b in breakevens], pop=float(max(0.0, min(1.0, pop))),
        take_profit=round(tp, 2), stop=round(stop, 2), time_exit=time_exit,
        invalidation=None if invalidation is None else round(invalidation, 2),
        invalidation_side=side, target_underlying=None if target_u is None else round(target_u, 2),
        reward_risk=float(rr), liquidity=liq, spans_event=spans_event, notes=notes,
        first_target=first_target,
    )


def _invalidation(ctx: Context, bull: bool) -> float:
    S, a = ctx.spot, ctx.atr if ctx.atr == ctx.atr and ctx.atr > 0 else ctx.spot * 0.03
    if bull:
        lvl = ctx.support[0] - 0.25 * a if ctx.support else S - 2 * a
        return min(max(lvl, S - 2 * a), S - 0.75 * a)
    lvl = ctx.resistance[0] + 0.25 * a if ctx.resistance else S + 2 * a
    return max(min(lvl, S + 2 * a), S + 0.75 * a)


def _underlying_for_value(leg: Leg, value: float, T_left: float, r: float, spot: float) -> float | None:
    """Stock price at which this single option is worth `value` with T_left years remaining."""
    lo, hi = spot * 0.5, spot * 1.8
    f = lambda s: G.bs_price(s, leg.strike, T_left, r, leg.iv, leg.kind) - value
    if leg.kind == "put":
        lo, hi = hi, lo  # put value falls as stock rises
    try:
        if f(lo) * f(hi) > 0:
            return None
        for _ in range(80):
            m = 0.5 * (lo + hi)
            if f(m) * f(lo) > 0:
                lo = m
            else:
                hi = m
        return 0.5 * (lo + hi)
    except (ValueError, ZeroDivisionError):
        return None


# ---------------------------------------------------------------- scoring

def score(trade: Trade, ctx: Context, cfg: dict, liquidity_known: bool = True) -> Trade:
    """Confidence 0-100. Each part is capped; penalties come off the total."""
    t, v = ctx.trend, ctx.vol
    parts: dict[str, float] = {}
    directional = trade.strategy != "iron_condor"

    # Trend strength (30): how decisive the trend score is; condors want the opposite.
    if directional:
        parts["trend"] = 30 * min(1.0, abs(t.score) / 0.8)
    else:
        parts["trend"] = 30 * max(0.0, 1 - abs(t.score) / 0.35)

    # Momentum (15)
    parts["momentum"] = 15.0 if t.momentum_ok else 4.0
    if not directional:
        parts["momentum"] = 15.0 if 40 <= t.rsi <= 60 else 7.0

    # Volatility fit (15): distance from the regime threshold, in the right direction.
    V = cfg["volatility"]
    if trade.is_credit:
        fit = (v.iv_rank - V["high_iv_rank"]) / 30.0
    elif trade.strategy in ("long_call", "long_put"):
        fit = (V["low_iv_rank"] - v.iv_rank) / 30.0
    else:
        fit = 0.5 - abs(v.iv_rank - (V["low_iv_rank"] + V["high_iv_rank"]) / 2) / 40.0
    parts["vol_fit"] = 15 * max(0.0, min(1.0, 0.5 + fit))

    # Probability of profit (15): 35% -> 0, 75% -> full.
    parts["pop"] = 15 * max(0.0, min(1.0, (trade.pop - 0.35) / 0.40))

    # Payoff shape (10). Credit trades: credit as a share of width, 20% -> 0, 40% -> full.
    # Debit trades: max profit / max loss (or planned reward/risk for single options), 0.5 -> 0, 1.5 -> full.
    if trade.is_credit and trade.width > 0:
        parts["reward_risk"] = 10 * max(0.0, min(1.0, (trade.entry_mid / trade.width - 0.20) / 0.20))
    else:
        rr = (trade.max_profit / trade.max_loss) if trade.max_profit else trade.reward_risk
        parts["reward_risk"] = 10 * max(0.0, min(1.0, (rr - 0.5) / 1.0))

    # Liquidity (10)
    parts["liquidity"] = 10 * (trade.liquidity if liquidity_known else 0.7)

    # Structure vs levels (5)
    lv = 2.5
    if trade.strategy == "bull_put_credit" and ctx.support:
        near = (ctx.spot - ctx.support[0]) / ctx.spot <= 0.10
        lv = 5.0 if trade.legs[0].strike <= ctx.support[0] else (1.0 if near else 3.0)
    elif trade.strategy == "bear_call_credit" and ctx.resistance:
        near = (ctx.resistance[0] - ctx.spot) / ctx.spot <= 0.10
        lv = 5.0 if trade.legs[0].strike >= ctx.resistance[0] else (1.0 if near else 3.0)
    elif trade.strategy in ("long_call", "bull_call_debit") and ctx.resistance:
        room = (ctx.resistance[0] - ctx.spot) / ctx.spot
        lv = 5.0 if room > 0.04 else 1.5
    elif trade.strategy in ("long_put", "bear_put_debit") and ctx.support:
        room = (ctx.spot - ctx.support[0]) / ctx.spot
        lv = 5.0 if room > 0.04 else 1.5
    parts["levels"] = lv

    total = sum(parts.values())
    if trade.spans_event:
        parts["earnings_penalty"] = -cfg["events"]["earnings_penalty"]
        total -= cfg["events"]["earnings_penalty"]
        trade.notes.append("Expiry spans an earnings or event date: expect a volatility drop or a gap")
    if v.source == "hv_proxy":
        parts["proxy_penalty"] = -5
        total -= 5
    trade.confidence = round(max(0.0, min(100.0, total)), 1)
    trade.confidence_parts = {k: round(x, 1) for k, x in parts.items()}
    return trade


def size(trade: Trade, cfg: dict) -> Trade:
    R = cfg["risk"]
    if R.get("contracts_per_trade", 0) > 0:
        trade.contracts = int(R["contracts_per_trade"])
        cap = R.get("max_loss_per_trade", 0)
        if cap > 0 and trade.max_loss * trade.contracts > cap:
            trade.notes.append(f"Max loss ${trade.max_loss * trade.contracts:,.0f} is over your ${cap:,.0f} limit")
        return trade
    if R.get("max_loss_per_trade", 0) > 0 and trade.max_loss > 0:
        trade.contracts = int(min(R.get("max_contracts", 10), math.floor(R["max_loss_per_trade"] / trade.max_loss)))
        if trade.contracts == 0:
            trade.notes.append("One contract risks more than your max loss per trade, so skip it")
    return trade
