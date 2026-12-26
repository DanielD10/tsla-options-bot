"""History check for today's setup types, plus full near-the-money chains for the shortlist.

Option prices in the study are modeled with Black-Scholes (IV = 1.10 x blended HV20/HV60,
plus a 2% round-trip cost), so this estimates how the setups behaved, not real fills.
Writes reports/setup_study.json and reports/setup_study.md.
"""
from __future__ import annotations

import json
import math
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tslabot.greeks import bs_price  # noqa: E402
from tslabot.indicators import add_all  # noqa: E402

HIST_UNIVERSE = [
    "SPY", "QQQ", "IWM", "DIA", "SMH", "XLF", "XLE", "XLV", "GLD",
    "NVDA", "AAPL", "MSFT", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "AMD", "NFLX",
    "PLTR", "MU", "ORCL", "CRM", "COIN", "UBER", "LLY", "JPM", "BAC", "XOM", "BA", "INTC",
    "SHOP", "TSM", "WMT", "COST", "DIS", "APP", "CRWD", "PANW", "NOW", "ADBE", "CAT", "GS",
    "HD", "V", "MA", "UNH", "PFE", "NKE", "SBUX", "QCOM", "MRVL", "ANET", "DE", "LULU",
]
SHORTLIST = ["META", "PANW", "PLTR", "AMZN", "DIS", "AVGO", "APP", "SHOP", "CRM", "NOW", "SPY", "QQQ"]
OUT = Path(__file__).resolve().parents[1] / "reports"
R = 0.045
COST = 0.01  # each side, as a fraction of option price


def setups(d: pd.DataFrame) -> dict[str, pd.Series]:
    c = d["close"]
    hi20 = c.rolling(20).max()
    hi252 = c.rolling(252, min_periods=200).max()
    lo20 = c.rolling(20).min()
    return {
        # strong uptrend leader near highs (META/PANW/PLTR/SHOP/APP type today)
        "momentum_call": (c > d["sma20"]) & (d["sma20"] > d["sma50"]) & (d["ret_20d"] >= 0.12)
                         & (d["rsi14"].between(60, 76)) & (c >= 0.97 * hi252),
        # same but not at a 52w high, just a strong 20d run above rising averages (AMZN/DIS/AVGO)
        "trend_call": (c > d["sma20"]) & (d["sma20"] > d["sma50"]) & (c > d["sma200"])
                      & (d["ret_20d"].between(0.08, 0.40)) & (d["rsi14"].between(58, 75))
                      & (d["adx"] >= 20) & (c >= 0.98 * hi20),
        # broken downtrend, still falling (CRM/NOW type today)
        "breakdown_put": (c < d["sma20"]) & (d["sma20"] < d["sma50"]) & (c < d["sma200"])
                         & (d["ret_20d"] <= -0.12) & (d["adx"] >= 30) & (d["rsi14"].between(22, 45))
                         & (c <= 1.05 * lo20),
    }


def sim(d: pd.DataFrame, i: int, kind: str, dte: int = 45, hold_until_dte: int = 21) -> dict:
    S0 = float(d["close"].iloc[i])
    iv = 1.10 * float(np.nanmean([d["hv20"].iloc[i], d["hv60"].iloc[i]]))
    K = S0  # at the money
    T0 = dte / 365
    p0 = bs_price(S0, K, T0, R, iv, kind) * (1 + COST)
    best = -1.0
    hit50 = hit100 = None
    exit_ret = None
    stopped = False
    n_days = 0
    for j in range(i + 1, min(i + 1 + 40, len(d))):
        cal_days = (d.index[j] - d.index[i]).days
        rem = dte - cal_days
        S = float(d["close"].iloc[j])
        ivj = 1.10 * float(np.nanmean([d["hv20"].iloc[j], d["hv60"].iloc[j]]))
        p = bs_price(S, K, max(rem, 1) / 365, R, ivj, kind) * (1 - COST)
        ret = p / p0 - 1
        best = max(best, ret)
        n_days = j - i
        if hit50 is None and ret >= 0.5:
            hit50 = n_days
        if hit100 is None and ret >= 1.0:
            hit100 = n_days
        if exit_ret is None and ret <= -0.5:
            exit_ret, stopped = ret, True
        if exit_ret is None and ret >= 1.0:
            exit_ret = ret
        if exit_ret is None and rem <= hold_until_dte:
            exit_ret = ret
        if exit_ret is not None and hit50 is not None:
            break
        if exit_ret is not None and stopped:
            break
    return {"entry": p0, "best": best, "hit50": hit50, "hit100": hit100,
            "exit_ret": exit_ret if exit_ret is not None else best, "stopped": stopped,
            "fwd20": float(d["close"].iloc[min(i + 20, len(d) - 1)] / S0 - 1)}


