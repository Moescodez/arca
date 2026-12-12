#!/usr/bin/env python3
"""CYBORG-LEADER-v1 (Sleeve A): morning single-stock watchlist and discipline journal. One command per step.

    .venv/bin/python scripts/cyborg/cyborg.py morning            # update bars, screen, earnings tags, guard check
    .venv/bin/python scripts/cyborg/cyborg.py plan --ticker NVDA --expiry 2027-01-15 --strike 150 --bid 6.10 --ask 6.30 \
        --oi 12000 --volume 800 --delta 0.52 --underlying 148.20 --invalidation 143.50 --or-high 149.10 --or-low 146.90 \
        --thesis "Leader above rising 20/50, 15-minute range break"
    .venv/bin/python scripts/cyborg/cyborg.py enter --trade L-0001 --contracts 2 --price 6.25 --underlying 148.40
    .venv/bin/python scripts/cyborg/cyborg.py mark  --trade L-0001 --bid 5.10
    .venv/bin/python scripts/cyborg/cyborg.py exit  --trade L-0001 --contracts 2 --price 7.90 --underlying 153.20 --reason reversal_sign
    .venv/bin/python scripts/cyborg/cyborg.py status

Paper trading (owner, 2026-12-07): add --paper to any command. Paper trades live in a journal file of their own and
never mix with live ones. A paper entry is filled at the ask you type and a paper exit at the bid, at the moment you
type them, in a regular session:

    .venv/bin/python scripts/cyborg/cyborg.py morning --paper
    .venv/bin/python scripts/cyborg/cyborg.py plan  --paper --ticker XYZ --expiry 2027-01-15 --strike 100 --bid 5.00 --ask 5.20 ...
    .venv/bin/python scripts/cyborg/cyborg.py enter --paper --trade P-0001 --contracts 1 --bid 5.00 --ask 5.20 --underlying 99.10
    .venv/bin/python scripts/cyborg/cyborg.py mark  --paper --trade P-0001 --bid 4.80
    .venv/bin/python scripts/cyborg/cyborg.py exit  --paper --trade P-0001 --contracts 1 --bid 6.10 --ask 6.30 --underlying 102.00 --reason reversal_sign
    .venv/bin/python scripts/cyborg/cyborg.py scorecard --paper

Every morning run also records the day's list for the auto-paper tracker (the registered forward paper trial
CYBORG-PAPER-TRACKER-v1) and scores the earlier lists on the stored bars; `scorecard --paper` prints its table first.
Run `morning` once every trading day before 18:00 ET: a day with no run has no list.

Times default to now; pass --time HH:MM (Eastern, today) or a full ISO time when you journal later. Journal an entry on
the day of the fill, or on the next session at the latest. An option that expired worthless is
`exit --reason expired --price 0 --contracts <all open> --underlying <the stock's close that day>`: the journal dates it on
the expiry date. Nothing here places an order, and nothing here is evidence of an edge: the list is an untested screen
(docs/cyborg/CYBORG_LEADER_v1.md).
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.cyborg import app, data, guard, journal, paper, paper_ledger, rules  # noqa: E402


def stamp(value: str | None, now: datetime) -> str:
    """None -> now; HH:MM -> today at that Eastern time; anything else must be an ISO time with an offset."""
    if not value:
        return now.isoformat()
    if len(value) <= 5 and ":" in value:
        hh, mm = (int(x) for x in value.split(":"))
        local = now.astimezone(rules.ET).replace(hour=hh, minute=mm, second=0, microsecond=0)
        return local.isoformat()
    return value


def tracker_line(cfg: dict, report: dict, now: datetime) -> str:
    """Record the morning's list for the paper tracker (CYBORG-PAPER-TRACKER-v1) and say where its sample stands.
    The tracker never stops the morning run: a refusal is printed and the run goes on."""
    try:
        snap = paper_ledger.snapshot(cfg, report, now)
        return paper_ledger.morning_line(snap, paper_ledger.settle(cfg, now) if snap["status"] != "OFF" else None)
    except (paper_ledger.TrackerError, data.DataError, PermissionError, ValueError, OSError) as exc:
        return f"Paper tracker: refused: {exc}"


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("morning", help="update the store, build the watchlist, check the open trades")
    m.add_argument("--offline", action="store_true", help="no request: use what is stored")
    m.add_argument("--paper", action="store_true", help="check the paper journal's trades")
    p = sub.add_parser("plan", help="record a plan; rule failures are stored as PLAN_REJECTED")
    for name, kind in (("ticker", str), ("expiry", str), ("strike", float), ("bid", float), ("ask", float), ("oi", int), ("volume", int),
                       ("delta", float), ("underlying", float), ("invalidation", float), ("or-high", float), ("or-low", float), ("thesis", str)):
        p.add_argument(f"--{name}", type=kind, required=True)
    p.add_argument("--or-minutes", type=int, default=15)
    p.add_argument("--iv", type=float)
    p.add_argument("--quote-time")
    p.add_argument("--ack-earnings", action="store_true", help="you have read the pre-earnings warning and plan anyway")
    p.add_argument("--paper", action="store_true")
    p.add_argument("--tag", action="append", default=[])
    e = sub.add_parser("enter", help="record the fill you made at the broker")
    x = sub.add_parser("exit", help="record an exit you made at the broker")
    for s in (e, x):
        s.add_argument("--trade", required=True)
        s.add_argument("--contracts", type=int, required=True)
        s.add_argument("--price", type=float, help="your fill at the broker (live trades)")
        s.add_argument("--bid", type=float, help="paper trades: the bid on the order ticket now")
        s.add_argument("--ask", type=float, help="paper trades: the ask on the order ticket now")
        s.add_argument("--underlying", type=float, required=True)
        s.add_argument("--fees", type=float, default=0.0)
        s.add_argument("--time")
        s.add_argument("--paper", action="store_true", help="a paper trade: filled at the ask (entry) or the bid (exit) you type")
    x.add_argument("--reason", required=True, choices=journal.EXIT_REASONS)
    x.add_argument("--note", default="")
    k = sub.add_parser("mark", help="record the option's bid; checks the premium stop")
    k.add_argument("--trade", required=True)
    k.add_argument("--bid", type=float, required=True)
    k.add_argument("--underlying", type=float)
    k.add_argument("--time")
    k.add_argument("--paper", action="store_true")
    n = sub.add_parser("note")
    n.add_argument("--trade", required=True)
    n.add_argument("--text", required=True)
    n.add_argument("--paper", action="store_true")
    c = sub.add_parser("correct", help="fix a typo in an ENTRY or EXIT; the original line stays")
    c.add_argument("--trade", required=True)
    c.add_argument("--event", required=True, help="event_id of the ENTRY or EXIT")
    c.add_argument("--set", action="append", required=True, metavar="FIELD=VALUE")
    c.add_argument("--why", required=True)
    c.add_argument("--paper", action="store_true")
    st = sub.add_parser("status", help="journal check, open trades and the discipline scorecard")
    st.add_argument("--paper", action="store_true")
    sc = sub.add_parser("scorecard", help="the scorecard as a table; with --paper, the paper week's two tables")
    sc.add_argument("--paper", action="store_true")
    a = ap.parse_args(argv)
    cfg, now = rules.load(), now or datetime.now(timezone.utc)
    book = "PAPER" if a.paper else "LIVE"
    jpath, other = journal.path_for(book), journal.path_for("LIVE" if a.paper else "PAPER")
    try:
        if a.paper and getattr(a, "time", None):
            raise journal.JournalError("a paper fill or mark carries the journal's clock: --time is not taken with --paper")
        if a.cmd == "morning":
            report = app.morning(cfg, now, network=not a.offline, journal_path=jpath, other_journal=other, also_held=paper_ledger.keep(now))
            print(app.render(report))
            print(tracker_line(cfg, report, now))
        elif a.cmd == "plan":
            inputs = app.plan_inputs(cfg, now, a.ticker, date.fromisoformat(a.expiry))
            quote = {"source": cfg["options"]["quote_source"], "quote_time": stamp(a.quote_time, now), "bid": a.bid, "ask": a.ask,
                     "open_interest": a.oi, "volume": a.volume, "delta": a.delta, **({"iv": a.iv} if a.iv is not None else {})}
            row = journal.plan(mode=book, underlying=a.ticker, expiry=a.expiry, strike=a.strike, quote=quote,
                               underlying_price=a.underlying, invalidation_level=a.invalidation,
                               opening_range={"high": a.or_high, "low": a.or_low, "minutes": a.or_minutes}, thesis=a.thesis,
                               ack_earnings=a.ack_earnings, tags=a.tag, now=now, path=jpath, cfg=cfg, **inputs)
            pl = row["payload"]
            if row["event_type"] == "PLAN_REJECTED":
                print(f"{row['trade_id']} PLAN REJECTED. No entry can be recorded on it.")
                for r in pl.get("reasons") or pl["gate"]["reasons"]:
                    print(f"  - {r}")
                return 2
            print(f"{row['trade_id']} {'PAPER ' if a.paper else ''}PLAN recorded: {pl['contract']['occ_symbol']}, {pl['gate']['dte']} days to expiry.")
            print(f"  invalidation {pl['guardrails']['invalidation_level']} | premium stop {pl['guardrails']['premium_stop_pct']:.0f}% below your fill | "
                  f"exit by {pl['guardrails']['exit_by']}")
            print(f"  earnings: {pl['earnings']['reason']}")
        elif a.cmd == "enter":
            row = journal.enter(trade_id=a.trade, quantity=a.contracts, avg_price=a.price, fill_time=stamp(a.time, now),
                                underlying_at_entry=a.underlying, fees_usd=a.fees, quote={"bid": a.bid, "ask": a.ask} if a.paper else None,
                                now=now, path=jpath, cfg=cfg)
            d, q = row["payload"]["derived"], row["payload"]["raw"].get("quote")
            print(f"{a.trade} {'PAPER ' if a.paper else ''}ENTRY recorded" + (f" at the ask {q['ask']} (bid {q['bid']}; mid {q['mid']} for reference only)" if q else "")
                  + f". R (premium paid) ${d['r_usd']:,.2f}. Premium stop {d['premium_stop']}. Exit by {d['exit_by']}."
                  + (f" Flags: {', '.join(d['flags'])}." if d["flags"] else ""))
            print(f"  event {row['event_id']} (needed only to correct a typo; correct it before the trade is settled)")
        elif a.cmd == "mark":
            row = journal.mark(trade_id=a.trade, bid=a.bid, mark_time=stamp(a.time, now), underlying=a.underlying, now=now, path=jpath, cfg=cfg)
            pl = row["payload"]
            print(f"{a.trade} MARK {pl['bid']} (stop {pl['premium_stop']})." + (" STOP BREACHED: exit now." if pl["stop_breached"] else ""))
        elif a.cmd == "exit":
            row = journal.exit(trade_id=a.trade, quantity=a.contracts, avg_price=a.price, fill_time=stamp(a.time, now),
                               underlying_at_exit=a.underlying, reason=a.reason, fees_usd=a.fees, note=a.note,
                               quote={"bid": a.bid, "ask": a.ask} if a.paper and a.reason != "expired" else None, now=now, path=jpath, cfg=cfg)
            d, q = row["payload"]["derived"], row["payload"]["raw"].get("quote")
            print(f"{a.trade} {'PAPER ' if a.paper else ''}EXIT recorded for {d['exit_session']}" + (f" at the bid {q['bid']} (ask {q['ask']})" if q else "")
                  + f": ${d['pnl_usd']:,.2f} ({d['r_multiple']:+.2f}R, premium {d['premium_return_pct']:+.1f}%)."
                  + (f" Flags: {', '.join(d['flags'])}." if d["flags"] else ""))
            print(f"  event {row['event_id']} (needed only to correct a typo; correct it before the trade is settled)")
        elif a.cmd == "note":
            journal.note(trade_id=a.trade, text=a.text, now=now, path=jpath, cfg=cfg)
            print("NOTE recorded.")
        elif a.cmd == "correct":
            fields = {}
            for item in a.set:
                key, _, val = item.partition("=")
                fields[key] = val if key in ("fill_time", "reason") else int(val) if key == "quantity" else float(val)
            journal.correct(trade_id=a.trade, event_id=a.event, fields=fields, why=a.why, now=now, path=jpath, cfg=cfg)
            print("CORRECTION recorded.")
        elif a.cmd == "status":
            trades = journal.state(journal.read(jpath), cfg)
            stored = data.stored_sessions()
            print(json.dumps({"book": book, "journal": journal.verify(jpath), "store": {"sessions": len(stored), "last": stored[-1].isoformat() if stored else None},
                              "open": [{"trade_id": t["trade_id"], "contract": t["plan"]["contract"]["occ_symbol"], "open": t["open_quantity"],
                                        "exit_by": t["entry"]["exit_by"], "premium_stop": t["entry"]["premium_stop"]}
                                       for t in trades.values() if t["status"] == "OPEN"],
                              "scorecard": guard.scorecard(trades, cfg, stored[-1] if stored else None, book)}, indent=1))
        elif a.cmd == "scorecard":
            print(paper.render(paper.scorecard(cfg, now, journal_path=jpath)))
    except (journal.JournalError, data.DataError, PermissionError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
