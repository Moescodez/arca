"""Registry closure writer, convention registry_closure_v1 (owner approval 2026-11-20: "approve the R-1 closure writer and
recommendations 1-4").

The existing disposition writers need an outcome event to point to. Registrations that never ran, were superseded by a
later registration, or are pre-registry reconstructions have none, so they stayed open forever. This module appends, for
one open registration at a time:
- an experiment_outcome for a study that ran but whose result was never recorded (status quoted from its source unless
  marked status_is_quoted = false), or
- an experiment_disposition with outcome_event_id = null and a closure_basis: WITHDRAWN_UNRUN, SUPERSEDED or
  RECONSTRUCTED_LEGACY_NO_FURTHER_ACTION.
Append-only and idempotent (event ids are content hashes). It refuses a registration that is unknown, already closed, or
listed as a live commitment. Withdrawn and superseded registrations still count as registered trials.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

from src.research import experiment_registry as registry

CONVENTION = "registry_closure_v1"
CLOSURE_STATUSES = {"WITHDRAWN_UNRUN", "SUPERSEDED", "RECONSTRUCTED_LEGACY_NO_FURTHER_ACTION"}


def _h(x: Any) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()


def open_registrations(rows: list[dict]) -> dict[str, dict]:
    closed = {r.get("experiment_id") for r in rows
              if r.get("event_type") in ("experiment_outcome", "experiment_disposition", "experiment_outcome_correction")}
    return {r["experiment_id"]: r for r in rows if r.get("event_type") == "experiment_registration" and r["experiment_id"] not in closed}


def build_event(item: dict, *, approval: str, recorded_at: str, source: str) -> dict:
    p = dict(item["proposed_event"])
    kind = p.pop("event_type")
    status = p.pop("status")
    base = {"experiment_id": item["experiment_id"], "strategy_id": item["strategy_id"], "status": status, "recorded_at": recorded_at,
            "convention": CONVENTION, "owner_approval": approval, "source": source, "broker_execution_enabled": False}
    if kind == "experiment_outcome":
        outcome = {**p, "evidence": item.get("evidence", []), "note": item.get("note")}
        ev = {**base, "event_type": "experiment_outcome", "outcome": outcome, "result_sha256": _h(outcome)}
        ev["event_id"] = _h(["closure-outcome", item["experiment_id"], ev["result_sha256"]])
        return ev
    if kind != "experiment_disposition" or status not in CLOSURE_STATUSES:
        raise ValueError(f"{item['strategy_id']}: unsupported closure {kind}/{status}")
    ev = {**base, "event_type": "experiment_disposition", "outcome_event_id": None,
          "closure_basis": {**p, "evidence": item.get("evidence", []), "note": item.get("note")}}
    ev["event_id"] = _h(["closure-disposition", item["experiment_id"], status, ev["closure_basis"]])
    return ev


def plan(items: Iterable[dict], rows: list[dict], *, keep_open: set[str], approval: str, recorded_at: str, source: str) -> list[dict]:
    opened = open_registrations(rows)
    events, seen = [], set()
    for it in items:
        eid = it["experiment_id"]
        if eid in keep_open:
            continue
        if eid in seen:
            raise ValueError(f"{eid} listed twice")
        if eid not in opened:
            raise ValueError(f"{it.get('strategy_id')}: not an open registration ({eid[:12]})")
        if opened[eid].get("strategy_id") != it.get("strategy_id"):
            raise ValueError(f"{eid[:12]}: strategy id mismatch")
        seen.add(eid)
        events.append(build_event(it, approval=approval, recorded_at=recorded_at, source=source))
    return events


def write(events: list[dict]) -> dict:
    written = sum(1 for ev in events if registry.append_event(ev))
    return {"events": len(events), "written": written, "already_present": len(events) - written}
