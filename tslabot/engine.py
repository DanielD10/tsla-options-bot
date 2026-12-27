"""Live scan: pull data, read the market, build and score the best defined-risk TSLA setup."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from . import indicators as ind
from .config import ROOT, is_live
from .data import Provider
from . import triggers as trig
from .regime import STRATEGY_LABELS, TrendRead, VolRead, pick_strategy, read_trend, read_vol
from .trades import Context, Trade, atm_iv, build_trade, prepare_chain, score, size

NY = ZoneInfo("America/New_York")
IV_HISTORY = ROOT / "data" / "iv_history.csv"

ALTERNATIVES = {
    "long_call": ["bull_call_debit"],
    "long_put": ["bear_put_debit"],
    "bull_call_debit": ["long_call"],
    "bear_put_debit": ["long_put"],
    "bull_put_credit": ["bull_call_debit"],
    "bear_call_credit": ["bear_put_debit"],
}


@dataclass
class ScanResult:
    as_of: datetime
    spot: float
    trend: TrendRead
    vol: VolRead
    expected_move_30d: float
    support: list[float]
    resistance: list[float]
    events: list[date]
    best: Trade | None
    candidates: list[Trade] = field(default_factory=list)
    paper: bool = True
    delayed: bool = True
    reason_no_trade: str = ""
    indicators: dict = field(default_factory=dict)
    triggers: list = field(default_factory=list)      # fresh triggers matching the trend direction
    waiting_on_trigger: bool = False
    chain: object = None                              # prepared chain, reused by the position monitor
    r: float = 0.04
    df: object = None                                 # indicator frame, used by the range setup
    ctx: object = None
    exps: list = field(default_factory=list)
    range: object = None


def market_open(now: datetime | None = None) -> bool:
    now = (now or datetime.now(NY)).astimezone(NY)
    if now.weekday() >= 5:
        return False
    minutes = now.hour * 60 + now.minute
    return 9 * 60 + 45 <= minutes <= 15 * 60 + 55


def load_iv_history(path: Path = IV_HISTORY) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=["date", "iv30", "spot", "hv20"])
    return pd.read_csv(path, parse_dates=["date"])


def save_iv_snapshot(today: date, iv30: float, spot: float, hv20: float, path: Path = IV_HISTORY):
    df = load_iv_history(path)
    df = df[df["date"].dt.date != today] if len(df) else df
    row = pd.DataFrame([{"date": pd.Timestamp(today), "iv30": round(iv30, 4),
                         "spot": round(spot, 2), "hv20": round(hv20, 4)}])
    df = pd.concat([df, row], ignore_index=True).sort_values("date")
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, date_format="%Y-%m-%d")


def scan(provider: Provider, cfg: dict, now: datetime | None = None, record_iv: bool = True) -> ScanResult:
    now = (now or datetime.now(NY)).astimezone(NY)
    today = now.date()

    hist = provider.history(years=5)
    df = ind.add_all(hist)
    last = df.iloc[-1]
    spot = provider.spot() or float(last["close"])
    r = provider.risk_free() or cfg["risk_free_rate"]
    levels = ind.swing_levels(hist)

    exps = sorted(e for e in provider.expirations() if 7 <= (e - today).days <= 70)
    chains = []
    for e in exps:
        try:
            chains.append(prepare_chain(provider.chain(e), spot, today, r))
        except Exception as err:  # one bad expiry shouldn't kill the scan
            print(f"warn: chain {e} failed: {err}")
    chain = pd.concat(chains, ignore_index=True) if chains else pd.DataFrame()

    # 30-day IV from the expiry closest to 30 days out.
    iv30 = None
    if not chain.empty:
        e30 = min(exps, key=lambda e: abs((e - today).days - 30))
        iv30 = atm_iv(chain[chain["expiry"] == e30], spot)
    hv20 = float(last["hv20"])
    if iv30 is None:
        iv30 = hv20 * 1.1
    iv_hist = load_iv_history()
    if record_iv and chains:
        save_iv_snapshot(today, iv30, spot, hv20)

    trend = read_trend(last, cfg)
    vol = read_vol(iv30, hv20, iv_hist["iv30"] if len(iv_hist) else None, df["hv20"], cfg)

    events = sorted(set(provider.earnings_dates()) |
                    {date.fromisoformat(d) for d in cfg["events"].get("extra_event_dates", [])})
    ctx = Context(spot=spot, today=today, r=r, atr=float(last["atr14"]),
                  support=levels["support"], resistance=levels["resistance"],
                  events=events, trend=trend, vol=vol)

    result = ScanResult(
        as_of=now, spot=spot, trend=trend, vol=vol,
        expected_move_30d=spot * iv30 * (30 / 365) ** 0.5,
        support=levels["support"][:3], resistance=levels["resistance"][:3],
        events=[e for e in events if e >= today][:3], best=None,
        paper=not is_live(cfg), delayed=provider.delayed,
        indicators={k: (None if pd.isna(last[k]) else round(float(last[k]), 2)) for k in
                    ["sma20", "sma50", "sma200", "rsi14", "macd", "signal", "hist", "adx", "atr14", "hv20"]},
    )

    result.chain = chain
    result.r = r
    result.df, result.ctx, result.exps = df, ctx, exps
    result.triggers = trig.for_direction(trig.find(df), trend.direction)

    primary = pick_strategy(trend, vol, cfg)
    if primary is None:
        result.reason_no_trade = (
            f"No edge: trend is {trend.direction} and implied volatility is {vol.regime} "
            f"(IV rank {vol.iv_rank:.0f}). Sitting out is the trade."
        )
        return result
    if chain.empty:
        result.reason_no_trade = "No options chain came back from the data source."
        return result

    alts = [] if cfg.get("mode") == "buy_options" else ALTERNATIVES.get(primary, [])
    for strat in [primary] + alts:
        t = build_trade(strat, chain, exps, ctx, cfg)
        if t is not None:
            result.candidates.append(size(score(t, ctx, cfg), cfg))
    result.candidates.sort(key=lambda t: t.confidence, reverse=True)
    if not result.candidates:
        result.reason_no_trade = f"{primary} fits the regime but no contracts passed the liquidity filters."
        return result
    top = result.candidates[0]
    if cfg["triggers"]["require"] and not result.triggers:
        result.waiting_on_trigger = True
        result.reason_no_trade = (
            f"Setup fits ({top.label}, confidence {top.confidence:.0f}) but no entry trigger has fired. "
            f"Watching for {trig.WATCH_FOR[trend.direction]}."
        )
        return result
    if top.confidence >= cfg["min_confidence"]:
        result.best = top
    else:
        result.reason_no_trade = (f"Best setup ({top.label}) scored {top.confidence:.0f}, "
                                  f"under the {cfg['min_confidence']} alert bar.")
    return result


_trend_scan = scan


def scan(provider: Provider, cfg: dict, now: datetime | None = None, record_iv: bool = True) -> ScanResult:
    """Trend rules first; if they find no trade, the range setup gets a look (tslabot/range_setup.py)."""
    from .range_setup import try_range
    res = _trend_scan(provider, cfg, now=now, record_iv=record_iv)
    try_range(res, cfg)
    return res