def study() -> dict:
    res: dict[str, list] = {"momentum_call": [], "trend_call": [], "breakdown_put": []}
    for s in HIST_UNIVERSE:
        try:
            h = yf.Ticker(s).history(period="12y", interval="1d", auto_adjust=True)
        except Exception:
            continue
        if h.empty:
            continue
        h = h.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna()
        h.index = pd.to_datetime(h.index).tz_localize(None).normalize()
        d = add_all(h).dropna(subset=["sma200", "hv60", "adx"])
        sig = setups(d)
        for name, mask in sig.items():
            kind = "put" if name.endswith("put") else "call"
            last = -999
            idx = np.where(mask.values)[0]
            for i in idx:
                if i - last < 15 or i + 25 >= len(d):
                    continue
                last = i
                r = sim(d, int(i), kind)
                r.update({"sym": s, "date": str(d.index[i].date())})
                res[name].append(r)
        time.sleep(0.3)
    summ = {}
    for name, rows in res.items():
        if not rows:
            continue
        df = pd.DataFrame(rows)
        df["year"] = df["date"].str[:4].astype(int)
        def block(x):
            return {
                "n": int(len(x)),
                "touched_50": round(float(x["hit50"].notna().mean()), 3),
                "touched_100": round(float(x["hit100"].notna().mean()), 3),
                "stopped_-50": round(float(x["stopped"].mean()), 3),
                "win_rate_rules": round(float((x["exit_ret"] > 0).mean()), 3),
                "avg_ret_rules": round(float(x["exit_ret"].mean()), 3),
                "median_ret_rules": round(float(x["exit_ret"].median()), 3),
                "stock_up_20d": round(float((x["fwd20"] > 0).mean()), 3) if name.endswith("call") else round(float((x["fwd20"] < 0).mean()), 3),
                "median_days_to_50": float(x["hit50"].median()) if x["hit50"].notna().any() else None,
            }
        summ[name] = {"all": block(df), "since_2022": block(df[df["year"] >= 2022]),
                      "since_2025": block(df[df["year"] >= 2025]) if (df["year"] >= 2025).sum() else None}
    return {"summary": summ, "samples": {k: v[-15:] for k, v in res.items()}}


def chains(today: date) -> dict:
    out = {}
    for s in SHORTLIST:
        t = yf.Ticker(s)
        try:
            spot = float(t.history(period="5d")["Close"].iloc[-1])
            exps = [datetime.strptime(x, "%Y-%m-%d").date() for x in t.options]
        except Exception as e:  # noqa: BLE001
            out[s] = {"error": str(e)}
            continue
        sel = [e for e in exps if 18 <= (e - today).days <= 75]
        rec = {"spot": spot, "expiries": [str(e) for e in exps[:20]], "chains": {}}
        for e in sel:
            try:
                oc = t.option_chain(e.isoformat())
            except Exception:
                continue
            rows = []
            for kind, df in (("c", oc.calls), ("p", oc.puts)):
                df = df[(df["strike"] >= spot * 0.9) & (df["strike"] <= spot * 1.12)]
                for _, r in df.iterrows():
                    rows.append([kind, float(r["strike"]), float(r.get("bid") or 0), float(r.get("ask") or 0),
                                 float(r.get("lastPrice") or 0), int(r.get("volume") or 0) if not pd.isna(r.get("volume")) else 0,
                                 int(r.get("openInterest") or 0) if not pd.isna(r.get("openInterest")) else 0,
                                 round(float(r.get("impliedVolatility") or 0), 4)])
            rec["chains"][str(e)] = rows
            time.sleep(0.3)
        out[s] = rec
    return out


def main() -> None:
    today = datetime.now(timezone.utc).date()
    data = {"generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "study": study(), "chains": chains(today)}
    OUT.mkdir(exist_ok=True)
    (OUT / "setup_study.json").write_text(json.dumps(data, default=str))
    lines = [f"# Setup study {data['generated_utc']}", ""]
    for name, s in data["study"]["summary"].items():
        lines.append(f"## {name}")
        for k, v in s.items():
            lines.append(f"- {k}: {v}")
        lines.append("")
    (OUT / "setup_study.md").write_text("\n".join(lines))
    print("\n".join(lines))


if __name__ == "__main__":
    main()
