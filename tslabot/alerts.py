"""Format scan results into alerts and send them. Nothing here places an order."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import requests

from .config import ROOT
from .engine import ScanResult
from .trades import Trade

STATE = ROOT / "data" / "alert_state.json"
REPORTS = ROOT / "reports"


def _money(x: float) -> str:
    return f"${x:,.2f}"


def format_trade(t: Trade, res: ScanResult) -> str:
    kind = "credit" if t.is_credit else "debit"
    lines = [f"**{t.label}, TSLA {t.expiry:%b %d} ({t.dte} days)**  confidence {t.confidence:.0f}/100"]
    lines += [f"- {leg.describe()}" for leg in t.legs]
    limit = (f"Don't take less than {_money(t.entry_low)}." if t.is_credit
             else f"Don't pay more than {_money(t.entry_high)}.")
    lines.append(f"- Entry: limit order for a {kind} of {_money(t.entry_low)} to {_money(t.entry_high)} "
                 f"(mid {_money(t.entry_mid)}). {limit}")
    if t.is_credit:
        lines.append(f"- Take profit: buy it back at {_money(t.take_profit)} (keeps half the credit).")
        lines.append(f"- Stop: buy it back if it costs {_money(t.stop)}, or if TSLA closes "
                     f"{t.invalidation_side} {_money(t.invalidation)}." if t.invalidation else
                     f"- Stop: buy it back if it costs {_money(t.stop)}, or if TSLA closes past a short strike.")
    else:
        tgt = f", around TSLA {_money(t.target_underlying)}" if t.target_underlying else ""
        if t.first_target:
            lines.append(f"- First target: {_money(t.first_target)} (+50%). I'll alert you there: take it, "
                         f"or hold with the stop raised to lock in a gain.")
            lines.append(f"- Full target: sell at {_money(t.take_profit)} (+100%){tgt}.")
        else:
            lines.append(f"- Take profit: sell at {_money(t.take_profit)}{tgt}.")
        lines.append(f"- Stop: sell at {_money(t.stop)}, or if TSLA closes {t.invalidation_side} "
                     f"{_money(t.invalidation)}.")
    lines.append(f"- Time exit: close by {t.time_exit:%b %d} if neither has hit.")
    mp = "open-ended" if t.max_profit is None else _money(t.max_profit)
    lines.append(f"- Max loss {_money(t.max_loss)} per contract, max profit {mp}. "
                 f"Breakeven {' / '.join(_money(b) for b in t.breakevens)}. "
                 f"Chance of profit at expiry about {t.pop:.0%}.")
    if t.contracts is not None:
        lines.append(f"- Size: {t.contracts} contract(s), about {_money(t.entry_high * 100 * t.contracts)} to open.")
    for n in t.notes:
        lines.append(f"- Note: {n}")
    lines.append("- After this alert I watch the trade on every scan and send a SELL / CLOSE alert when "
                 "the target, stop, setup break or time exit hits. Comment `filled 4.35` (add `x2` for 2 "
                 "contracts) on this issue with your real price, or `skip` if you pass.")
    return "\n".join(lines)


def format_result(res: ScanResult, position_lines: list[str] | None = None) -> str:
    tr, v = res.trend, res.vol
    head = "PAPER ALERT (risk limits not set)" if res.paper else "BUY ALERT"
    out = []
    if res.best:
        out.append(f"### TSLA options {head}: {res.best.label}")
    else:
        out.append("### TSLA options scan: no trade")
    out.append(f"TSLA {_money(res.spot)} at {res.as_of:%b %d %I:%M %p} ET"
               + (" (quotes about 15 min delayed)" if res.delayed else ""))
    out.append("")
    if res.triggers:
        out.append("**Trigger:** " + "; ".join(t.text for t in res.triggers) + ".")
    out.append(f"**Why:** trend is {tr.direction} (score {tr.score:+.2f}): " + "; ".join(tr.reasons[:5]) + ".")
    src = "from stored IV history" if v.source == "iv_history" else "estimated from realized volatility until IV history builds up"
    out.append(f"**Volatility:** 30-day IV {v.iv:.0%}, IV rank {v.iv_rank:.0f}, IV percentile {v.iv_percentile:.0f} ({src}). "
               f"20-day realized {v.hv20:.0%}. Regime: {v.regime}. "
               f"Expected 30-day move about ±{_money(res.expected_move_30d)}.")
    if res.support or res.resistance:
        sup = ", ".join(_money(x) for x in res.support[:2]) or "none below (price at lows)"
        res_ = ", ".join(_money(x) for x in res.resistance[:2]) or "none above (price at highs)"
        out.append(f"**Levels:** support {sup}; resistance {res_}.")
    if res.events:
        out.append("**Upcoming events:** " + ", ".join(f"{e:%b %d}" for e in res.events) + ".")
    out.append("")
    if res.best:
        out.append(format_trade(res.best, res))
        if len(res.candidates) > 1:
            alt = res.candidates[1]
            out.append(f"\nRunner-up: {alt.label} {alt.expiry:%b %d}, confidence {alt.confidence:.0f}.")
    else:
        out.append(res.reason_no_trade)
    if position_lines:
        out.append("\n**Trades I'm watching:**")
        out.extend(position_lines)
    out.append("\n_Alert only. You place every trade yourself. Not financial advice._")
    return "\n".join(out)


# ---------------------------------------------------------------- dedupe

def should_send(res: ScanResult, cfg: dict, now: datetime, state_path: Path = STATE) -> bool:
    if res.best is None:
        return False
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    last = state.get("last")
    if not last:
        return True
    cool = timedelta(hours=cfg["alerts"]["cooldown_hours"])
    sent_at = datetime.fromisoformat(last["sent_at"])
    same = last["key"] == res.best.key or last["strategy"] == res.best.strategy
    if same and now - sent_at < cool:
        return res.best.confidence >= last["confidence"] + cfg["alerts"]["repeat_if_confidence_up"]
    return True


def remember(res: ScanResult, now: datetime, state_path: Path = STATE):
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({"last": {
        "key": res.best.key, "strategy": res.best.strategy,
        "confidence": res.best.confidence, "sent_at": now.isoformat()}}, indent=2))


# ---------------------------------------------------------------- delivery

def write_reports(res: ScanResult, text: str, position_lines: list[str] | None = None):
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / "latest_scan.md").write_text(text + "\n")
    payload = {
        "as_of": res.as_of.isoformat(), "spot": res.spot, "paper": res.paper,
        "trend": res.trend.__dict__, "vol": res.vol.__dict__, "indicators": res.indicators,
        "best": res.best.to_dict() if res.best else None,
        "candidates": [c.to_dict() for c in res.candidates],
        "reason_no_trade": res.reason_no_trade,
        "triggers": [t.__dict__ for t in res.triggers],
        "waiting_on_trigger": res.waiting_on_trigger,
        "positions": position_lines or [],
    }
    (REPORTS / "latest_scan.json").write_text(json.dumps(payload, indent=2, default=str))


def send_ntfy(title: str, text: str) -> bool:
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        return False
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh")
    r = requests.post(f"{server}/{topic}", data=text.encode("utf-8"),
                      headers={"Title": title, "Markdown": "yes", "Priority": "high", "Tags": "chart_with_upwards_trend"},
                      timeout=15)
    return r.ok


def send_discord(text: str) -> bool:
    url = os.environ.get("DISCORD_WEBHOOK_URL")
    if not url:
        return False
    r = requests.post(url, json={"content": text[:1990]}, timeout=15)
    return r.ok


def open_github_issue(title: str, text: str) -> int | None:
    """Each alert becomes an issue labeled 'alert' in this repo, which is what the Claude
    channel's scheduled task reads to post alerts there."""
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return None
    r = requests.post(f"https://api.github.com/repos/{repo}/issues",
                      headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                      json={"title": title, "body": text, "labels": ["alert"]}, timeout=15)
    return r.json().get("number") if r.ok else None


def deliver(res: ScanResult, text: str) -> tuple[list[str], int | None]:
    title = f"BUY: TSLA {res.best.label} {res.best.expiry:%b %d}, confidence {res.best.confidence:.0f}"
    if res.paper:
        title = "[PAPER] " + title
    sent = []
    issue = open_github_issue(title, text)
    if issue:
        sent.append("github_issue")
    if send_ntfy(title, text):
        sent.append("ntfy")
    if send_discord(text):
        sent.append("discord")
    return sent, issue
