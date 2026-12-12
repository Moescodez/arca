"""Arca Decision Memory: what the paper engine knew before each decision, what it observed during the trade, and
what was learned afterwards, derived only from the engine's own hash-chained journal and run report.

Research-intelligence lane. Read-only towards the production lane: it never writes a journal, report or config, never
imports a strategy to re-decide anything, and lives outside the folders `forward.verify` checks byte for byte.

- KNEW THEN: built from the SIGNAL, the arm's DECISION and its ORDER_SUBMITTED, plus the session and run headers that
  precede them. The record names its `knowledge_cutoff_seq`; rebuilding it from the journal truncated at that row must
  give the same record (tests/test_c1_decision_memory.py), so nothing later can leak in. It is sealed with a SHA-256.
- OBSERVED: order acknowledgements, rejections, fills (partial or not), cancellations and risk events after the cutoff,
  plus excursions computed from the same admitted bars the engine read.
- LEARNED AFTERWARD: the report's trade, reconciled against the journal's fills, and a classification.
- Memory files are append-only and hash-chained. A record already stored is never rewritten: an identical rebuild is a
  no-op, a different one is refused (MemoryConflict) and left for review.

Timing honesty: forward runs process each session after the close on delayed data. Decisions are causal at their
event time, but they were computed after the session. Every record says so; none is labelled real-time.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from src.paper_execution.journal import Journal

ET = ZoneInfo("America/New_York")
TICK_POINTS = 0.25          # MNQ price ticks in the journal are quarter points (20000.25 <-> 80001)
SCHEMA = "arca_decision_memory_v2"
STORE_NAME = f"DECISION_MEMORY_{SCHEMA}.jsonl"   # a schema change starts a new store; older stores stay untouched
TIMING = {"FORWARD": "End-of-day delayed-data paper simulation: decided causally at the event time, computed after the session closed",
          "SYNTHETIC": "Synthetic engineering data: made-up prices, not evidence of anything",
          "REPLAY": "Historical replay: decided causally at the event time from recorded bars"}


class MemoryConflict(RuntimeError):
    """A stored record differs from a fresh derivation. Stored memory is never overwritten."""


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def sha(obj) -> str:
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def _et(ms: int | None) -> str | None:
    return None if ms is None else datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone(ET).isoformat()


def _ev(row: dict) -> dict:
    return row["event"]


def _ref(row: dict) -> dict:
    return {"seq": row["seq"], "event_id": row["event_id"], "type": _ev(row)["type"], "checksum": row["checksum"]}


def _price(ticks) -> float | None:
    return None if ticks is None else round(ticks * TICK_POINTS, 2)


# ---- KNEW THEN ----------------------------------------------------------------------------------------------------
def knew_then(rows: list[dict], signal_id: str, account: str) -> dict | None:
    """Pre-decision record for one arm of one signal, from rows up to the arm's last pre-fill decision event."""
    sig_row = next((r for r in rows if _ev(r)["type"] == "SIGNAL" and _ev(r).get("signal_id") == signal_id), None)
    if sig_row is None:
        return None
    dec_row = next((r for r in rows if r["seq"] > sig_row["seq"] and _ev(r)["type"] == "DECISION"
                    and _ev(r).get("signal_id") == signal_id and _ev(r).get("account") == account), None)
    if dec_row is None:
        return None
    client_id = _ev(dec_row).get("client_id")
    order_row = next((r for r in rows if r["seq"] > sig_row["seq"] and _ev(r)["type"] == "ORDER_SUBMITTED"
                      and _ev(r).get("order_id") == client_id), None)
    used = [sig_row, dec_row] + ([order_row] if order_row else [])
    cutoff = max(r["seq"] for r in used)
    p = _ev(sig_row)["payload"]
    session = p.get("session")
    sess_row = next((r for r in rows if r["seq"] < sig_row["seq"] and _ev(r)["type"] == "SESSION" and _ev(r).get("session") == session), None)
    run_row = next((r for r in rows if _ev(r)["type"] == "RUN_STARTED" and r["seq"] < sig_row["seq"]), None)
    d = _ev(dec_row)
    pol = d.get("policy") or {}
    o = _ev(order_row) if order_row else None
    execution = (_ev(run_row).get("execution") or {}) if run_row else {}
    record = {
        "as_of_ms": max(r["at_ms"] for r in used), "as_of_et": _et(max(r["at_ms"] for r in used)), "knowledge_cutoff_seq": cutoff,
        "instrument": (o or {}).get("symbol", "MNQ"), "contract": p.get("contract"), "session": session,
        "session_role": _ev(sess_row).get("role") if sess_row else None,
        "session_backfilled": _ev(sess_row).get("backfilled") if sess_row else None,
        "strategy": {"run_id": _ev(sig_row).get("run_id"), "config": p.get("config"), "setup": p.get("setup"),
                     "execution_model": execution.get("model"), "entry_kind": execution.get("entry_kind"),
                     "entry_eligible_bars": execution.get("entry_eligible_bars"), "flat_et_minute": execution.get("flat_et_minute")},
        "signal": {"signal_id": signal_id, "signal_time": p.get("signal_time"), "direction": p.get("direction"),
                   "signal_close": p.get("signal_close"), "planned_entry_limit": p.get("limit"), "stop": p.get("stop"),
                   "stop_distance_points": None if p.get("limit") is None or p.get("stop") is None else round(abs(p["limit"] - p["stop"]), 2),
                   "atr": p.get("atr"), "volatility_regime": p.get("volatility_regime"), "prior5_volume": p.get("prior5_volume"),
                   "eligible": p.get("signal_eligible"), "eligibility_reason": p.get("reason")},
        "risk": {"account": account, "reward_multiple": d.get("reward"), "planned_quantity": pol.get("planned_quantity"),
                 "risk_cap_usd": pol.get("risk_cap"), "per_contract_usd": pol.get("per_contract_usd"),
                 "worst_planned_risk_usd": pol.get("worst_planned_risk"), "worst_points": pol.get("worst_points"),
                 "account_pnl_usd": pol.get("pnl"), "session_start_pnl_usd": pol.get("session_start_pnl"),
                 "trades_today": pol.get("trades_today"), "end_of_day_floor_usd": pol.get("eod_floor")},
        "decision": {"accepted": bool(d.get("accepted")), "quantity": d.get("quantity"), "reasons": d.get("reasons") or [],
                     "policy_reason": pol.get("reason"), "client_id": client_id},
        "order": None if o is None else {"kind": o.get("kind"), "price": _price(o.get("price_ticks")), "quantity": o.get("quantity"),
                                         "time_in_force": o.get("time_in_force"), "side": o.get("side")},
        "target_note": "The target is set from the frozen reward multiple at the actual fill; it is recorded under OBSERVED",
        "rule_basis": "Frozen C1 rule outputs and the frozen risk policy only. No discretionary input, filter or confidence score",
        "evidence": [_ref(r) for r in sorted(used + [x for x in (sess_row, run_row) if x], key=lambda r: r["seq"])],
    }
    record["seal_sha256"] = sha(record)
    return record


