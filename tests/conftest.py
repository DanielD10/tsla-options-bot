import math
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from tslabot import config
from tslabot.backtest import modeled_chain
from tslabot.data import Provider


def synthetic_history(n=1500, seed=1, start=200.0, drift_regimes=True) -> pd.DataFrame:
    """Geometric Brownian motion with trending and choppy stretches so every regime shows up."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2019-01-02", periods=n)
    mu = np.zeros(n)
    if drift_regimes:
        block = 120
        for b in range(0, n, block):
            mu[b:b + block] = rng.choice([0.004, -0.003, 0.0])
    sig = np.where(rng.random(n) < 0.5, 0.025, 0.045)
    ret = mu + sig * rng.standard_normal(n)
    close = start * np.exp(np.cumsum(ret))
    high = close * (1 + np.abs(rng.normal(0, 0.012, n)))
    low = close * (1 - np.abs(rng.normal(0, 0.012, n)))
    open_ = np.r_[close[0], close[:-1]]
    return pd.DataFrame({"open": open_, "high": np.maximum.reduce([high, open_, close]),
                         "low": np.minimum.reduce([low, open_, close]), "close": close,
                         "volume": rng.integers(5e7, 1.5e8, n).astype(float)}, index=dates)


class FakeProvider(Provider):
    name = "fake"
    delayed = True

    def __init__(self, hist: pd.DataFrame, iv: float = 0.55, today: date | None = None):
        self.hist = hist
        self.iv = iv
        self.today = today or hist.index[-1].date()
        self._chain, self._exps = modeled_chain(float(hist["close"].iloc[-1]), iv, self.today, 0.04,
                                                dte_lo=7, dte_hi=70)
        self._chain = self._chain.drop(columns=["mid", "iv_calc", "delta"])

    def history(self, years=5):
        return self.hist

    def spot(self):
        return float(self.hist["close"].iloc[-1])

    def expirations(self):
        return self._exps

    def chain(self, expiry):
        return self._chain[self._chain["expiry"] == expiry].copy()

    def earnings_dates(self):
        return [self.today + timedelta(days=40)]

    def risk_free(self):
        return 0.04


@pytest.fixture
def cfg():
    return config.load()


@pytest.fixture
def hist():
    return synthetic_history()
