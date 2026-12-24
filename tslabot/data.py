"""Market data providers.

Every provider returns the same shapes:
  history()  -> DataFrame indexed by date with open, high, low, close, volume (split-adjusted)
  spot()     -> float last price
  expirations() -> list[date]
  chain(exp) -> DataFrame with columns
                symbol, expiry, kind ('call'/'put'), strike, bid, ask, last, volume, oi, iv
  earnings_dates() -> list[date] (upcoming, may be empty)
  risk_free() -> float | None
"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta

import pandas as pd
import requests

CHAIN_COLUMNS = ["symbol", "expiry", "kind", "strike", "bid", "ask", "last", "volume", "oi", "iv"]


def _to_date(x) -> date:
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, date):
        return x
    return pd.Timestamp(x).date()


class Provider:
    name = "base"
    delayed = True

    def history(self, years: int = 5) -> pd.DataFrame: ...
    def spot(self) -> float: ...
    def expirations(self) -> list[date]: ...
    def chain(self, expiry: date) -> pd.DataFrame: ...
    def earnings_dates(self) -> list[date]: return []
    def risk_free(self) -> float | None: return None


class YahooProvider(Provider):
    """Free Yahoo Finance data through yfinance. Quotes are about 15 minutes delayed and the
    implied volatilities Yahoo reports are noisy, so the engine recomputes IV from bid/ask."""

    name = "yahoo"
    delayed = True

    def __init__(self, symbol: str = "TSLA"):
        import yfinance as yf  # imported lazily so tests don't need it
        self._yf = yf
        self.symbol = symbol
        self.ticker = yf.Ticker(symbol)

    def history(self, years: int = 5) -> pd.DataFrame:
        df = self.ticker.history(period=f"{years}y", interval="1d", auto_adjust=True)
        df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]]
        df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
        return df.dropna()

    def spot(self) -> float:
        try:
            p = float(self.ticker.fast_info["last_price"])
            if p > 0:
                return p
        except Exception:
            pass
        return float(self.ticker.history(period="5d")["Close"].iloc[-1])

    def expirations(self) -> list[date]:
        return [_to_date(x) for x in self.ticker.options]

    def chain(self, expiry: date) -> pd.DataFrame:
        oc = self.ticker.option_chain(expiry.isoformat())
        frames = []
        for kind, df in (("call", oc.calls), ("put", oc.puts)):
            d = pd.DataFrame({
                "symbol": df["contractSymbol"],
                "expiry": expiry,
                "kind": kind,
                "strike": df["strike"].astype(float),
                "bid": df["bid"].fillna(0.0).astype(float),
                "ask": df["ask"].fillna(0.0).astype(float),
                "last": df["lastPrice"].fillna(0.0).astype(float),
                "volume": df["volume"].fillna(0).astype(int),
                "oi": df["openInterest"].fillna(0).astype(int),
                "iv": df["impliedVolatility"].fillna(0.0).astype(float),
            })
            frames.append(d)
        return pd.concat(frames, ignore_index=True)[CHAIN_COLUMNS]

    def earnings_dates(self) -> list[date]:
        out: list[date] = []
        try:
            cal = self.ticker.calendar
            raw = cal.get("Earnings Date", []) if isinstance(cal, dict) else []
            out = [_to_date(x) for x in raw]
        except Exception:
            pass
        if not out:
            try:
                ed = self.ticker.get_earnings_dates(limit=8)
                if ed is not None and len(ed):
                    today = date.today()
                    out = sorted({_to_date(x) for x in ed.index if _to_date(x) >= today})
            except Exception:
                pass
        return out

    def risk_free(self) -> float | None:
        try:
            irx = self._yf.Ticker("^IRX").history(period="5d")["Close"].dropna()
            return float(irx.iloc[-1]) / 100.0 if len(irx) else None
        except Exception:
            return None


class TradierProvider(Provider):
    """Tradier market data. Needs TRADIER_TOKEN. Tradier only issues data tokens to its
    brokerage customers; the sandbox (TRADIER_SANDBOX=1) is 15-minute delayed and has no Greeks.
    Greeks are computed by the engine either way."""

    name = "tradier"

    def __init__(self, symbol: str = "TSLA", token: str | None = None, sandbox: bool | None = None):
        self.symbol = symbol
        self.token = token or os.environ.get("TRADIER_TOKEN", "")
        if not self.token:
            raise RuntimeError("TRADIER_TOKEN is not set")
        if sandbox is None:
            sandbox = os.environ.get("TRADIER_SANDBOX", "1") == "1"
        self.delayed = sandbox
        self.base = "https://sandbox.tradier.com/v1" if sandbox else "https://api.tradier.com/v1"
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {self.token}", "Accept": "application/json"})

    def _get(self, path: str, **params) -> dict:
        r = self.session.get(f"{self.base}{path}", params=params, timeout=20)
        r.raise_for_status()
        return r.json()

    @staticmethod
    def _as_list(x):
        if x is None:
            return []
        return x if isinstance(x, list) else [x]

    def history(self, years: int = 5) -> pd.DataFrame:
        start = (date.today() - timedelta(days=365 * years)).isoformat()
        j = self._get("/markets/history", symbol=self.symbol, interval="daily", start=start)
        days = self._as_list((j.get("history") or {}).get("day"))
        df = pd.DataFrame(days)
        df["date"] = pd.to_datetime(df["date"])
        return df.set_index("date")[["open", "high", "low", "close", "volume"]].astype(float)

    def spot(self) -> float:
        j = self._get("/markets/quotes", symbols=self.symbol)
        q = self._as_list((j.get("quotes") or {}).get("quote"))[0]
        return float(q.get("last") or q.get("close"))

    def expirations(self) -> list[date]:
        j = self._get("/markets/options/expirations", symbol=self.symbol)
        return [_to_date(x) for x in self._as_list((j.get("expirations") or {}).get("date"))]

    def chain(self, expiry: date) -> pd.DataFrame:
        j = self._get("/markets/options/chains", symbol=self.symbol,
                      expiration=expiry.isoformat(), greeks="true")
        rows = []
        for o in self._as_list((j.get("options") or {}).get("option")):
            g = o.get("greeks") or {}
            rows.append({
                "symbol": o["symbol"], "expiry": expiry, "kind": o["option_type"],
                "strike": float(o["strike"]), "bid": float(o.get("bid") or 0),
                "ask": float(o.get("ask") or 0), "last": float(o.get("last") or 0),
                "volume": int(o.get("volume") or 0), "oi": int(o.get("open_interest") or 0),
                "iv": float(g.get("mid_iv") or 0),
            })
        return pd.DataFrame(rows, columns=CHAIN_COLUMNS)


def get_provider(name: str, symbol: str) -> Provider:
    if name == "tradier":
        return TradierProvider(symbol)
    return YahooProvider(symbol)
