"""Watch trades after the entry alert and say when to sell.

Every entry alert becomes a tracked position in data/positions.json. Each scan re-prices its
legs from the live chain and checks the exit rules. When one hits, the bot sends a SELL / CLOSE
alert with the exact closing order and a limit price.

You tell the bot what you actually did by commenting on the alert's GitHub issue:
  filled 4.35        you got in at $4.35 (per share, debit or credit), 1 contract
  filled 4.35 x3     same, 3 contracts
  skip               you didn't take it; stop watching
  closed 6.10        you already closed it at $6.10; stop watching
Only comments from the repo owner count. Without a "filled" comment the bot tracks the alert's
mid price as a paper entry, so you still get the exit call.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import requests

from .config import ROOT
from .trades import Trade, prepare_chain

POSITIONS = ROOT / "data" / "positions.json"
FILL_RE = re.compile(r"^\s*filled\s+\$?(\d+(?:\.\d+)?)(?:\s*x\s*(\d+))?", re.I)
CLOSED_RE = re.compile(r"^\s*closed(?:\s+\$?(\d+(?:\.\d+)?))?", re.I)
SKIP_RE = re.compile(r"^\s*skip\b", re.I)


# ---------------------------------------------------------------- storage

def load(path: Path = POSITIONS) -> list[dict]:
    return json.loads(path.read_text()) if path.exists() else []


def save(positions: list[dict], path: Path = POSITIONS):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(positions, indent=2, default=str))


def open_from_alert(trade: Trade, now: datetime, issue_number: int | None,
                    path: Path = POSITIONS) -> dict:
    positions = load(path)
    pos = {
        "id": f"{now:%Y%m%d%H%M}-{trade.strategy}",
        "issue": issue_number,
        "status": "watching",          # watching -> exit_alerted / skipped / closed
        "opened_at": now.isoformat(),
        "strategy": trade.strategy,
        "label": trade.label,
        "is_credit": trade.is_credit,
        "expiry": trade.expiry.isoformat(),
        "width": trade.width,
        "legs": [{"side": l.side, "kind": l.kind, "strike": l.strike} for l in trade.legs],
        "alert_mid": trade.entry_mid,
        "fill": None,
        "contracts": trade.contracts,
        "invalidation": trade.invalidation,
        "invalidation_side": trade.invalidation_side,
        "time_exit": trade.time_exit.isoformat(),
        "last_mark": None,
        "first_target_hit": False,
        "range_top": getattr(trade, "range_top", None),
        "events": [],
    }
    positions.append(pos)
    save(positions, path)
    return pos


# ---------------------------------------------------------------- exit levels

def entry_basis(pos: dict) -> float:
    return float(pos["fill"]) if pos.get("fill") else float(pos["alert_mid"])


def exit_levels(pos: dict, cfg: dict) -> tuple[float, float]:
    """(take_profit, stop) as position prices per share, recomputed from the real fill if known."""
    X = cfg["exits"]
    e = entry_basis(pos)
    s = pos["strategy"]
    if s in ("long_call", "long_put", "range_call"):
        stop = e * (1 - X["long_stop"])
        if pos.get("first_target_hit"):
            stop = e * (1 + X.get("long_trail_lock", 0.0))
        return e * (1 + X["long_take_profit"]), stop
    if s in ("bull_call_debit", "bear_put_debit"):
        return e + X["spread_take_profit"] * (pos["width"] - e), e * (1 - X["debit_stop"])
    return e * (1 - X["spread_take_profit"]), e * X["credit_stop_multiple"]


# ---------------------------------------------------------------- pricing

def price_position(pos: dict, chain: pd.DataFrame) -> dict | None:
    """Current mid and closing ('natural') price per share. For credits these are costs to buy back."""
    exp = date.fromisoformat(pos["expiry"])
    c = chain[chain["expiry"] == exp]
    mid = nat = 0.0
    for leg in pos["legs"]:
        row = c[(c["kind"] == leg["kind"]) & (c["strike"] == leg["strike"])]
        if row.empty:
            return None
        r = row.iloc[0]
        if not (r["bid"] >= 0 and r["ask"] > 0):
            return None
        m = (r["bid"] + r["ask"]) / 2
        mid += leg["side"] * m
        # closing: sell longs at the bid, buy shorts back at the ask
        nat += leg["side"] * (r["bid"] if leg["side"] > 0 else r["ask"])
    if pos["is_credit"]:
        return {"mid": round(-mid, 2), "natural": round(-nat, 2)}
    return {"mid": round(mid, 2), "natural": round(nat, 2)}


def first_target_reached(pos: dict, mark: dict, cfg: dict) -> bool:
    X = cfg["exits"]
    if pos["strategy"] not in ("long_call", "long_put", "range_call") or pos.get("first_target_hit"):
        return False
    ft = X.get("long_first_target")
    if ft is None or ft >= X["long_take_profit"]:
        return False
    return mark["mid"] >= entry_basis(pos) * (1 + ft)


def format_first_target(pos: dict, mark: dict, spot: float, now: datetime, cfg: dict) -> str:
    lock = entry_basis(pos) * (1 + cfg["exits"].get("long_trail_lock", 0.0))
    tp, _ = exit_levels(pos, cfg)
    return "\n".join([
        f"### FIRST TARGET HIT: {pos['label']} {date.fromisoformat(pos['expiry']):%b %d}",
        f"TSLA ${spot:,.2f} at {now:%b %d %I:%M %p} ET. {pnl_text(pos, mark)}",
        "",
        "Your call:",
        "- Take the gain now:",
        closing_order(pos, mark),
        f"- Or hold for the full target of ${tp:.2f}. I've raised the stop to ${lock:.2f}, so if it "
        f"falls back there I'll tell you to sell and you still keep a gain.",
        "",
        "_Alert only. You place every trade yourself._",
    ])


def check_exit(pos: dict, mark: dict, spot: float, now: datetime, cfg: dict) -> str | None:
    tp, stop = exit_levels(pos, cfg)
    m = mark["mid"]
    today = now.date()
    after = cfg["monitor"]["close_check_after"]
    hh, mm = (int(x) for x in after.split(":"))
    end_of_day = (now.hour, now.minute) >= (hh, mm)
    if pos["is_credit"]:
        if m <= tp:
            return "target"
        if m >= stop:
            return "stop"
    else:
        if m >= tp:
            return "target"
        if m <= stop:
            return "trail stop" if pos.get("first_target_hit") else "stop"
    inv, side = pos.get("invalidation"), pos.get("invalidation_side")
    if end_of_day and inv is not None:
        if (side == "below" and spot < inv) or (side == "above" and spot > inv):
            return "invalidation"
    if end_of_day and pos["strategy"] == "iron_condor":
        put_short = next(l["strike"] for l in pos["legs"] if l["side"] < 0 and l["kind"] == "put")
        call_short = next(l["strike"] for l in pos["legs"] if l["side"] < 0 and l["kind"] == "call")
        if spot < put_short or spot > call_short:
            return "short strike breached"
    if pos.get("range_top") and spot >= pos["range_top"]:
        return "range top"
    if today >= date.fromisoformat(pos["time_exit"]):
        return "time"
    return None


REASON_TEXT = {
    "target": "profit target hit",
    "stop": "stop hit",
    "trail stop": "it fell back to the raised stop, so take the locked-in gain",
    "invalidation": "TSLA closed past the level that breaks the setup",
    "short strike breached": "TSLA closed past a short strike",
    "range top": "TSLA reached the top of the range",
    "time": "time exit reached (too close to expiry to keep the edge)",
}


def closing_order(pos: dict, mark: dict) -> str:
    exp = date.fromisoformat(pos["expiry"])
    n = pos.get("contracts") or 1
    legs = []
    for l in pos["legs"]:
        verb = "Sell to close" if l["side"] > 0 else "Buy to close"
        legs.append(f"- {verb} {n}x TSLA {exp:%b %d %Y} ${l['strike']:g} {l['kind']}")
    kind = "debit" if pos["is_credit"] else "credit"
    # limit: start at mid, accept up to halfway to the natural price
    lim = round((mark["mid"] + mark["natural"]) / 2, 2)
    legs.append(f"- As one order, limit {kind} of ${mark['mid']:.2f}; if it doesn't fill, "
                f"step toward ${lim:.2f}. Natural price now ${mark['natural']:.2f}.")
    return "\n".join(legs)


def pnl_text(pos: dict, mark: dict) -> str:
    e = entry_basis(pos)
    n = pos.get("contracts") or 1
    per = (e - mark["mid"]) if pos["is_credit"] else (mark["mid"] - e)
    basis = "your fill" if pos.get("fill") else "the alert's mid price (no fill reported)"
    return f"About {per / e:+.0%} on {basis}, roughly ${per * 100 * n:+,.0f} for {n} contract(s)."


def format_exit(pos: dict, mark: dict, reason: str, spot: float, now: datetime) -> str:
    who = "" if pos.get("fill") else " If you took this trade:"
    return "\n".join([
        f"### SELL / CLOSE: {pos['label']} {date.fromisoformat(pos['expiry']):%b %d}",
        f"TSLA ${spot:,.2f} at {now:%b %d %I:%M %p} ET. Reason: {REASON_TEXT.get(reason, reason)}.{who}",
        "",
        closing_order(pos, mark),
        "",
        pnl_text(pos, mark),
        "",
        "_Alert only. You place every trade yourself._",
    ])


# ---------------------------------------------------------------- your replies on the issue

def _gh(method: str, path: str, **kw):
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        return None
    r = requests.request(method, f"https://api.github.com{path}", timeout=15,
                         headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}, **kw)
    return r.json() if r.ok and r.content else None


def apply_comments(positions: list[dict]) -> None:
    """Read 'filled' / 'skip' / 'closed' comments from the repo owner on each watched alert."""
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        return
    owner = repo.split("/")[0].lower()
    for pos in positions:
        if pos["status"] not in ("watching", "exit_alerted") or not pos.get("issue"):
            continue
        comments = _gh("GET", f"/repos/{repo}/issues/{pos['issue']}/comments", params={"per_page": 100}) or []
        for cm in comments:
            if (cm.get("user") or {}).get("login", "").lower() != owner:
                continue
            body = cm.get("body") or ""
            if m := FILL_RE.match(body):
                pos["fill"] = float(m.group(1))
                if m.group(2):
                    pos["contracts"] = int(m.group(2))
            elif SKIP_RE.match(body):
                pos["status"] = "skipped"
            elif m := CLOSED_RE.match(body):
                pos["status"] = "closed"
                if m.group(1):
                    pos["closed_at_price"] = float(m.group(1))


def notify_exit(pos: dict, text: str, title: str | None = None) -> list[str]:
    from .alerts import send_discord, send_ntfy
    repo = os.environ.get("GITHUB_REPOSITORY")
    sent = []
    title = title or f"SELL / CLOSE: TSLA {pos['label']} {date.fromisoformat(pos['expiry']):%b %d}"
    if repo:
        if _gh("POST", f"/repos/{repo}/issues", json={"title": title, "body": text, "labels": ["alert"]}):
            sent.append("github_issue")
        if pos.get("issue"):
            _gh("POST", f"/repos/{repo}/issues/{pos['issue']}/comments", json={"body": text})
    if send_ntfy(title, text):
        sent.append("ntfy")
    if send_discord(text):
        sent.append("discord")
    return sent


# ---------------------------------------------------------------- the monitor

@dataclass
class MonitorResult:
    exits: list[tuple[dict, str, dict]] = field(default_factory=list)   # (position, reason, mark)
    first_targets: list[tuple[dict, dict]] = field(default_factory=list)
    status_lines: list[str] = field(default_factory=list)


def monitor(provider, chain: pd.DataFrame | None, spot: float, now: datetime, r: float, cfg: dict,
            path: Path = POSITIONS, read_comments: bool = True, notify: bool = False) -> MonitorResult:
    positions = load(path)
    out = MonitorResult()
    if read_comments:
        apply_comments(positions)
    today = now.date()
    for pos in positions:
        if pos["status"] != "watching":
            continue
        exp = date.fromisoformat(pos["expiry"])
        if exp < today:
            pos["status"] = "expired"
            continue
        c = chain if chain is not None and not chain.empty and (chain["expiry"] == exp).any() else None
        if c is None:
            try:
                c = prepare_chain(provider.chain(exp), spot, today, r)
            except Exception as err:
                out.status_lines.append(f"- {pos['label']} {exp:%b %d}: couldn't price ({err})")
                continue
        mark = price_position(pos, c)
        if mark is None:
            out.status_lines.append(f"- {pos['label']} {exp:%b %d}: a leg has no quote right now")
            continue
        pos["last_mark"] = {"at": now.isoformat(), **mark, "spot": spot}
        tp, stop = exit_levels(pos, cfg)
        out.status_lines.append(
            f"- {pos['label']} {exp:%b %d}: worth ${mark['mid']:.2f} vs entry ${entry_basis(pos):.2f}; "
            f"target ${tp:.2f}, stop ${stop:.2f}. {pnl_text(pos, mark)}")
        if first_target_reached(pos, mark, cfg):
            text = format_first_target(pos, mark, spot, now, cfg)
            pos["first_target_hit"] = True
            pos["events"].append({"at": now.isoformat(), "first_target": True, **mark})
            out.first_targets.append((pos, mark))
            if notify:
                notify_exit(pos, text, title=f"FIRST TARGET: TSLA {pos['label']} {exp:%b %d} up 50%+")
            print(text)
        reason = check_exit(pos, mark, spot, now, cfg)
        if reason:
            text = format_exit(pos, mark, reason, spot, now)
            out.exits.append((pos, reason, mark))
            pos["status"] = "exit_alerted"
            pos["events"].append({"at": now.isoformat(), "exit": reason, **mark})
            if notify:
                notify_exit(pos, text)
            print(text)
    save(positions, path)
    return out
