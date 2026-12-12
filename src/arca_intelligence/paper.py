"""Read-only views of Arca's paper-trading journals for the workstation: causal replay frames, forward state,
performance and Tradeify account traces. It never writes, runs a strategy or recomputes a decision.

Authority: every candle comes from the journal's own feed (hash-checked), every signal, decision, order, fill, exit,
risk event and balance from the journal itself, and positions and P&L from the engine's own ledger reducer applied to
the events visible at the cursor. Nothing is invented.

Causality (`visible_at`): a journal event becomes visible when the engine could have known it.
- Decision-time events (RUN_STARTED, ACCOUNT_OPENED, SESSION, SIGNAL, DECISION, and an entry ORDER_SUBMITTED/ACKED)
  are stamped at a minute's close, when the strategy decided: visible at `at_ms`.
- Minute-processing events (fills, exits, cancellations, stop and target orders, risk events, halts) are stamped at
  the open of the minute they were resolved in, but depend on that whole minute's range: visible at `at_ms + 60 s`.
- END_OF_DAY is written after the session's final close: visible at `at_ms`.
A candle is visible once complete: start + 60 s <= cursor. So no frame can show what had not happened yet.

Mode labels are fixed by the journal's run mode and can never be confused:
HISTORICAL_REPRODUCTION -> HISTORICAL REPLAY, SYNTHETIC -> SYNTHETIC DEMONSTRATION, FORWARD_EOD -> FORWARD PAPER · DELAYED DATA
(end-of-day simulation on bars the provider completes about 8 h late), FORWARD_LIVE -> FORWARD PAPER · REAL-TIME (no such
run exists: no licensed real-time feed).
"""
from __future__ import annotations

import hashlib
import json
import sys
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from src.arca_intelligence import data
from src.paper_execution import forward_versions, ledger

ROOT = Path(__file__).resolve().parents[2]
ET = ZoneInfo("America/New_York")
PAPER = ROOT / "reports/paper"
FORWARD = PAPER / "forward" / forward_versions.ACTIVE      # v2 supersedes v1, which was never evaluated
HISTORICAL = PAPER / "c1_trade_reconciliation_v3"
REHEARSALS = PAPER / "rehearsal"
TRADEIFY = PAPER / "tradeify_comparison_v1/RESULT.json"
EXPERIMENT_RUNS = {"c1_independent_02": ROOT / "reports/research/c1_hist_b_v1/runs"}   # experiments.EXPERIMENTS keys
INDEPENDENT = "INDEPENDENT HISTORICAL TEST"
INDEPENDENT_FEED = "preregistered_independent_historical"
FORWARD_DELAYED, FORWARD_REALTIME = "FORWARD PAPER · DELAYED DATA", "FORWARD PAPER · REAL-TIME"
MODE_LABEL = {"HISTORICAL_REPRODUCTION": "HISTORICAL REPLAY", "HISTORICAL_REPLAY": "HISTORICAL REPLAY",
              "SYNTHETIC": "SYNTHETIC DEMONSTRATION", "FORWARD_EOD": FORWARD_DELAYED,
              "FORWARD_LIVE": FORWARD_REALTIME, "FORWARD_OBSERVATION": "UNREGISTERED OBSERVATION"}
# What each category's figures can and cannot support, shown beside every metric table.
EVIDENCE_NOTE = {
    "HISTORICAL REPLAY": "Development data, already studied: descriptive only. Not new evidence and not validation.",
    "SYNTHETIC DEMONSTRATION": "Made-up prices: these figures are evidence of nothing except that the engine runs.",
    FORWARD_DELAYED: "Pre-registered forward test on simulated fills. Only the registered evaluation's verdict counts; until it "
                     "has 250 primary trades the verdict is INSUFFICIENT_EVIDENCE and every figure here is descriptive.",
    FORWARD_REALTIME: "Real-time paper trading. Not available: no licensed real-time feed.",
    "UNREGISTERED OBSERVATION": "Not registered: not evidence.",
    INDEPENDENT: "Preregistered test of the unchanged rule on history it never saw, run once; simulated fills. Its registered "
                 "verdict is the evidence; PRELIMINARY until the external audit is recorded.",
}
SUPPORT_TRADES = 250                                              # forward_stats.SUPPORT_TRADES (pinned source)
DECISION_TIME = {"RUN_STARTED", "ACCOUNT_OPENED", "SESSION", "SIGNAL", "DECISION", "END_OF_DAY"}
TICK = 0.25
TICK_VALUE_CENTS = 50
WARMUP = 20


class PaperRefused(ValueError):
    """Unknown run, session or source; or a provenance check failed."""


