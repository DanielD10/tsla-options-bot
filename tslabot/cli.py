"""Command line: python -m tslabot scan | backtest"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime

from . import config
from .config import ROOT


def cmd_scan(args) -> int:
    from . import positions
    from .alerts import deliver, format_result, remember, should_send, write_reports
    from .data import get_provider
    from .engine import NY, market_open, scan

    cfg = config.load(args.config)
    now = datetime.now(NY)
    if args.market_hours_only and not market_open(now):
        print("Market closed; skipping scan.")
        return 0
    provider = get_provider(args.provider or cfg["provider"], cfg["symbol"])
    res = scan(provider, cfg, now=now, record_iv=market_open(now))
    # 1) watch open trades first, so a SELL never waits behind a new BUY
    mon = positions.monitor(provider, res.chain, res.spot, now, res.r, cfg, notify=args.notify)
    # 2) then look for a new entry
    text = format_result(res, mon.status_lines)
    write_reports(res, text, mon.status_lines)
    print(text)
    if args.notify and should_send(res, cfg, now):
        sent, issue = deliver(res, text)
        remember(res, now)
        positions.open_from_alert(res.best, now, issue)
        print(f"\nSent via: {', '.join(sent) or 'nothing configured'}")
    return 0


def cmd_backtest(args) -> int:
    import pandas as pd

    from .backtest import report

    cfg = config.load(args.config)
    if args.csv:
        hist = pd.read_csv(args.csv, parse_dates=["date"]).set_index("date")
        hist.columns = [c.lower() for c in hist.columns]
    else:
        from .data import YahooProvider
        hist = YahooProvider(cfg["symbol"]).history(years=args.years)
    text, data = report(hist, cfg, split=args.split, seeds=args.seeds)
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    (out / "backtest.md").write_text(text)
    (out / "backtest.json").write_text(json.dumps(data, indent=2, default=str))
    print(text)
    return 0


def cmd_compare(args) -> int:
    import json as _json

    from .backtest import compare
    from .data import YahooProvider

    cfg = config.load(args.config)
    hist = YahooProvider(cfg["symbol"]).history(years=args.years)
    text, data = compare(hist, cfg)
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    (out / "compare.md").write_text(text)
    (out / "compare.json").write_text(_json.dumps(data, indent=2, default=str))
    print(text)
    return 0


def cmd_diagnose(args) -> int:
    import json as _json

    from .backtest import diagnose
    from .data import YahooProvider

    cfg = config.load(args.config)
    hist = YahooProvider(cfg["symbol"]).history(years=3)
    text, rows = diagnose(hist, cfg, args.since)
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    (out / "diagnose.md").write_text(text)
    (out / "diagnose.json").write_text(_json.dumps(rows, indent=2))
    print(text)
    return 0


def cmd_range_report(args) -> int:
    import json as _json

    from .data import YahooProvider
    from .range_setup import report

    cfg = config.load(args.config)
    hist = YahooProvider(cfg["symbol"]).history(years=args.years)
    text, data = report(hist, cfg, args.since)
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    (out / "range.md").write_text(text)
    (out / "range.json").write_text(_json.dumps(data, indent=2, default=str))
    print(text)
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="tslabot", description="TSLA options alert bot (alerts only, never trades)")
    p.add_argument("--config", default=None)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="scan now and print the best setup")
    s.add_argument("--provider", choices=["yahoo", "tradier"])
    s.add_argument("--notify", action="store_true", help="send the alert if it's new")
    s.add_argument("--market-hours-only", action="store_true")
    s.set_defaults(func=cmd_scan)
    b = sub.add_parser("backtest", help="backtest the rules on daily history")
    b.add_argument("--years", type=int, default=12)
    b.add_argument("--csv", help="daily OHLCV csv with a date column instead of downloading")
    b.add_argument("--split", help="YYYY-MM-DD to split the report into two periods")
    b.add_argument("--seeds", type=int, default=20)
    b.set_defaults(func=cmd_backtest)
    cp = sub.add_parser("compare", help="compare exit styles on real history")
    cp.add_argument("--years", type=int, default=12)
    cp.set_defaults(func=cmd_compare)
    dg = sub.add_parser("diagnose", help="every bullish trigger since a date, and how one call would have done")
    dg.add_argument("--since", required=True)
    dg.set_defaults(func=cmd_diagnose)
    rg = sub.add_parser("range-report", help="backtest the range setup and list recent trades")
    rg.add_argument("--years", type=int, default=12)
    rg.add_argument("--since", required=True)
    rg.set_defaults(func=cmd_range_report)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
