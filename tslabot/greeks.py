"""Black-Scholes pricing, Greeks and implied volatility.

TSLA pays no dividend, so q defaults to 0. Time is in years.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

SQRT_2PI = math.sqrt(2.0 * math.pi)


def norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / SQRT_2PI


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _d1_d2(S: float, K: float, T: float, r: float, sigma: float, q: float = 0.0):
    vol_t = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / vol_t
    return d1, d1 - vol_t


def bs_price(S: float, K: float, T: float, r: float, sigma: float, kind: str, q: float = 0.0) -> float:
    """Theoretical price. kind is 'call' or 'put'."""
    if T <= 0 or sigma <= 0:
        intrinsic = max(S - K, 0.0) if kind == "call" else max(K - S, 0.0)
        return intrinsic
    d1, d2 = _d1_d2(S, K, T, r, sigma, q)
    if kind == "call":
        return S * math.exp(-q * T) * norm_cdf(d1) - K * math.exp(-r * T) * norm_cdf(d2)
    return K * math.exp(-r * T) * norm_cdf(-d2) - S * math.exp(-q * T) * norm_cdf(-d1)


@dataclass
class Greeks:
    price: float
    delta: float
    gamma: float
    theta: float  # per calendar day
    vega: float   # per 1 vol point (0.01)
    rho: float    # per 1 rate point (0.01)


def bs_greeks(S: float, K: float, T: float, r: float, sigma: float, kind: str, q: float = 0.0) -> Greeks:
    if T <= 0 or sigma <= 0:
        price = bs_price(S, K, T, r, sigma, kind, q)
        itm = (S > K) if kind == "call" else (S < K)
        delta = (1.0 if itm else 0.0) * (1 if kind == "call" else -1)
        return Greeks(price, delta, 0.0, 0.0, 0.0, 0.0)
    d1, d2 = _d1_d2(S, K, T, r, sigma, q)
    sqrt_t = math.sqrt(T)
    disc_q = math.exp(-q * T)
    disc_r = math.exp(-r * T)
    pdf = norm_pdf(d1)
    gamma = disc_q * pdf / (S * sigma * sqrt_t)
    vega = S * disc_q * pdf * sqrt_t / 100.0
    if kind == "call":
        price = S * disc_q * norm_cdf(d1) - K * disc_r * norm_cdf(d2)
        delta = disc_q * norm_cdf(d1)
        theta = (-S * disc_q * pdf * sigma / (2 * sqrt_t)
                 - r * K * disc_r * norm_cdf(d2) + q * S * disc_q * norm_cdf(d1)) / 365.0
        rho = K * T * disc_r * norm_cdf(d2) / 100.0
    else:
        price = K * disc_r * norm_cdf(-d2) - S * disc_q * norm_cdf(-d1)
        delta = -disc_q * norm_cdf(-d1)
        theta = (-S * disc_q * pdf * sigma / (2 * sqrt_t)
                 + r * K * disc_r * norm_cdf(-d2) - q * S * disc_q * norm_cdf(-d1)) / 365.0
        rho = -K * T * disc_r * norm_cdf(-d2) / 100.0
    return Greeks(price, delta, gamma, theta, vega, rho)


def implied_vol(price: float, S: float, K: float, T: float, r: float, kind: str,
                q: float = 0.0, lo: float = 1e-4, hi: float = 5.0, tol: float = 1e-6) -> float | None:
    """Bisection IV solver. Returns None when the price is outside no-arbitrage bounds."""
    if price <= 0 or T <= 0:
        return None
    intrinsic = max(S - K * math.exp(-r * T), 0.0) if kind == "call" else max(K * math.exp(-r * T) - S, 0.0)
    if price < intrinsic - 1e-9:
        return None
    p_lo = bs_price(S, K, T, r, lo, kind, q)
    p_hi = bs_price(S, K, T, r, hi, kind, q)
    if not (p_lo - tol <= price <= p_hi + tol):
        return None
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        p = bs_price(S, K, T, r, mid, kind, q)
        if abs(p - price) < tol:
            return mid
        if p > price:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def prob_above(S: float, K: float, T: float, r: float, sigma: float) -> float:
    """Risk-neutral probability the stock finishes above K at expiry."""
    if T <= 0 or sigma <= 0:
        return 1.0 if S > K else 0.0
    _, d2 = _d1_d2(S, K, T, r, sigma)
    return norm_cdf(d2)


def expected_move(S: float, sigma: float, days: float) -> float:
    """One standard deviation move over `days` calendar days."""
    return S * sigma * math.sqrt(max(days, 0.0) / 365.0)