# ---- discovery --------------------------------------------------------------------------------------------------
def _folders() -> list[tuple[str, Path]]:
    """Only these fixed places hold journals the workstation may show."""
    out = []
    for run in ("v2_slip1", "ioc_slip1", "v2fills_slip1", "v2_slip3", "ioc_slip3", "v2fills_slip3"):
        out.append((f"historical:{run}", HISTORICAL / run))
    if REHEARSALS.exists():
        for stamp in sorted(p.name for p in REHEARSALS.iterdir() if p.is_dir()):
            for run in ("c1_s1", "c1_s3", "control_s1"):
                out.append((f"synthetic:{stamp}:{run}", REHEARSALS / stamp / "day_by_day" / run))
    for run in ("c1_s1", "c1_s3", "control_s1"):
        out.append((f"forward:{run}", FORWARD / run))
    for key, folder in EXPERIMENT_RUNS.items():                 # completed registered experiments, read-only
        for run in ("q_s1", "q_s3", "control_q_s1", "acct_s1"):
            out.append((f"experiment:{key}:{run}", folder / run))
    return [(key, path) for key, path in out if (path / "journal.jsonl").exists()]


_cache: dict[str, tuple[tuple[int, float], dict]] = {}
_lock = threading.Lock()


def _read(path: Path) -> dict:
    """Rows of a verified journal (every checksum link re-checked on load), cached by size and mtime."""
    from src.paper_execution.journal import Journal
    journal = path / "journal.jsonl"
    stat = journal.stat()
    key = (stat.st_size, stat.st_mtime)
    with _lock:
        hit = _cache.get(str(path))
        if hit and hit[0] == key:
            return hit[1]
    rows = Journal(journal).rows()
    report = json.loads((path / "report.json").read_text()) if (path / "report.json").exists() else None
    start = next(r["event"] for r in rows if r["event"]["type"] == "RUN_STARTED")
    sessions = [(r["event"]["session"], r["event"]["role"], r["event"]) for r in rows if r["event"]["type"] == "SESSION"]
    if not sessions:
        sessions = [(d, "EVALUATION", {}) for d in sorted({_session_of(r["at_ms"]) for r in rows if r["event"]["type"] == "END_OF_DAY"})]
    body = {"rows": rows, "report": report, "start": start, "sessions": sessions, "tip": rows[-1]["checksum"],
            "sha256": hashlib.sha256(journal.read_bytes()).hexdigest()}
    with _lock:
        _cache[str(path)] = (key, body)
    return body


def mode_label(start: dict) -> str:
    """The display category. A preregistered independent historical test is never shown as a development replay."""
    if start["mode"] == "HISTORICAL_REPLAY" and start.get("feed", {}).get("kind") == INDEPENDENT_FEED:
        return INDEPENDENT
    return MODE_LABEL[start["mode"]]


