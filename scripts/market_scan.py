"""Broad market scan: trend stats and near-the-money option quotes for a list of liquid tickers.

Writes reports/market_scan.json and reports/market_scan.md. Read-only, places nothing.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tslabot.indicators import add_all  # noqa: E402

UNIVERSE = [
    "SPY", "QQQ", "IWM", "DIA", "SMH", "XLF", "XLE", "XLV", "GLD", "SLV", "TLT",
    "NVDA", "AAPL", "MSFT", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "AMD", "NFLX",
    "PLTR", "MU", "ORCL", "CRM", "COIN", "MSTR", "HOOD", "UBER", "LLY", "JPM", "BAC",
    "XOM", "BA", "INTC", "SHOP", "SMCI", "ARM", "TSM", "WMT", "COST", "DIS", "SOFI",
    "RKLB", "APP", "CRWD", "PANW", "NOW", "IBIT",
]
TARGET_DTES = [30, 55]
OUT = Path(__file__).resolve().parents[1] / "reports"


def clean(x):
    if x is None:
        return None
    try:
        if isinstance(x, (float, np.floating)) and (np.isnan(x) or np.isinf(x)):
            return None
    except Exception:
        pass
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.floating,)):
        return round(float(x), 4)
    if isinstance(x, float):
        return round(x, 4)
    if isinstance(x, (pd.Timestamp, datetime, date)):
        return str(x)
    return x


def scan(sym: str, today: date) -> dict:
    t = yf.Ticker(sym)
    h = t.history(period="2y", interval="1d", auto_adjust=True)
    h = h.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna()
    h.index = pd.to_datetime(h.index).tz_localize(None).normalize()
    ind = add_all(h)
    last = ind.iloc[-1]
    c = ind["close"]
    yr = c.iloc[-252:]
    rec = {
        "symbol": sym,
        "last_bar": str(ind.index[-1].date()),
        "close": last["close"],
        "sma20": last["sma20"], "sma50": last["sma50"], "sma200": last["sma200"],
        "rsi14": last["rsi14"], "adx": last["adx"], "plus_di": last["plus_di"], "minus_di": last["minus_di"],
        "macd_hist": last.get("hist", None) if "hist" in ind.columns else None,
        "atr14": last["atr14"], "hv20": last["hv20"], "hv60": last["hv60"],
        "ret_5d": c.pct_change(5).iloc[-1], "ret_20d": last["ret_20d"],
        "ret_60d": c.pct_change(60).iloc[-1], "ret_120d": c.pct_change(120).iloc[-1],
        "ret_252d": c.pct_change(252).iloc[-1],
        "hi_52w": yr.max(), "lo_52w": yr.min(),
        "avg_vol_20d": ind["volume"].iloc[-20:].mean(),
        "last5_close": [round(float(v), 2) for v in c.iloc[-5:]],
    }
    try:
        cal = t.calendar
        ed = cal.get("Earnings Date") if isinstance(cal, dict) else None
        rec["earnings"] = [str(d) for d in ed] if ed else []
    except Exception as e:  # noqa: BLE001
        rec["earnings"] = [f"err: {e}"]
    try:
        exps = [datetime.strptime(x, "%Y-%m-%d").date() for x in t.options]
    except Exception as e:  # noqa: BLE001
        exps = []
        rec["options_error"] = str(e)
    chosen = []
    for tgt in TARGET_DTES:
        if not exps:
            break
        e = min(exps, key=lambda d: abs((d - today).days - tgt))
        if e not in chosen:
            chosen.append(e)
    spot = float(last["close"])
    chains = {}
    for e in chosen:
        try:
            oc = t.option_chain(e.isoformat())
        except Exception as ex:  # noqa: BLE001
            chains[str(e)] = {"error": str(ex)}
            continue
        rows = []
        for kind, df in (("call", oc.calls), ("put", oc.puts)):
            df = df[(df["strike"] >= spot * 0.85) & (df["strike"] <= spot * 1.15)]
            for _, r in df.iterrows():
                rows.append({
                    "k": kind[0], "strike": clean(r["strike"]), "bid": clean(r.get("bid")),
                    "ask": clean(r.get("ask")), "last": clean(r.get("lastPrice")),
                    "vol": clean(r.get("volume")), "oi": clean(r.get("openInterest")),
                    "iv": clean(r.get("impliedVolatility")),
                    "ltd": str(r.get("lastTradeDate"))[:16],
                })
        chains[str(e)] = {"dte": (e - today).days, "rows": rows}
        time.sleep(0.4)
    rec["chains"] = chains
    return {k: clean(v) if not isinstance(v, (dict, list)) else v for k, v in rec.items()}


def main() -> None:
    today = datetime.now(timezone.utc).date()
    out = {"generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "tickers": []}
    for s in UNIVERSE:
        try:
            out["tickers"].append(scan(s, today))
        except Exception as e:  # noqa: BLE001
            out["tickers"].append({"symbol": s, "error": str(e)})
        time.sleep(0.5)
    OUT.mkdir(exist_ok=True)
    (OUT / "market_scan.json").write_text(json.dumps(out, indent=1, default=str))
    lines = [f"# Market scan {out['generated_utc']}", "",
             "| sym | close | 20d | 60d | vs50 | vs200 | RSI | ADX | HV20 | earnings |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in out["tickers"]:
        if "error" in r:
            lines.append(f"| {r['symbol']} | error: {r['error'][:60]} |")
            continue
        def pct(x):
            return f"{x*100:+.1f}%" if isinstance(x, (int, float)) else "-"
        v50 = r["close"] / r["sma50"] - 1 if r.get("sma50") else None
        v200 = r["close"] / r["sma200"] - 1 if r.get("sma200") else None
        lines.append(f"| {r['symbol']} | {r['close']:.2f} | {pct(r['ret_20d'])} | {pct(r['ret_60d'])} | "
                     f"{pct(v50)} | {pct(v200)} | {r['rsi14']:.0f} | {r['adx']:.0f} | {r['hv20']*100:.0f}% | "
                     f"{','.join(r.get('earnings', []))[:24]} |")
    (OUT / "market_scan.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
