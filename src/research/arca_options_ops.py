"""ARCA OPTIONS operations: the weekly scan and the daily marks that make journaled ideas measurable (research only).

Owner directive 2026-11-20 (ARCA NEXT EXECUTION PRIORITIES). It adds no strategy rule. It applies the existing rules
(`arca_options_scan.exit_decision` and `outcome`, evaluation method `arca_options_eval_v1`) on a schedule.

- **Calendar:** the NYSE calendar already bound by the MNQ-C1 forward protocol (reports/paper/forward/TF-PAPER-MNQ-C1-v2/
  CALENDAR.json, retrieved from nyse.com 2026-11-10, sessions to 2028-11-30). Early closes are recorded there in Central
  time (12:00 CT = 13:00 ET). Cboe's 2026 options holiday schedule gives the same RTH close on 2026-11-27: 09:30-13:00 ET.
- **Mark time:** 30 minutes before the regular close (15:30 ET; 12:30 ET on an early close). A mark outside a 30-minute
  window starting then is refused, so a late or early launch cannot record an off-time quote.
- **Marks:** both legs' bid and ask with the provider's fetch time, its quote time when it has one, open interest, IV and
  the fail-closed quote gate result. They are appended to their own hash-chained file, never to the ideas journal.
- **Grades:**
  - VERIFIED: a QUALIFIED idea whose two legs pass the gate as VERIFIED_LIVE (per-contract quote time, real-time feed);
  - PROVISIONAL_YAHOO: everything else. Yahoo gives no quote time, so every Yahoo-based mark and outcome is provisional
    and never counts as a verified prediction.
- **Invalidation:** the rule is "a daily close beyond the level". At mark time the day's close is not final, so the
  last *final* close is used (causal; an invalidation is acted on at the next mark).
- **Exit value:** long bid minus short ask, from gated quotes only. If an exit rule fires with no gated two-sided quote,
  the mark records EXIT_PENDING_QUOTE and the next session's first gated quote closes it (evaluation method v1).
- **Ideas marked:** every QUALIFIED or CONDITIONAL row of any rules version until it exits, including the legacy
  2026-11-16 ideas (rules v1). PUBLISHED_NOT_QUALIFIED rows are never scored.
"""
from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

from src.research import arca_options_scan as S
from src.research.arca_options_brief import check_quote

ROOT = Path(__file__).resolve().parents[2]
ET = ZoneInfo("America/New_York")
CT = ZoneInfo("America/Chicago")
CALENDAR = ROOT / "reports/paper/forward/TF-PAPER-MNQ-C1-v2/CALENDAR.json"
MARKS = ROOT / "data/journal/arca_options_marks.jsonl"
REGULAR_CLOSE_ET = time(16, 0)
MARK_LEAD = timedelta(minutes=30)
MARK_WINDOW = timedelta(minutes=30)
SCAN_FROM_ET = time(10, 30)
OPS_VERSION = "arca_options_ops_v1"
SCORED_KINDS = ("QUALIFIED", "CONDITIONAL")


# ------------------------------------------------------------------------------------------------------ calendar
def load_calendar(path: Path = CALENDAR) -> Dict[str, Any]:
    cal = json.loads(Path(path).read_text())
    return {"sessions": set(cal["scheduled_sessions"]), "early_close_ct": dict(cal.get("early_close", {})),
            "last": max(cal["scheduled_sessions"]), "source": cal.get("source", "")[:120]}


def close_et(day: date, cal: Dict[str, Any]) -> Optional[datetime]:
    """The regular-session close in ET, or None when the calendar has no session that day."""
    key = day.isoformat()
    if key not in cal["sessions"]:
        return None
    if key in cal["early_close_ct"]:
        hh, mm = map(int, cal["early_close_ct"][key].split(":"))
        return datetime.combine(day, time(hh, mm), CT).astimezone(ET)
    return datetime.combine(day, REGULAR_CLOSE_ET, ET)


def mark_time_et(day: date, cal: Dict[str, Any]) -> Optional[datetime]:
    close = close_et(day, cal)
    return None if close is None else close - MARK_LEAD


