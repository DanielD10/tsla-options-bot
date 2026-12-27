"""Daily market-wide setup scan: python -m tslabot.market [--notify] [--market-hours-only]

Checks every ticker in market.toml for the momentum_call and trend_call setups on daily bars,
picks one liquid call per hit, and alerts the best few (GitHub issue labeled alert + market-scan,
plus ntfy / Discord when configured). Alerts only: nothing here places an order.

History check (reports from the market-scan branch, 12 years of 55 large stocks, modeled
option prices): an at-the-money call on these setups touched +50% about 37% of the time,
+100% about 21%, and about half hit the -50% stop. Average trade about +3%. Thin edge.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
import tomllib
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from . import config
from . import greeks as G
from . import indicators as ind
from .config import ROOT
from .engine import NY, market_open

MARKET_CFG = ROOT / "market.toml"
STATE = ROOT / "data" / "market_alert_state.json"
REPORTS = ROOT / "reports"
R_DEFAULT = 0.045

HISTORY_NOTE = ("History check on 12 years of 55 large stocks (modeled prices): calls on this kind "
                "of setup touched +50% about 37% of the time, +100% about 21%, and about half hit "
                "the -50% stop. Treat it as close to a coin flip with a small edge.")


def near_close(now: datetime) -> bool:
    now = now.astimezone(NY)
    return now.weekday() < 5 and 15 * 60 <= now.hour * 60 + now.minute < 16 * 60


def load_market_cfg(path: Path = MARKET_CFG) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


# ---------------------------------------------------------------- setups

def detect(d: pd.DataFrame) -> dict[str, pd.Series]:
    """d is add_all() output. Same rules the history check used."""
    c = d["close"]
    hi20 = c.rolling(20).max()
    hi252 = c.rolling(252, min_periods=200).max()
    return {
        "momentum_call": (c > d["sma20"]) & (d["sma20"] > d["sma50"]) & (d["ret_20d"] >= 0.12)
                         & d["rsi14"].between(60, 76) & (c >= 0.97 * hi252),
        "trend_call": (c > d["sma20"]) & (d["sma20"] > d["sma50"]) & (c > d["sma200"])
                      & d["ret_20d"].between(0.08, 0.40) & d["rsi14"].between(58, 75)
                      & (d["adx"] >= 20) & (c >= 0.98 * hi20),
    }


SETUP_TEXT = {
    "momentum_call": "uptrend leader near its 52-week high after a 12%+ month",
    "trend_call": "strong month above rising 20/50/200-day averages, at a 20-day high",
}


def setup_score(row: pd.Series) -> float:
    """Rank hits: stronger month and trend, penalty as RSI nears overbought."""
    s = 100 * min(float(row["ret_20d"]), 0.40) + 0.5 * float(row["adx"])
    s -= max(0.0, float(row["rsi14"]) - 70) * 2
    return round(s, 1)


# ---------------------------------------------------------------- contract pick

@dataclass
class Pick:
    symbol: str
    setup: str
    score: float
    spot: float
    expiry: date
    dte: int
    strike: float
    bid: float
    ask: float
    oi: int
    iv: float
    earnings: date | None
    spans_earnings: bool
    cost: float = 0.0
    breakeven: float = 0.0
    first_target: float = 0.0
    full_target: float = 0.0
    stop: float = 0.0
    time_exit: date | None = None
    move_for_50_in_14d: float | None = None
    stats: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.symbol}-{self.expiry}-{self.strike:g}C"


def choose_expiry(exps: list[date], today: date, dte: list[int], earnings: date | None,
                  prefer_before_earnings: bool = True) -> date | None:
    lo, hi, tgt = dte
    ok = [e for e in exps if lo <= (e - today).days <= hi]
    if not ok:
        return None
    if prefer_before_earnings and earnings and earnings > today:
        before = [e for e in ok if e < earnings]
        if before:
            return max(before)
    return min(ok, key=lambda e: abs((e - today).days - tgt))


def choose_strike(chain: pd.DataFrame, spot: float, liq: dict, max_steps: int = 2) -> pd.Series | None:
    """chain: calls with strike, bid, ask, openInterest. First strike at/above spot that passes
    liquidity, trying up to max_steps more strikes."""
    calls = chain[chain["strike"] >= spot].sort_values("strike").head(max_steps + 1)
    for _, r in calls.iterrows():
        bid, ask = float(r.get("bid") or 0), float(r.get("ask") or 0)
        oi = 0 if pd.isna(r.get("openInterest")) else int(r.get("openInterest") or 0)
        if bid <= 0 or ask <= 0 or ask < bid:
            continue
        mid = (bid + ask) / 2
        if (ask - bid) / mid > liq["max_spread_pct"] or oi < liq["min_open_interest"]:
            continue
        return r
    return None


def price_pick(p: Pick, exits: dict, today: date, r: float = R_DEFAULT) -> Pick:
    p.cost = round(p.ask * 100, 2)
    p.breakeven = round(p.strike + p.ask, 2)
    p.first_target = round(p.ask * (1 + exits["long_first_target"]), 2)
    p.full_target = round(p.ask * (1 + exits["long_take_profit"]), 2)
    p.stop = round(p.ask * (1 - exits["long_stop"]), 2)
    p.time_exit = p.expiry - timedelta(days=exits["time_exit_dte"])
    T14 = max((p.expiry - today).days - 14, 1) / 365
    lo, hi = p.spot * 0.8, p.spot * 1.6
    if G.bs_price(hi, p.strike, T14, r, p.iv, "call") >= p.first_target:
        for _ in range(60):
            m = (lo + hi) / 2
            if G.bs_price(m, p.strike, T14, r, p.iv, "call") >= p.first_target:
                hi = m
            else:
                lo = m
        p.move_for_50_in_14d = round(hi, 2)
    return p


# ---------------------------------------------------------------- data

def _history(t) -> pd.DataFrame:
    h = t.history(period="2y", interval="1d", auto_adjust=True)
    h = h.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna()
    h.index = pd.to_datetime(h.index).tz_localize(None).normalize()
    return h


def _earnings(t, today: date) -> date | None:
    try:
        cal = t.calendar
        ed = cal.get("Earnings Date") if isinstance(cal, dict) else None
        dates = sorted(pd.Timestamp(x).date() for x in (ed or []))
        future = [x for x in dates if x >= today]
        return future[0] if future else None
    except Exception:  # noqa: BLE001
        return None


def scan_symbol(sym: str, mcfg: dict, exits: dict, today: date, yf) -> tuple[Pick | None, dict]:
    t = yf.Ticker(sym)
    d = ind.add_all(_history(t))
    last = d.iloc[-1]
    hits = [name for name, m in detect(d).items() if name in mcfg["setups"] and bool(m.iloc[-1])]
    info = {"symbol": sym, "close": round(float(last["close"]), 2), "ret_20d": round(float(last["ret_20d"]), 4),
            "rsi14": round(float(last["rsi14"]), 1), "adx": round(float(last["adx"]), 1), "setups": hits}
    if not hits:
        return None, info
    setup = "momentum_call" if "momentum_call" in hits else hits[0]
    earnings = _earnings(t, today)
    exps = [datetime.strptime(x, "%Y-%m-%d").date() for x in t.options]
    ccfg = mcfg["contract"]
    exp = choose_expiry(exps, today, ccfg["dte"], earnings, ccfg.get("prefer_before_earnings", True))
    if exp is None:
        info["skip"] = "no expiry in range"
        return None, info
    calls = t.option_chain(exp.isoformat()).calls
    spot = float(last["close"])
    row = choose_strike(calls, spot, mcfg["liquidity"], ccfg.get("max_otm_steps", 2))
    if row is None:
        info["skip"] = "no liquid strike (no bids, wide spread or low open interest)"
        return None, info
    bid, ask = float(row["bid"]), float(row["ask"])
    T = max((exp - today).days, 1) / 365
    iv = G.implied_vol((bid + ask) / 2, spot, float(row["strike"]), T, R_DEFAULT, "call") \
        or float(row.get("impliedVolatility") or 0.4)
    p = Pick(symbol=sym, setup=setup, score=setup_score(last), spot=round(spot, 2), expiry=exp,
             dte=(exp - today).days, strike=float(row["strike"]), bid=bid, ask=ask,
             oi=int(row.get("openInterest") or 0), iv=round(iv, 4), earnings=earnings,
             spans_earnings=bool(earnings and earnings <= exp), stats=info)
    return price_pick(p, exits, today), info


# ---------------------------------------------------------------- alerts

def format_pick(p: Pick, as_of: datetime) -> str:
    lines = [
        f"### BUY ALERT (market scan): {p.symbol} {p.expiry:%b %d} ${p.strike:g} call",
        f"{p.symbol} ${p.spot:,.2f} at {as_of:%b %d %I:%M %p} ET (quotes about 15 min delayed)",
        "",
        f"**Setup:** {SETUP_TEXT[p.setup]}. Up {p.stats['ret_20d']:+.0%} in 20 days, RSI {p.stats['rsi14']:.0f}, "
        f"ADX {p.stats['adx']:.0f}.",
        f"- Contract: buy 1 {p.symbol} {p.expiry:%b %d} ${p.strike:g} call ({p.dte} days), bid ${p.bid:.2f} / ask ${p.ask:.2f}, "
        f"open interest {p.oi:,}, IV {p.iv:.0%}.",
        f"- Entry: limit order, don't pay more than ${p.ask:.2f} (${p.cost:,.0f} per contract). Max loss ${p.cost:,.0f}.",
        f"- First target: ${p.first_target:.2f} (+50%)"
        + (f", roughly {p.symbol} ${p.move_for_50_in_14d:,.2f} within two weeks" if p.move_for_50_in_14d else "") + ".",
        f"- Full target: ${p.full_target:.2f} (+100%). Stop: ${p.stop:.2f} (-50%).",
        f"- Time exit: close by {p.time_exit:%b %d} if neither has hit. Breakeven at expiry ${p.breakeven:,.2f}.",
    ]
    if p.earnings:
        if p.spans_earnings:
            lines.append(f"- Earnings {p.earnings:%b %d} falls before expiry: sell before the report.")
        else:
            lines.append(f"- Earnings {p.earnings:%b %d}, after this expiry.")
    lines += ["", f"_{HISTORY_NOTE}_",
              "_This scan doesn't track the trade after the alert. Alert only: you place every trade yourself. "
              "Not financial advice._"]
    return "\n".join(lines)


def load_state(path: Path = STATE) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def fresh(picks: list[Pick], state: dict, today: date, cooldown_days: int, limit: int) -> list[Pick]:
    out = []
    for p in sorted(picks, key=lambda x: -x.score):
        last = state.get(p.symbol)
        if last and (today - date.fromisoformat(last)).days < cooldown_days:
            continue
        out.append(p)
        if len(out) >= limit:
            break
    return out


def deliver(p: Pick, text: str) -> list[str]:
    import os

    import requests

    from .alerts import send_discord, send_ntfy
    title = f"BUY: {p.symbol} {p.expiry:%b %d} ${p.strike:g} call (market scan)"
    sent = []
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if token and repo:
        r = requests.post(f"https://api.github.com/repos/{repo}/issues",
                          headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                          json={"title": title, "body": text, "labels": ["alert", "market-scan"]}, timeout=15)
        if r.ok:
            sent.append("github_issue")
    if send_ntfy(title, text):
        sent.append("ntfy")
    if send_discord(text):
        sent.append("discord")
    return sent


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tslabot.market", description="market-wide setup scan (alerts only)")
    ap.add_argument("--notify", action="store_true", help="send alerts for new setups")
    ap.add_argument("--market-hours-only", action="store_true")
    ap.add_argument("--near-close", action="store_true",
                    help="only run on a weekday between 3:00 and 4:00 PM New York time")
    args = ap.parse_args(argv)

    import yfinance as yf

    now = datetime.now(NY)
    if args.market_hours_only and not market_open(now):
        print("Market closed; skipping market scan.")
        return 0
    if args.near_close and not near_close(now):
        print("Not in the 3-4 PM New York window; skipping market scan.")
        return 0
    today = now.date()
    mcfg = load_market_cfg()
    exits = config.load()["exits"]
    picks, rows = [], []
    for sym in mcfg["universe"]:
        try:
            p, info = scan_symbol(sym, mcfg, exits, today, yf)
        except Exception as e:  # noqa: BLE001
            p, info = None, {"symbol": sym, "error": str(e)[:200]}
        rows.append(info)
        if p:
            picks.append(p)
        time.sleep(0.3)
    state = load_state()
    send = fresh(picks, state, today, mcfg["cooldown_days"], mcfg["max_alerts_per_day"])

    REPORTS.mkdir(exist_ok=True)
    md = [f"# Market scan {now:%Y-%m-%d %H:%M} ET", "",
          f"{len(picks)} setup(s) with a liquid call; {len(send)} new after the {mcfg['cooldown_days']}-day cooldown.", ""]
    for p in sorted(picks, key=lambda x: -x.score):
        md.append(f"- {p.symbol} ({p.setup}, score {p.score}): {p.expiry:%b %d} ${p.strike:g} call at ${p.ask:.2f}")
    md += ["", "| sym | close | 20d | RSI | ADX | setups | note |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['symbol']} | {r.get('close', '-')} | {r.get('ret_20d', 0):+.1%} | {r.get('rsi14', '-')} | "
                  f"{r.get('adx', '-')} | {', '.join(r.get('setups', []))} | {r.get('skip') or r.get('error', '')} |")
    for p in send:
        md += ["", format_pick(p, now)]
    (REPORTS / "market_latest.md").write_text("\n".join(md) + "\n")
    (REPORTS / "market_latest.json").write_text(json.dumps(
        {"as_of": now.isoformat(), "picks": [asdict(p) for p in picks], "rows": rows}, indent=1, default=str))
    print("\n".join(md))

    if args.notify:
        for p in send:
            sent = deliver(p, format_pick(p, now))
            state[p.symbol] = today.isoformat()
            print(f"{p.symbol}: sent via {', '.join(sent) or 'nothing configured'}")
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(state, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