def _session_of(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone(ET).date().isoformat()


def _wall(ms: int) -> int:
    """True UTC milliseconds -> the app's chart basis: ET wall clock as UTC epoch seconds."""
    local = datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone(ET).replace(tzinfo=None)
    return int((local - datetime(1970, 1, 1)).total_seconds())


def catalog() -> dict[str, Any]:
    runs = []
    for key, path in _folders():
        body = _read(path)
        start, report = body["start"], body["report"]
        mode = start["mode"]
        arms = [a["account"] for a in start["arms"]]
        traded = sorted({t["session"] for a in (report or {}).get("arms", {}).values() for t in a["trades"]})
        runs.append({"id": key, "mode": mode, "mode_label": mode_label(start), "run_id": start["run_id"],
                     "strategy": start["strategy"].get("config", {}), "strategy_source_sha256": start["strategy"]["source_sha256"],
                     "execution": start["execution"], "registration": start.get("registration"),
                     "feed": {k: v for k, v in start["feed"].items() if k in ("kind", "product", "snapshot", "sha256", "protocol_sha256",
                                                                              "spec_sha256", "admission_binding_sha256")},
                     "arms": [{"account": a, "reward": next(x["reward"] for x in start["arms"] if x["account"] == a)} for a in arms],
                     "sessions": [{"session": d, "role": role, "traded": d in traded} for d, role, _ in body["sessions"]],
                     "journal": str((path / "journal.jsonl").relative_to(ROOT)), "journal_sha256": body["sha256"],
                     "journal_tip": body["tip"], "rows": len(body["rows"]),
                     "label": (report or {}).get("label")})
    return {"runs": runs, "causality": "Candles appear when complete; decisions at the minute close; fills, exits and "
                                      "risk events one minute after the minute they resolved in."}


def _run(run_id: str) -> tuple[Path, dict]:
    for key, path in _folders():
        if key == run_id:
            return path, _read(path)
    raise PaperRefused(f"{run_id} is not a catalogued paper journal")


# ---- bars -------------------------------------------------------------------------------------------------------
def _minutes(body: dict, path: Path, session: str) -> list[dict]:
    """1-minute bars of one session from the journal's own feed, with a provenance check per source."""
    feed = body["start"]["feed"]
    kind, mode = feed.get("kind"), body["start"]["mode"]
    if mode == "SYNTHETIC":                                     # chosen by mode first: never real bars for a rehearsal
        if path.parent.name != "day_by_day" or not path.is_relative_to(REHEARSALS):
            raise PaperRefused("a synthetic journal must come from a rehearsal folder")
        raw = pd.read_json(path.parents[1] / "data" / f"{session}.json", orient="split", convert_dates=False)
        from src.research.prospective_futures_collector import _normalize
        frame, _ = _normalize(raw, "NQZ6", date.fromisoformat(session), require_complete_rth=False)
        if frame is None:
            return []
        return _rows(frame.timestamp_et, frame, session)
    if kind == "development_snapshot" and mode in ("HISTORICAL_REPRODUCTION", "HISTORICAL_REPLAY"):
        frame, sha = data._frame("MNQ")
        if sha != feed.get("sha256"):
            raise PaperRefused("the admitted MNQ snapshot is not the one this journal was built from")
        day = frame[frame.session_end_date == session]
        stamps, rows = day.bar_start_et, day
    elif kind == INDEPENDENT_FEED and mode == "HISTORICAL_REPLAY":
        from src.arca_intelligence import experiments
        key = next((k for k, folder in EXPERIMENT_RUNS.items() if path.is_relative_to(folder)), None)
        if key is None:
            raise PaperRefused("an experiment journal must come from its experiment folder")
        binding, binding_file, _ = experiments._binding(experiments.EXPERIMENTS[key])
        if feed.get("admission_binding_sha256") != experiments._sha(experiments.EXPERIMENTS[key]["dir"] / binding_file):
            raise PaperRefused("this journal was not built under the experiment's current admission binding")
        if session not in binding["warmup"] and session not in binding["evaluation_sessions"]:
            raise PaperRefused(f"{session} is not an admitted session of this experiment")
        day = experiments.session_bars(key, session)              # hash-checked against the binding
        stamps, rows = day.timestamp_et, day
    else:
        if kind == "prospective_collector" and mode in ("FORWARD_EOD", "FORWARD_LIVE"):
            if str(ROOT / "scripts" / "paper") not in sys.path:
                sys.path.insert(0, str(ROOT / "scripts" / "paper"))
            from forward_eod import forward_sessions, load_raw
            match = [r for r in forward_sessions(feed.get("product", "NQ")) if r["session"] == session]
            if not match:
                raise PaperRefused(f"{session} was not admitted by the collector")
            raw = load_raw(match[0]["contract"], session)          # receipted, hash-checked
            contract = match[0]["contract"]
        else:
            raise PaperRefused(f"no bar source for feed {kind!r}")
        from src.research.prospective_futures_collector import _normalize
        frame, issues = _normalize(raw, contract, date.fromisoformat(session), require_complete_rth=False)
        if frame is None:
            return []
        stamps, rows = frame.timestamp_et, frame
    return _rows(stamps, rows, session)


def _rows(stamps, rows, session: str) -> list[dict]:
    return [{"start_ms": int(t.tz_convert("UTC").timestamp() * 1000), "time": _wall(int(t.tz_convert("UTC").timestamp() * 1000)),
             "open": float(o), "high": float(h), "low": float(lo), "close": float(c), "volume": float(v), "session": session}
            for t, o, h, lo, c, v in zip(stamps, rows.open, rows.high, rows.low, rows.close, rows.volume)]


# ---- causal frame -----------------------------------------------------------------------------------------------
def visible_at(row: dict) -> int:
    e = row["event"]
    if e["type"] in DECISION_TIME:
        return row["at_ms"]
    if e["type"] in ("ORDER_SUBMITTED", "ORDER_ACKED") and not e.get("reduce_only", True) and e["type"] == "ORDER_SUBMITTED":
        return row["at_ms"]                                     # an entry, submitted at the decision close
    return row["at_ms"] + 60_000


def _entry_ids(rows: list[dict]) -> set[str]:
    return {r["event"]["order_id"] for r in rows if r["event"]["type"] == "ORDER_SUBMITTED" and not r["event"]["reduce_only"]}


def _visible_at_all(rows: list[dict]) -> list[int]:
    entries = _entry_ids(rows)
    out = []
    for r in rows:
        e = r["event"]
        if e["type"] == "ORDER_ACKED" and e["order_id"] in entries:
            out.append(r["at_ms"])                              # the entry's acknowledgement comes with its submission
        else:
            out.append(visible_at(r))
    return out


def frame(run_id: str, session: str, cursor_ms: int | None = None, until: str | None = None) -> dict[str, Any]:
    path, body = _run(run_id)
    if session not in [d for d, _, _ in body["sessions"]]:
        raise PaperRefused(f"{session} is not a session of {run_id}")
    minutes = _minutes(body, path, session)
    if not minutes:
        raise PaperRefused(f"{session} has no admitted bars")
    open_ms, close_ms = minutes[0]["start_ms"], minutes[-1]["start_ms"] + 60_000
    rows, seen = body["rows"], _visible_at_all(body["rows"])
    cursor = open_ms if cursor_ms is None else max(open_ms, min(int(cursor_ms), close_ms + 120_000))
    if until == "event":                                        # jump to the next event, learned only by arriving
        later = sorted(v for v, r in zip(seen, rows) if v > cursor and open_ms <= v <= close_ms + 120_000
                       and r["event"]["type"] not in ("ORDER_ACKED",))
        cursor = later[0] if later else close_ms + 120_000
    visible = [(v, r) for v, r in zip(seen, rows) if v <= cursor]
    state = ledger.empty()
    for _, r in sorted(visible, key=lambda x: x[1]["seq"]):
        state = ledger.apply_in_place(state, r["event"])
    bars = [b for b in minutes if b["start_ms"] + 60_000 <= cursor]
    last_close = bars[-1]["close"] if bars else None
    start = body["start"]
    arms = []
    for arm in start["arms"]:
        name = arm["account"]
        acct = state["accounts"].get(name)
        if acct is None:
            continue
        eods = [b for d, b in acct.get("end_of_day", []) if d < session]
        session_start = eods[-1] if eods else acct["starting_balance_cents"]
        cash = ledger.cash_cents(state, name)
        pos = acct["positions"].get("MNQ") or {"side": 0, "lots": []}
        qty = sum(q for q, _ in pos["lots"])
        avg = sum(q * p for q, p in pos["lots"]) / qty if qty else None
        unreal = (pos["side"] * (last_close / TICK - avg) * qty * TICK_VALUE_CENTS) if qty and last_close is not None else 0
        working = [{"order_id": oid, "role": oid.rsplit(":", 1)[1] if oid.rsplit(":", 1)[1] in ("stop", "target") else "entry",
                    "kind": o["kind"], "side": o["side"], "quantity": o["quantity"] - o["filled"],
                    "price": None if o["price_ticks"] is None else o["price_ticks"] * TICK}
                   for oid, o in state["orders"].items() if o["account"] == name and o["status"] in ledger.OPEN]
        arms.append({"account": name, "reward": arm["reward"], "balance_cents": cash, "session_start_cents": session_start,
                     "session_realized_cents": cash - session_start, "unrealized_cents": round(unreal),
                     "position": {"side": pos["side"], "quantity": qty, "average_price": None if avg is None else avg * TICK},
                     "working_orders": working, "halted": acct["halted"], "halt_reason": acct["halt_reason"],
                     "risk_events_today": [e["rule"] for e in acct.get("risk_events", []) if e.get("trade_date") == session]})
    trades = _visible_trades(body, session, cursor, seen)
    today = [(v, r) for v, r in visible if open_ms - 60_000 <= r["at_ms"] <= close_ms + 120_000]
    return {"run": run_id, "mode": start["mode"], "mode_label": mode_label(start), "session": session,
            "role": next(role for d, role, _ in body["sessions"] if d == session),
            "session_meta": {k: v for k, v in next(m for d, _, m in body["sessions"] if d == session).items()
                             if k in ("contract", "recorded_at", "collection_lag_hours", "backfilled")},
            "cursor_ms": cursor, "cursor_wall": _wall(cursor), "open_ms": open_ms, "close_ms": close_ms,
            "progress": {"minute": len(bars), "total": len(minutes)}, "done": cursor >= close_ms + 120_000,
            "bars": [{k: b[k] for k in ("time", "open", "high", "low", "close", "volume", "session")} for b in bars],
            "arms": arms, "trades": trades,
            "events": [_owned(explain(r, v), r, [a["account"] for a in start["arms"]]) for v, r in today
                       if r["event"]["type"] != "ORDER_ACKED"],
            "provenance": {"journal": str((path / "journal.jsonl").relative_to(ROOT)), "journal_sha256": body["sha256"],
                           "feed": {k: v for k, v in start["feed"].items() if k in ("kind", "product", "snapshot", "sha256",
                                                                                  "spec_sha256", "admission_binding_sha256")},
                           "strategy": start["strategy"].get("config", {}), "strategy_source_sha256": start["strategy"]["source_sha256"],
                           "execution": start["execution"]}}


def _owned(view: dict, row: dict, arms: list[str]) -> dict:
    """Fills and cancellations name only their order; the order id starts with the account that owns it."""
    if view["account"] is None:
        oid = row["event"].get("order_id", "")
        view["account"] = next((a for a in arms if oid.startswith(a + ":")), None)
    return view


def _visible_trades(body: dict, session: str, cursor: int, seen: list[int]) -> list[dict]:
    report = body["report"]
    if not report:
        return []
    fill_seen = {r["event"]["fill_id"]: v for v, r in zip(seen, body["rows"]) if r["event"]["type"] == "FILL"}
    out = []
    for arm, a in report["arms"].items():
        for t in a["trades"]:
            if t["session"] != session:
                continue
            entry_seen = fill_seen.get(f"{t['client_id']}#fill")
            if entry_seen is None or entry_seen > cursor:
                continue
            closed = t["exit_kind"] != "OPEN" and fill_seen.get(f"{t['client_id']}:{t['exit_kind']}#fill", 1 << 62) <= cursor
            row = {"arm": arm, "client_id": t["client_id"], "side": t["side"], "quantity": t["quantity"],
                   "entry": t["entry_fill"] * TICK, "entry_wall": _wall(t["entry_at_ms"]), "stop": t["stop"] * TICK,
                   "target": None if t["target"] is None else t["target"] * TICK, "closed": closed}
            if closed:
                row.update(exit=t["exit_fill"] * TICK, exit_wall=_wall(t["exit_at_ms"]), exit_kind=t["exit_kind"],
                           exit_tag=t.get("exit_tag"), gross_cents=t["gross_cents"], fees_cents=t["fees_cents"],
                           net_cents=t["net_cents"], r_multiple=t.get("r_multiple_float"))
            out.append(row)
    return out


REFUSALS = {"POSITION_OPEN": "a position is already open (one at a time)",
            "DAILY_TRADE_CAP": "two trades already taken this session (frozen cap)",
            "DAILY_RISK_LOCK": "the session's realised loss reached the -$500 lock",
            "RISK_OR_LIQUIDITY_CAP": "size rounds below one contract (risk cap or 1% of 5-minute volume)",
            "ROLL_SESSION_EXCLUDED": "first session on a new contract (roll exclusion)",
            "ACCOUNT_CLOSED": "the account is closed (trailing loss limit)",
            "SAME_BAR_REENTRY_BLOCKED": "an exit happened on this 5-minute bar (resting-limit v2 rule)",
            "NONPOSITIVE_STOP_DISTANCE": "the stop is not beyond the limit"}
CANCELS = {"LIMIT_EXPIRED": "the limit was not filled within its 5-minute window and expired",
           "IOC_PRICE_LIMIT_NOT_FILLED": "the IOC price was beyond the limit, so nothing filled",
           "GAP_INVALIDATED_STOP": "the open was already through the stop, so the IOC was cancelled",
           "OCO": "the other side of the bracket was cancelled (one-cancels-other)",
           "FLATTEN": "cancelled to flatten the position", "CLIENT_CANCEL": "cancelled by the controller",
           "PARTIAL_REMAINDER_CANCELLED": "the unfilled remainder of a partial fill was cancelled"}
EXITS = {"stop": "the stop", "target": "the target", "flat": "the 15:55 session exit"}


def explain(row: dict, seen: int) -> dict[str, Any]:
    """One journal event in plain words, built only from that event's fields."""
    e, kind = row["event"], row["event"]["type"]
    text, tone = kind.replace("_", " ").title(), "neutral"
    if kind == "SESSION":
        lag = e.get("collection_lag_hours")
        text = (f"Session {e['session']} opened on {e['contract']}: {e['role'].lower()}"
                + (f"; bars collected {lag} h after the close" if lag is not None else "")
                + ("; backfilled" if e.get("backfilled") else ""))
    elif kind == "SIGNAL":
        p = e["payload"]
        result = p.get("result")
        if result == "FILTERED":
            text, tone = f"Candidate filtered: {', '.join(p.get('blockers') or [])}", "caution"
        elif result == "WARMUP_NOT_TRADED":
            text, tone = "Signal in a warm-up session: recorded, never traded", "caution"
        elif result == "DUPLICATE_IGNORED":
            text, tone = "Duplicate signal: recorded and ignored", "caution"
        else:
            side = "Long" if p.get("direction") == 1 else "Short"
            what = ("Random-control entry (seeded draw matched to the C1 signal at "
                    f"{str(p.get('matched_signal_time'))[11:16]})" if p.get("setup") == "random_control" else
                    f"C1 signal: {side.lower()} sweep and reclaim of the prior session's {'low' if p.get('direction') == 1 else 'high'}")
            text, tone = (f"{what} on the 5-minute bar ending {str(p.get('signal_time'))[11:16]}. Close {p.get('signal_close')}, "
                          f"ATR14 {round(float(p.get('atr', 0)), 2)}, stop {p.get('stop')}, entry limit {p.get('limit')}, "
                          f"5-minute volume {p.get('prior5_volume')}"), "accent"
    elif kind == "DECISION":
        arm = e["account"].rsplit(":", 1)[1]
        policy = e.get("policy") or {}
        if e["accepted"]:
            cap = policy.get("risk_cap")
            text, tone = (f"{arm}: risk approved, {e['quantity']} contracts"
                          + (f" (risk cap ${cap:.2f}, ${policy.get('per_contract_usd', 0):.2f} a contract with the 3-tick reserve)" if cap is not None else "")
                          + (f"; {e['reasons'][0]}" if e["reasons"] else "")), "positive"
        else:
            reason = e["reasons"][0] if e["reasons"] else "refused"
            text, tone = f"{arm}: no trade, {REFUSALS.get(reason, reason)}", "caution"
    elif kind == "ORDER_SUBMITTED":
        side = "Buy" if e["side"] == 1 else "Sell"
        if e["reduce_only"]:
            role = e["order_id"].rsplit(":", 1)[1]
            text = f"{role.title()} working: {side.lower()} {e['quantity']} @ {None if e['price_ticks'] is None else e['price_ticks'] * TICK}"
        else:
            text = (f"Simulated order: {side.lower()} {e['quantity']} MNQ, limit {e['price_ticks'] * TICK} "
                    f"({e.get('time_in_force', 'resting')})")
    elif kind == "FILL":
        role = e["order_id"].rsplit(":", 1)[1] if e["order_id"].rsplit(":", 1)[1] in ("stop", "target", "flat") else "entry"
        price = e["price_ticks"] * TICK
        if role == "entry":
            how = {"AT_OPEN": "at the open", "THROUGH": "as price traded through the limit"}.get(e.get("tag"), e.get("tag"))
            text, tone = f"Entry filled: {e['quantity']} @ {price} {how}, fees ${e['fee_cents'] / 100:.2f}", "accent"
        else:
            tag = e.get("tag")
            text = f"Position closed by {EXITS[role]}" + (" (gap through the stop)" if tag == "GAP_STOP" else "") + f" @ {price}"
            tone = "positive" if role == "target" else "negative" if role == "stop" else "neutral"
    elif kind == "ORDER_CANCELLED":
        text = f"Order cancelled: {CANCELS.get(e.get('reason'), e.get('reason'))}"
    elif kind == "RISK_EVENT":
        text, tone = {"DLL_BREACH": "Daily loss limit breached: flattened, no more entries today",
                      "SOFT_DAILY_STOP": "Soft daily stop: no new entries today"}.get(e["rule"], f"Risk event: {e['rule']}"), "negative"
    elif kind == "HALTED":
        text, tone = f"Account halted permanently: {e['reason']}", "negative"
    elif kind == "END_OF_DAY":
        text = f"End of day {e['trade_date']}: balance ${e['balance_cents'] / 100:,.2f}"
    return {"seq": row["seq"], "event_id": row["event_id"], "type": kind, "at_ms": row["at_ms"], "visible_ms": seen,
            "wall": _wall(seen), "text": text, "tone": tone, "account": e.get("account")}


# ---- forward state, performance, accounts --------------------------------------------------------------------------
def forward_state(now: datetime | None = None) -> dict[str, Any]:
    """The true state of the registered forward evaluation and its collector. Never animated, never invented."""
    now = now or datetime.now(timezone.utc)
    config_path = FORWARD / "FORWARD_CONFIG.json"
    if not config_path.exists():
        return {"status": "NOT_ACTIVATED", "message": "No forward protocol has been written."}
    config = json.loads(config_path.read_text())
    calendar = json.loads((FORWARD / "CALENDAR.json").read_text())
    if str(ROOT / "scripts" / "paper") not in sys.path:
        sys.path.insert(0, str(ROOT / "scripts" / "paper"))
    from forward_eod import forward_sessions
    rows = forward_sessions(config["product"])
    admitted = sorted(r["session"] for r in rows)
    boundary = datetime.fromisoformat(config["evaluation_boundary"])
    after = [r["session"] for r in rows if datetime.fromisoformat(r["recorded_at"]) > boundary
             and r["session"] > boundary.astimezone(ET).date().isoformat()]
    local = now.astimezone(ET)
    today = local.date().isoformat()
    scheduled = calendar["scheduled_sessions"]
    past = [d for d in scheduled if d < today]
    expected_latest = past[-1] if past else None
    is_session = today in scheduled
    market = ("OPEN" if is_session and (local.hour, local.minute) >= (9, 30) and local.hour < 16 else "CLOSED")
    state_file = ROOT / "data/futures/prospective/state.json"
    collector = {}
    if state_file.exists():                                     # named fields only: never the error text
        raw = json.loads(state_file.read_text())
        collector = {k: raw.get(k) for k in ("status", "target_session", "completed_at", "failed_at", "started_at")}
    remaining = [d for d in scheduled if d > (admitted[-1] if admitted else "")]
    need = max(0, WARMUP - len(admitted))
    first_eval = next((d for d in remaining[need:] if d > boundary.astimezone(ET).date().isoformat()), None)
    journals = {run: (FORWARD / run / "journal.jsonl").exists() for run in ("c1_s1", "c1_s3", "control_s1")}
    evaluation = json.loads((FORWARD / "evaluation.json").read_text()) if (FORWARD / "evaluation.json").exists() else None
    log = (FORWARD / "PROCESSING_LOG.jsonl").read_text().splitlines() if (FORWARD / "PROCESSING_LOG.jsonl").exists() else []
    status = ("EVALUATING" if evaluation else "WARM_UP" if len(admitted) < WARMUP or not after else "WAITING_FOR_FIRST_RUN")
    window = [d for d in scheduled if d >= (first_eval or "9999")]
    processed = evaluation["evaluation_sessions"] if evaluation else 0
    return {"status": status, "mode_label": MODE_LABEL[config.get("mode", "FORWARD_EOD")], "group": config["group"], "product": config["product"],
            "economics": config["symbol"], "execution": config["execution"], "boundary": config["evaluation_boundary"],
            "trials": sorted(config["trials"]), "control_seed": config["control_seed"],
            "warmup": {"admitted": len(admitted), "required": WARMUP}, "sessions_after_boundary": after,
            "latest_admitted_session": admitted[-1] if admitted else None, "expected_latest_session": expected_latest,
            "fresh": bool(admitted) and admitted[-1] == expected_latest, "first_evaluation_expected": first_eval,
            "market": {"now_et": local.isoformat(timespec="minutes"), "scheduled_today": is_session, "state": market,
                       "note": "End-of-day only: the provider completes each session's bars about one session late, "
                               "so nothing on this screen is live and no candle is animated."},
            "collector": collector, "kill_switch": (ROOT / "data/paper/KILL").exists(), "journals": journals,
            "evaluation": None if not evaluation else {k: evaluation[k] for k in ("verdict", "label", "primary_trades", "evaluation_sessions")},
            "last_processed": json.loads(log[-1])["processed_at"] if log else None,
            "progress": {"warmup_admitted": min(len(admitted), WARMUP), "warmup_required": WARMUP,
                         "evaluation_sessions_processed": processed,
                         "scheduled_sessions_left_in_calendar": max(0, len(window) - processed) if first_eval else None,
                         "primary_trades": evaluation["primary_trades"] if evaluation else 0,
                         "trades_for_a_verdict": SUPPORT_TRADES, "calendar_ends": scheduled[-1] if scheduled else None},
            "data": {"kind": "delayed", "provider_delay_hours": _provider_delay(),
                     "note": "Massive futures aggregates arrive about 8 h after each minute, so a session is complete "
                             "around midnight ET and is processed the next day. This is delayed-data forward "
                             "simulation, not real-time paper trading: no licensed real-time MNQ feed exists here."},
            "protocol": {"version": config.get("protocol", {}).get("version", 1),
                         "file": config.get("protocol", {}).get("file"),
                         "supersedes": config.get("supersedes", {}).get("group"),
                         "calendar_ends": scheduled[-1] if scheduled else None},
            "evidence_note": EVIDENCE_NOTE[MODE_LABEL[config.get("mode", "FORWARD_EOD")]]}


def _provider_delay() -> float | None:
    from src.paper_execution import health
    ledger = ROOT / "data/futures/prospective/evidence.jsonl"
    rows = [json.loads(line) for line in ledger.read_text().splitlines()] if ledger.exists() else []
    return health.latency(rows).get("hours")


def health_view() -> dict[str, Any]:
    """The health gate's checks, run now (read-only, without querying launchd), plus the gate's last written verdict."""
    from src.paper_execution import health
    live = health.check(include_agents=False)
    written = FORWARD.parent / "HEALTH.json"
    last = json.loads(written.read_text()) if written.exists() else None
    live["last_gate"] = None if not last else {k: last.get(k) for k in ("checked_at", "overall", "run_allowed", "blocked_by")}
    return live


def latest_forward_bars() -> dict[str, Any]:
    """The last admitted forward session's genuine bars (warm-up observations), through the receipted loader."""
    state = forward_state()
    session = state.get("latest_admitted_session")
    if not session:
        return {"session": None, "bars": []}
    body = {"start": {"feed": {"kind": "prospective_collector", "product": state["product"]}, "mode": "FORWARD_EOD"}}
    bars = _minutes(body, FORWARD, session)
    return {"session": session, "mode_label": state["mode_label"], "role": "WARMUP" if state["warmup"]["admitted"] <= WARMUP else "ADMITTED",
            "bars": [{k: b[k] for k in ("time", "open", "high", "low", "close", "volume", "session")} for b in bars]}


def performance(run_id: str) -> dict[str, Any]:
    path, body = _run(run_id)
    report = body["report"]
    if not report:
        raise PaperRefused("this run has no report yet")
    arms = {}
    for name, a in report["arms"].items():
        start = next(x for x in body["start"]["arms"] if x["account"] == name)
        eods = a["end_of_day"]
        curve, peak, dd = [], None, 0
        for day, balance in eods:
            peak = balance if peak is None else max(peak, balance)
            dd = max(dd, peak - balance)
            curve.append({"session": day, "balance_cents": balance, "drawdown_cents": peak - balance})
        opened = next(r["event"]["starting_balance_cents"] for r in body["rows"]
                      if r["event"]["type"] == "ACCOUNT_OPENED" and r["event"]["account"] == name)
        arms[name] = {"reward": start["reward"], "start_cents": opened, "stats": a["stats"], "curve": curve, "max_eod_drawdown_cents": dd,
                      "decisions": a["decisions"], "risk_events": a["risk_events"], "halted": a["halted"]}
    label = mode_label(body["start"])
    out = {"run": run_id, "mode": report["mode"], "mode_label": label, "label": report["label"],
           "category": report.get("category"), "arms": arms, "signals": report["signals"], "journal_sha256": body["sha256"],
           "evidence_note": EVIDENCE_NOTE[label]}
    group = path.parent
    pairs = {"c1_s1": "control_s1", "q_s1": "control_q_s1"}                # each primary run beside its own control
    if path.name in pairs and (group / pairs[path.name] / "report.json").exists():
        control = json.loads((group / pairs[path.name] / "report.json").read_text())
        out["control"] = {k: v["stats"] for k, v in control["arms"].items()}
    if (group / "evaluation.json").exists():
        ev = json.loads((group / "evaluation.json").read_text())
        out["evaluation"] = {k: ev.get(k) for k in ("verdict", "label", "primary_trades", "evaluation_sessions",
                                                     "H1_mean_net_r", "H2_vs_control", "H3_stress")}
        out["evaluation"]["trades_for_a_verdict"] = SUPPORT_TRADES
    if run_id.startswith("historical:") and (HISTORICAL / "RESULT.json").exists():
        res = json.loads((HISTORICAL / "RESULT.json").read_text())
        out["reproduction"] = {k: {x: v[x] for x in ("verdict", "trades_saved", "trades_paper", "net_saved_usd", "net_paper_usd")}
                               for k, v in res["reproduction"].items()}
    return out


def accounts() -> dict[str, Any]:
    """Tradeify Select simulations already computed by scripts/paper/compare_tradeify.py, plus per-session traces."""
    if not TRADEIFY.exists():
        return {"available": False, "message": "No account comparison has been run."}
    result = json.loads(TRADEIFY.read_text())
    return {"available": True, "label": result["label"], "trade_source": result["trade_source"], "rules": result["rules"],
            "settings": result["settings"], "observed_path": result["observed_path"], "resampled": result["resampled"],
            "traces": traces(result)}


_trace_cache: dict[str, dict] = {}


def traces(result: dict) -> dict[str, list[dict]]:
    """Session-by-session account balances for the observed path, from the same simulator objects the comparison
    used (account_sim.Account). The final costs and payouts must equal the saved lifecycle results (tested)."""
    key = result["trade_source"]["journal_sha256"] + result["rules"]["sha256"]
    if key in _trace_cache:
        return _trace_cache[key]
    from src.paper_execution import account_sim as sim
    journal = ROOT / result["trade_source"]["journal"]
    folder = journal.parent
    body = _read(folder)
    rules = sim.load_rules(ROOT / result["rules"]["file"])
    frame_, _ = data._frame("MNQ")
    utc = frame_.bar_start_et.dt.tz_convert("UTC")
    bars = {int(t.timestamp() * 1000): (round(h / TICK), round(lo / TICK)) for t, h, lo in zip(utc, frame_.high, frame_.low)}
    arm = result["trade_source"]["arm"]
    units = sim.units_from_journal(body["report"], [r["event"] for r in body["rows"]], arm, bars)
    sessions = [d for d, role, _ in body["sessions"] if role == "EVALUATION"]
    out = {}
    for key2 in result["observed_path"]:
        mode, size, policy = key2.split(":")
        out[key2] = trace(sessions, units, rules, size, policy, mode)
    _trace_cache[key] = out
    return out


def trace(sessions, units, rules, size, policy, mode) -> list[dict]:
    from src.paper_execution import account_sim as sim
    profiles = rules["profiles"]
    ev, fu = profiles[f"SELECT_{size}_EVAL"], profiles[f"SELECT_{size}_{policy}"]
    commission = rules["common"]["commission_cents_round_turn"]["MNQ"]
    by = {}
    for u in units:
        by.setdefault(u.session, []).append(u)
    account, phase, cost, paid, out = sim.Account(ev, commission_cents=commission), "EVAL", ev["price_cents"], 0, []
    for day in sessions:
        account.open_session(day)
        for u in by.get(day, []):
            account.trade(u, sim.size(u, account, mode))
        events = account.close_session()
        paid += sum(e["trader_cents"] for e in events if e["event"] == "PAYOUT")
        out.append({"session": day, "phase": phase, "balance_cents": account.balance - account.start,
                    "floor_cents": account.floor - account.start, "status": account.status, "cost_cents": cost,
                    "trader_received_cents": paid, "events": [e["event"] for e in events]})
        if account.status == "PASSED":
            account, phase = sim.Account(fu, commission_cents=commission), "FUNDED"
        elif account.status == "FAILED":
            cost += (ev["reset_cents"] if phase == "EVAL" and ev["reset_cents"] is not None else ev["price_cents"])
            account, phase = sim.Account(ev, commission_cents=commission), "EVAL"
    return out