# ---- OBSERVED and LEARNED AFTERWARD -----------------------------------------------------------------------------------
def observed(rows: list[dict], kt: dict, trade: dict | None, bars=None) -> dict:
    cid, cutoff, account = kt["decision"]["client_id"], kt["knowledge_cutoff_seq"], kt["risk"]["account"]
    later = [r for r in rows if r["seq"] > cutoff]
    mine = [r for r in later if str(_ev(r).get("order_id", "")).startswith(cid or "\0")
            or str(_ev(r).get("fill_id", "")).startswith(cid or "\0")]
    fills = [r for r in mine if _ev(r)["type"] == "FILL"]
    entry_fills = [r for r in fills if _ev(r).get("order_id") == cid]
    end_ms = trade["exit_at_ms"] if trade else (max((r["at_ms"] for r in mine), default=kt["as_of_ms"]))
    risk_rows = [r for r in later if _ev(r)["type"] == "RISK_EVENT" and _ev(r).get("account") == account
                 and _ev(r).get("trade_date") == kt["session"] and r["at_ms"] <= max(end_ms, kt["as_of_ms"])]
    out = {"order_events": [{**_ref(r), "at_et": _et(r["at_ms"]), "detail": {k: v for k, v in _ev(r).items() if k not in ("type",)}}
                            for r in mine],
           "entry_filled_quantity": sum(_ev(r).get("quantity", 0) for r in entry_fills),
           "partial_fill": bool(trade and trade.get("partial")),
           "fees_usd": round(sum(_ev(r).get("fee_cents", 0) for r in fills) / 100, 2),
           "risk_events": [{**_ref(r), "rule": _ev(r).get("rule"), "detail": _ev(r).get("detail")} for r in risk_rows],
           "data": {"backfilled_session": kt.get("session_backfilled")},
           "excursions": None}
    if trade and bars is not None:
        out["excursions"] = excursions(trade, kt, bars)
    if trade:
        out["stop"] = _price(trade.get("stop"))
        out["target"] = _price(trade.get("target"))
    return out


