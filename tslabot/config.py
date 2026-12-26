"""Load config.toml into a plain nested dict with defaults filled in."""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict = {
    "symbol": "TSLA",
    "provider": "yahoo",
    "risk_free_rate": 0.04,
    "min_confidence": 60,
    "mode": "buy_options",
    "directions": ["bull", "bear"],
    "risk": {"account_size": 0, "max_loss_per_trade": 0, "max_contracts": 10,
             "contracts_per_trade": 1},
    "trend": {"bull_threshold": 0.35, "bear_threshold": -0.35, "min_adx": 18,
              "overbought_rsi": 75, "oversold_rsi": 25},
    "volatility": {"low_iv_rank": 30, "high_iv_rank": 50, "min_iv_history_days": 60},
    "dte": {"long_option": [30, 60, 45], "debit_spread": [21, 45, 30],
            "credit_spread": [30, 50, 40], "iron_condor": [30, 50, 40]},
    "delta": {"long_option": 0.60, "debit_long": 0.55, "debit_short": 0.30,
              "credit_short": 0.25, "condor_short": 0.16},
    "liquidity": {"min_open_interest": 300, "min_volume": 10,
                  "max_spread_pct": 0.08, "max_spread_abs": 0.15},
    "exits": {"long_take_profit": 1.00, "long_first_target": 0.50, "long_trail_lock": 0.25,
              "long_stop": 0.50, "spread_take_profit": 0.50,
              "debit_stop": 0.50, "credit_stop_multiple": 2.0, "time_exit_dte": 21,
              "debit_time_exit_dte": 7},
    "events": {"earnings_penalty": 15, "extra_event_dates": []},
    "triggers": {"require": True},
    "monitor": {"close_check_after": "15:25"},
    "alerts": {"cooldown_hours": 20, "repeat_if_confidence_up": 10},
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load(path: str | Path | None = None) -> dict:
    p = Path(path) if path else ROOT / "config.toml"
    if not p.exists():
        return copy.deepcopy(DEFAULTS)
    with open(p, "rb") as f:
        return _merge(DEFAULTS, tomllib.load(f))


def is_live(cfg: dict) -> bool:
    r = cfg["risk"]
    if r.get("contracts_per_trade", 0) > 0:
        return True
    return r.get("account_size", 0) > 0 and r.get("max_loss_per_trade", 0) > 0
