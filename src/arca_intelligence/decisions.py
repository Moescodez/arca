"""Decision Intelligence for the Trading Desk: read-only views of Arca's decision memory, research notes and daily
reports (written by scripts/paper/c1_intelligence.py). Observational only: nothing here can reach the engine, the
forward runner, a journal or an order path.

Every record served is re-checked: the memory store's hash chain, each record's hash and the pre-decision seal
(decision_memory.read_store), and, per record, every evidence reference against the live journal row it names.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.paper_execution import decision_memory as dm
from src.paper_execution.journal import Journal

ROOT = Path(__file__).resolve().parents[2]
INTEL = ROOT / "reports/paper/intelligence"
SOURCES = {"forward": {"group": "TF-PAPER-MNQ-C1-v2", "mode": "FORWARD PAPER · DELAYED DATA",
                       "label": "MNQ-C1 forward v2 (registered prospective paper evaluation)"},
           "synthetic": {"group": "REHEARSAL-SYNTHETIC-C1", "mode": "SYNTHETIC DEMONSTRATION",
                         "label": "Synthetic rehearsal (made-up prices through the real engine)"}}


class DecisionsRefused(ValueError):
    pass


def _dir(source: str) -> Path:
    if source not in SOURCES:
        raise DecisionsRefused(f"unknown source {source}")
    return INTEL / SOURCES[source]["group"]


def _latest(d: Path) -> dict | None:
    meta = d / "LATEST.json"
    if not meta.exists():
        return None
    m = json.loads(meta.read_text())
    return json.loads((d / m["daily"]).read_text())


def sources() -> dict[str, Any]:
    out = []
    for key, s in SOURCES.items():
        d = INTEL / s["group"]
        rep = _latest(d)
        out.append({"id": key, **s, "available": (d / dm.STORE_NAME).exists(),
                    "records": len(dm.read_store(d / dm.STORE_NAME)) if (d / dm.STORE_NAME).exists() else 0,
                    "latest_session": rep and rep.get("session"), "research_quality": rep and rep.get("research_quality")})
    return {"sources": out, "rule": "Observational. The intelligence lane reads journals; it cannot change a decision, rule or order."}


def _summary(r: dict) -> dict:
    k, a = r["knew_then"], r["learned_afterward"]
    return {"decision_id": r["decision_id"], "run": r.get("run"), "session": k["session"], "as_of_et": k["as_of_et"],
            "arm": k["risk"]["reward_multiple"], "direction": k["signal"]["direction"], "accepted": k["decision"]["accepted"],
            "classification": r["classification"], "exit_reason": a.get("exit_reason"), "net_usd": a.get("net_usd"),
            "r_multiple": a.get("r_multiple"), "session_role": k["session_role"]}


def decisions(source: str) -> dict[str, Any]:
    d = _dir(source)
    recs = dm.read_store(d / dm.STORE_NAME)
    return {"source": source, **SOURCES[source], "records": [_summary(r) for r in recs], "total": len(recs),
            "verified": "memory chain, record hashes and pre-decision seals checked on read"}


def record(source: str, decision_id: str) -> dict[str, Any]:
    d = _dir(source)
    recs = {r["decision_id"]: r for r in dm.read_store(d / dm.STORE_NAME)}
    if decision_id not in recs:
        raise DecisionsRefused("unknown decision")
    r = recs[decision_id]
    journal = ROOT / r["source"]["run_dir"] / "journal.jsonl"
    rows = {row["seq"]: row for row in Journal(journal).rows()} if journal.exists() else {}
    refs = r["knew_then"]["evidence"] + [{k: e[k] for k in ("seq", "event_id", "type", "checksum")} for e in r["observed"]["order_events"]]
    checked = [{**e, "matches_journal": e["seq"] in rows and rows[e["seq"]]["checksum"] == e["checksum"]} for e in refs]
    return {"source": source, **SOURCES[source], "record": r, "journal": str(journal.relative_to(ROOT)) if journal.is_relative_to(ROOT) else str(journal),
            "evidence_check": checked, "evidence_all_match": bool(checked) and all(e["matches_journal"] for e in checked),
            "knowledge_boundary": {"cutoff_seq": r["knew_then"]["knowledge_cutoff_seq"], "as_of_et": r["knew_then"]["as_of_et"],
                                   "rule": "KNEW THEN uses journal rows up to the cutoff only; OBSERVED and LEARNED AFTERWARD use later rows"}}


def notes(source: str) -> dict[str, Any]:
    p = _dir(source) / "RESEARCH_NOTES.json"
    if not p.exists():
        raise DecisionsRefused("no research notes yet")
    return json.loads(p.read_text())


def report(source: str) -> dict[str, Any]:
    rep = _latest(_dir(source))
    if rep is None:
        raise DecisionsRefused("no daily report yet")
    return rep