def mark_due(now: datetime, cal: Dict[str, Any]) -> Dict[str, Any]:
    local = now.astimezone(ET)
    day = local.date()
    if day.isoformat() > cal["last"]:
        return {"due": False, "reason": f"beyond the bound calendar (ends {cal['last']})"}
    at = mark_time_et(day, cal)
    if at is None:
        return {"due": False, "reason": f"{day} is not a scheduled session"}
    if not (at <= local < at + MARK_WINDOW):
        return {"due": False, "reason": f"mark time is {at.strftime('%H:%M')} ET (window {MARK_WINDOW.seconds // 60} min); now {local.strftime('%H:%M')} ET",
                "mark_time_et": at.isoformat()}
    return {"due": True, "session": day.isoformat(), "mark_time_et": at.isoformat(), "early_close": day.isoformat() in cal["early_close_ct"]}


def scan_due(now: datetime, cal: Dict[str, Any], ideas_path: Path = S.JOURNAL) -> Dict[str, Any]:
    """The weekly scan runs once, at or after 10:30 ET on the week's first scheduled session (Monday unless a holiday)."""
    local = now.astimezone(ET)
    day = local.date()
    if day.isoformat() not in cal["sessions"]:
        return {"due": False, "reason": f"{day} is not a scheduled session"}
    monday = day - timedelta(days=day.weekday())
    first = next((monday + timedelta(days=i) for i in range(5) if (monday + timedelta(days=i)).isoformat() in cal["sessions"]), None)
    if first != day:
        return {"due": False, "reason": f"the week's scan day is {first}"}
    if local.time() < SCAN_FROM_ET or local >= close_et(day, cal):
        return {"due": False, "reason": f"scan window is {SCAN_FROM_ET.strftime('%H:%M')} ET to the close"}
    done = [r for r in _rows(ideas_path) if r.get("rules_version") == S.RULES_VERSION_V2
            and str(r.get("published_at", ""))[:10] >= monday.isoformat()]
    if done:
        return {"due": False, "reason": f"this week's {S.RULES_VERSION_V2} scan is already journaled"}
    return {"due": True, "session": day.isoformat()}