def excursions(trade: dict, kt: dict, bars) -> dict | None:
    """MFE/MAE in points and R between the entry and exit minutes, from the admitted bars (computed after the fact)."""
    if bars is None or len(bars) == 0:
        return None
    t0, t1 = trade["entry_at_ms"], trade["exit_at_ms"]
    ws = (bars["window_start"] // 1_000_000)
    win = bars[(ws >= t0 - (t0 % 60_000)) & (ws <= t1)]
    if win.empty:
        return None
    entry, stop, side = trade["entry_fill"] * TICK_POINTS, trade["stop"] * TICK_POINTS, trade["side"]
    risk = abs(entry - stop)
    fav = (win["high"].max() - entry) if side == 1 else (entry - win["low"].min())
    adv = (entry - win["low"].min()) if side == 1 else (win["high"].max() - entry)
    return {"minutes": int(len(win)), "mfe_points": round(float(max(fav, 0.0)), 2), "mae_points": round(float(max(adv, 0.0)), 2),
            "mfe_r": round(float(max(fav, 0.0)) / risk, 3) if risk else None, "mae_r": round(float(max(adv, 0.0)) / risk, 3) if risk else None,
            "note": "From the admitted 1-minute bars between the entry and exit minutes; the order of prices inside a minute is unknown"}


def learned(rows: list[dict], kt: dict, obs: dict, trade: dict | None) -> tuple[dict, str, dict]:
    cid = kt["decision"]["client_id"]
    accepted, cap, planned = kt["decision"]["accepted"], kt["risk"]["risk_cap_usd"], kt["risk"]["worst_planned_risk_usd"]
    compliance = {"warmup_not_traded": not (kt["session_role"] == "WARMUP" and trade is not None),
                  "entered_only_if_accepted": trade is None or accepted,
                  "quantity_within_plan": trade is None or trade["quantity"] <= (kt["risk"]["planned_quantity"] or 0),
                  "accepted_risk_within_cap": not accepted or planned is None or cap is None or planned <= cap + 1e-9,
                  "rejected_when_no_risk_budget": cap is None or cap > 0 or not accepted}
    if trade is None:
        fills = [e for e in obs["order_events"] if e["type"] == "FILL"]
        cancelled = [e for e in obs["order_events"] if e["type"] == "ORDER_CANCELLED"]
        if not kt["decision"]["accepted"]:
            cls = "REJECTED"
        elif not fills:
            cls = "NOT_FILLED"
        else:
            cls = "EXECUTION_PROBLEM"     # a fill with no reported trade
        return ({"trade": None, "cancellations": [e["detail"].get("reason") for e in cancelled]}, cls, compliance)
    entry_fill = next((e for e in obs["order_events"] if e["type"] == "FILL" and e["detail"].get("order_id") == cid), None)
    exit_fill = next((e for e in reversed(obs["order_events"]) if e["type"] == "FILL" and e["detail"].get("order_id") != cid), None)
    reconciled = {"entry_price": entry_fill is not None and entry_fill["detail"].get("price_ticks") == trade["entry_fill"],
                  "exit_price": exit_fill is not None and exit_fill["detail"].get("price_ticks") == trade["exit_fill"],
                  "fees": abs(obs["fees_usd"] * 100 - trade["fees_cents"]) < 1}
    result = {"entry_et": _et(trade["entry_at_ms"]), "exit_et": _et(trade["exit_at_ms"]), "side": trade["side"], "quantity": trade["quantity"],
              "entry": _price(trade["entry_fill"]), "exit": _price(trade["exit_fill"]), "stop": _price(trade["stop"]), "target": _price(trade["target"]),
              "exit_reason": trade.get("exit_tag") or trade.get("exit_kind"), "gross_usd": trade["gross_cents"] / 100,
              "fees_usd": trade["fees_cents"] / 100, "net_usd": trade["net_cents"] / 100, "r_multiple": trade.get("r_multiple_float"),
              "entry_slippage_ticks": trade.get("entry_slippage_ticks"), "exit_slippage_ticks": trade.get("exit_slippage_ticks"),
              "journal_reconciled": reconciled}
    if not all(compliance.values()):
        cls = "RISK_CONTROL_FAILURE"
    elif not all(reconciled.values()):
        cls = "EXECUTION_PROBLEM"
    elif kt.get("session_backfilled"):
        cls = "DATA_INTEGRITY_ISSUE"
    elif trade["net_cents"] < 0:
        cls = "STRATEGY_LOSS"          # a valid trade that lost; not a mistake by itself
    else:
        cls = "STRATEGY_WIN"           # a valid trade that made money; not proof of a good decision
    return result, cls, compliance


# ---- run level ----------------------------------------------------------------------------------------------------
def build_run(run_dir: Path, *, category: str, bars_for=None) -> list[dict]:
    """Every decision of one run folder (journal.jsonl + report.json). bars_for(contract, session) -> DataFrame or None."""
    rows = Journal(Path(run_dir) / "journal.jsonl").rows()           # verifies the hash chain
    report = json.loads((Path(run_dir) / "report.json").read_text())
    trades = {t["client_id"]: t for arm in report["arms"].values() for t in arm.get("trades", [])}
    out = []
    for r in rows:
        if _ev(r)["type"] != "DECISION":
            continue
        kt = knew_then(rows, _ev(r)["signal_id"], _ev(r)["account"])
        if kt is None:
            continue
        trade = trades.get(kt["decision"]["client_id"])
        bars = bars_for(kt["contract"], kt["session"]) if (bars_for and trade) else None
        obs = observed(rows, kt, trade, bars)
        after, cls, compliance = learned(rows, kt, obs, trade)
        out.append({"schema": SCHEMA, "decision_id": f"{kt['risk']['account']}|{kt['signal']['signal_id']}",
                    "category": category, "timing": TIMING.get(category, category),
                    "source": {"run_dir": str(run_dir), "journal_rows": len(rows), "journal_tip": rows[-1]["checksum"] if rows else None,
                               "report_sha256": report.get("report_sha256")},
                    "knew_then": kt, "observed": obs, "learned_afterward": after, "classification": cls, "compliance": compliance})
    return out


# ---- append-only store ----------------------------------------------------------------------------------------------
def store(path: Path, records: list[dict]) -> dict:
    """Append new records to a hash-chained JSONL store. Existing ids must match exactly (MemoryConflict otherwise)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing, previous = {}, "0" * 64
    if path.exists():
        for n, line in enumerate(path.read_text().splitlines(), start=1):
            row = json.loads(line)
            body = {k: v for k, v in row.items() if k != "checksum"}
            if row.get("seq") != n or row.get("previous") != previous or sha(body) != row.get("checksum"):
                raise MemoryConflict(f"{path} line {n} breaks the memory chain")
            existing[row["record"]["decision_id"]] = row["record_sha256"]
            previous = row["checksum"]
    added, unchanged = 0, 0
    with path.open("a") as f:
        for rec in records:
            digest = sha({k: v for k, v in rec.items() if k != "source"})
            if rec["decision_id"] in existing:
                if existing[rec["decision_id"]] != digest:
                    raise MemoryConflict(f"{rec['decision_id']} differs from the stored record; stored memory is never rewritten")
                unchanged += 1
                continue
            seq = len(existing) + added + 1
            row = {"seq": seq, "previous": previous, "stored_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "record_sha256": digest, "record": rec}
            row["checksum"] = sha(row)
            f.write(canonical(row) + "\n")
            previous, added = row["checksum"], added + 1
    return {"path": str(path), "added": added, "unchanged": unchanged, "total": len(existing) + added}


def read_store(path: Path) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    previous, out = "0" * 64, []
    for n, line in enumerate(path.read_text().splitlines(), start=1):
        row = json.loads(line)
        body = {k: v for k, v in row.items() if k != "checksum"}
        if row.get("seq") != n or row.get("previous") != previous or sha(body) != row.get("checksum"):
            raise MemoryConflict(f"{path} line {n} breaks the memory chain")
        if sha({k: v for k, v in row["record"].items() if k != "source"}) != row["record_sha256"]:
            raise MemoryConflict(f"{path} line {n}: record does not match its hash")
        if sha({k: v for k, v in row["record"]["knew_then"].items() if k != "seal_sha256"}) != row["record"]["knew_then"]["seal_sha256"]:
            raise MemoryConflict(f"{path} line {n}: the pre-decision record does not match its seal")
        out.append(row["record"])
        previous = row["checksum"]
    return out
