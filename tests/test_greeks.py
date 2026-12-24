import math

import pytest

from tslabot import greeks as G


def test_textbook_prices():
    # Hull's classic example: S=K=100, T=1, r=5%, vol=20%
    assert G.bs_price(100, 100, 1, 0.05, 0.2, "call") == pytest.approx(10.4506, abs=1e-3)
    assert G.bs_price(100, 100, 1, 0.05, 0.2, "put") == pytest.approx(5.5735, abs=1e-3)


def test_put_call_parity():
    S, K, T, r, s = 250, 260, 0.2, 0.04, 0.6
    c, p = G.bs_price(S, K, T, r, s, "call"), G.bs_price(S, K, T, r, s, "put")
    assert c - p == pytest.approx(S - K * math.exp(-r * T), abs=1e-8)


def test_greeks_signs_and_bounds():
    g = G.bs_greeks(250, 250, 30 / 365, 0.04, 0.6, "call")
    assert 0.5 < g.delta < 0.6 and g.gamma > 0 and g.theta < 0 and g.vega > 0
    p = G.bs_greeks(250, 250, 30 / 365, 0.04, 0.6, "put")
    assert -0.5 < p.delta < -0.4
    assert g.delta - p.delta == pytest.approx(1.0, abs=1e-9)


def test_delta_matches_finite_difference():
    h = 0.01
    up = G.bs_price(250 + h, 240, 0.1, 0.04, 0.5, "call")
    dn = G.bs_price(250 - h, 240, 0.1, 0.04, 0.5, "call")
    assert G.bs_greeks(250, 240, 0.1, 0.04, 0.5, "call").delta == pytest.approx((up - dn) / (2 * h), abs=1e-5)


@pytest.mark.parametrize("kind", ["call", "put"])
def test_iv_roundtrip(kind):
    price = G.bs_price(240, 255, 45 / 365, 0.04, 0.63, kind)
    assert G.implied_vol(price, 240, 255, 45 / 365, 0.04, kind) == pytest.approx(0.63, abs=1e-4)


def test_iv_rejects_impossible_price():
    assert G.implied_vol(0.01, 300, 200, 0.1, 0.04, "call") is None  # below intrinsic


def test_expected_move():
    assert G.expected_move(100, 0.5, 365) == pytest.approx(50)
