"""SUPERVISOR1 — upgrade proposal registry (no auto-implement)."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from configs.supervisor import PROPOSAL_STATUSES, UPGRADE_PROPOSALS_PATH, UPGRADE_LABELS
from src.supervisor.project_memory import append_decision_log


def _load_all() -> Dict[str, Any]:
    if not UPGRADE_PROPOSALS_PATH.exists():
        return {"proposals": []}
    try:
        return json.loads(UPGRADE_PROPOSALS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"proposals": []}


def _save(data: Dict[str, Any]) -> None:
    UPGRADE_PROPOSALS_PATH.parent.mkdir(parents=True, exist_ok=True)
    UPGRADE_PROPOSALS_PATH.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")


def _new_id(title: str) -> str:
    raw = f"{title}|{datetime.now(timezone.utc).isoformat()}"
    return "PROP-" + hashlib.sha256(raw.encode()).hexdigest()[:8].upper()


def list_upgrade_proposals(*, status: Optional[str] = None) -> List[Dict[str, Any]]:
    data = _load_all()
    items = data.get("proposals") or []
    if status:
        items = [p for p in items if p.get("status") == status]
    return sorted(items, key=lambda p: p.get("created_at") or "", reverse=True)


def get_proposal(proposal_id: str) -> Optional[Dict[str, Any]]:
    pid = proposal_id.upper().strip()
    for p in list_upgrade_proposals():
        if str(p.get("proposal_id", "")).upper() == pid:
            return p
    return None


def create_upgrade_proposal(
    *,
    title: str,
    category: str,
    problem_solved: str,
    current_system_pain: str,
    suggested_solution: str,
    expected_benefit: str,
    risk_level: str = "medium",
    cost: str = "unknown",
    complexity: str = "medium",
    files_likely_affected: Optional[List[str]] = None,
    tests_needed: Optional[List[str]] = None,
    rollback_plan: str = "Revert commit; restore prior JSON caches",
    recommendation: str = "Research",
    status: str = "proposed",
) -> Dict[str, Any]:
    if recommendation not in UPGRADE_LABELS:
        recommendation = "Research"
    if status not in PROPOSAL_STATUSES:
        status = "proposed"

    proposal = {
        "proposal_id": _new_id(title),
        "title": title.strip(),
        "category": category,
        "problem_solved": problem_solved,
        "current_system_pain": current_system_pain,
        "suggested_solution": suggested_solution,
        "expected_benefit": expected_benefit,
        "risk_level": risk_level,
        "cost": cost,
        "complexity": complexity,
        "files_likely_affected": files_likely_affected or [],
        "tests_needed": tests_needed or ["python -m pytest tests/ -q"],
        "rollback_plan": rollback_plan,
        "recommendation": recommendation,
        "status": status,
        "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "auto_implement": False,
        "research_only": True,
    }
    data = _load_all()
    data.setdefault("proposals", []).insert(0, proposal)
    _save(data)
    append_decision_log({"type": "proposal_created", "proposal_id": proposal["proposal_id"], "title": title})
    return proposal


def approve_proposal(proposal_id: str) -> Optional[Dict[str, Any]]:
    data = _load_all()
    for p in data.get("proposals") or []:
        if str(p.get("proposal_id", "")).upper() == proposal_id.upper().strip():
            p["status"] = "approved"
            p["approved_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
            _save(data)
            append_decision_log({"type": "proposal_approved", "proposal_id": proposal_id})
            return p
    return None


def reject_proposal(proposal_id: str, *, reason: str = "") -> Optional[Dict[str, Any]]:
    data = _load_all()
    for p in data.get("proposals") or []:
        if str(p.get("proposal_id", "")).upper() == proposal_id.upper().strip():
            p["status"] = "rejected"
            p["rejected_reason"] = reason
            _save(data)
            append_decision_log({"type": "proposal_rejected", "proposal_id": proposal_id, "reason": reason})
            return p
    return None


def format_proposals_console(proposals: List[Dict[str, Any]]) -> str:
    lines = ["", f"📑 Upgrade Proposals ({len(proposals)})"]
    if not proposals:
        lines.append("   (none — run ai-upgrade-scout or supervisor-proposal-create)")
        return "\n".join(lines)
    for p in proposals[:15]:
        lines.append(
            f"   · {p.get('proposal_id')} [{p.get('status')}] {p.get('title')} "
            f"— {p.get('recommendation')} risk={p.get('risk_level')}"
        )
    return "\n".join(lines)