# --------------------------------------------------------------------------------------------------------- marks
def _rows(path: Path) -> List[Dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def open_ideas(ideas_path: Path = S.JOURNAL, marks_path: Path = MARKS) -> List[Dict[str, Any]]:
    closed = {m["idea_id"] for m in _rows(marks_path) if m.get("event") == "OUTCOME"}
    return [r for r in _rows(ideas_path) if r.get("kind") in SCORED_KINDS and r.get("idea_id") not in closed]


def _leg_record(c: Optional[Dict[str, Any]], now: datetime) -> Dict[str, Any]:
    if not c:
        return {"found": False, "gate": {"status": "REJECTED", "reasons": ["contract not in the fetched chain"]}}
    quote = S._leg_quote(c)
    return {"found": True, "contract": c.get("contract_symbol"), "source": c.get("source"),
            "fetched_at": quote["fetched_at"], "quote_time": c.get("quote_time"),
            "observation_time_basis": c.get("observation_time_basis"), "bid": c.get("bid"), "ask": c.get("ask"),
            "last": c.get("last_price"), "open_interest": c.get("open_interest"), "implied_volatility": c.get("implied_volatility"),
            "quote_flags": c.get("quote_flags"), "gate": check_quote(quote, now=now)}


def _last_final_close(closes, now: datetime) -> tuple[Optional[str], Optional[float]]:
    """Latest close dated before today's session (today's close is not final at mark time)."""
    if closes is None or len(closes) == 0:
        return None, None
    today = now.astimezone(ET).date()
    past = closes[[d.date() < today if hasattr(d, "date") else str(d)[:10] < today.isoformat() for d in closes.index]]
    if len(past) == 0:
        return None, None
    return str(past.index[-1])[:10], float(past.iloc[-1])


def mark_ideas(now: datetime, *, cal: Dict[str, Any], chain_fn: Callable = S.fetch_options_chain,
               history_fn: Callable = S._yahoo_closes, ideas_path: Path = S.JOURNAL, marks_path: Path = MARKS,
               force: bool = False) -> List[Dict[str, Any]]:
    due = mark_due(now, cal)
    if not due["due"] and not force:
        raise ValueError(f"refused: not mark time ({due['reason']})")
    session = now.astimezone(ET).date().isoformat()
    existing = _rows(marks_path)
    if any(m.get("session") == session and m.get("event") == "MARK" for m in existing):
        raise ValueError(f"refused: {session} is already marked")
    pending = {m["idea_id"]: m for m in existing if m.get("event") == "MARK" and m.get("decision", {}).get("status") == "EXIT_PENDING_QUOTE"}
    written: List[Dict[str, Any]] = []
    chains: Dict[str, Dict[str, Any]] = {}
    for row in open_ideas(ideas_path, marks_path):
        idea, ticker = row["idea"], row["ticker"]
        if ticker not in chains:
            dtes = [r["idea"].get("days_to_expiration") or 0 for r in open_ideas(ideas_path, marks_path) if r["ticker"] == ticker]
            chains[ticker] = chain_fn(ticker, min_dte=0, max_dte=max(dtes + [460]))
        contracts = {c.get("contract_symbol"): c for c in chains[ticker].get("contracts") or []}
        legs = {k: _leg_record(contracts.get(idea[k]["contract_symbol"]), now) for k in ("long", "short")}
        two_sided = all(l["gate"]["status"] != "REJECTED" for l in legs.values())
        exit_value = round(legs["long"]["bid"] - legs["short"]["ask"], 4) if two_sided else None
        verified = row.get("kind") == "QUALIFIED" and all(l["gate"]["status"] == "VERIFIED_LIVE" for l in legs.values())
        try:
            close_date, close = _last_final_close(history_fn(ticker), now)
        except Exception as exc:  # reported, never filled in
            close_date, close = None, None
            legs["underlying_error"] = str(exc)[:120]
        rule = S.exit_decision(row, exit_value=exit_value, underlying_close=close, today=now.astimezone(ET).date())
        if row["idea_id"] in pending and rule is None:
            rule = pending[row["idea_id"]]["decision"]["rule"]       # a fired exit waits only for a gated quote
        status = "HOLD" if rule is None else ("EXIT" if exit_value is not None else "EXIT_PENDING_QUOTE")
        mark = {"schema": "arca.options.mark.v1", "event": "MARK", "ops_version": OPS_VERSION, "idea_id": row["idea_id"],
                "ticker": ticker, "horizon": row.get("horizon"), "idea_rules_version": row.get("rules_version"),
                "idea_kind": row.get("kind"), "session": session, "marked_at": now.astimezone(timezone.utc).replace(microsecond=0).isoformat(),
                "mark_time_et": due.get("mark_time_et"), "early_close": due.get("early_close"),
                "grade": "VERIFIED" if verified else "PROVISIONAL_YAHOO", "legs": legs,
                "exit_value_long_bid_minus_short_ask": exit_value,
                "underlying_last_final_close": {"date": close_date, "close": close},
                "decision": {"rule": rule, "status": status}, "chain_status": chains[ticker].get("provider_status")}
        written.append(S._append(mark, marks_path))
        if status == "EXIT":
            out = {"schema": "arca.options.mark.v1", "event": "OUTCOME", "ops_version": OPS_VERSION, "idea_id": row["idea_id"],
                   "ticker": ticker, "session": session, "exit_rule": rule, "grade": mark["grade"],
                   "counts_as_verified_prediction": verified, **S.outcome(row, exit_value),
                   "entry_debit": row["entry"]["natural_debit"], "evaluation_method": row.get("evaluation_method", {}).get("version")}
            written.append(S._append(out, marks_path))
    return written


def status(now: datetime, cal: Dict[str, Any], ideas_path: Path = S.JOURNAL, marks_path: Path = MARKS) -> Dict[str, Any]:
    marks = _rows(marks_path)
    outcomes = [m for m in marks if m.get("event") == "OUTCOME"]
    return {"now_et": now.astimezone(ET).isoformat(timespec="minutes"), "mark": mark_due(now, cal), "scan": scan_due(now, cal, ideas_path),
            "open_ideas": [{"idea_id": r["idea_id"], "kind": r["kind"], "rules": r.get("rules_version"),
                            "expiration": r["idea"].get("expiration")} for r in open_ideas(ideas_path, marks_path)],
            "marks": sum(m.get("event") == "MARK" for m in marks), "outcomes": len(outcomes),
            "verified_outcomes": sum(bool(m.get("counts_as_verified_prediction")) for m in outcomes),
            "provisional_outcomes": sum(not m.get("counts_as_verified_prediction") for m in outcomes),
            "marks_chain": S.verify_journal(marks_path)["status"] if Path(marks_path).exists() else "empty"}
