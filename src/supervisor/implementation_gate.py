"""SUPERVISOR1 — safe implementation gate (no reckless auto-coding)."""

from __future__ import annotations

import re
from typing import Any, Dict, List

from src.supervisor.supervisor_state import get_git_info
from src.supervisor.test_contamination import excluded_proposal_ids
from src.supervisor.upgrade_proposals import get_proposal

BROKER_PATTERNS = re.compile(
    r"broker|place_order|execute_trade|live_trading|buy_now|sell_now|trade_now",
    re.I,
)


def run_implementation_gate(proposal_id: str) -> Dict[str, Any]:
    """Check whether a proposal is safe to build — never approves broker execution."""
    proposal = get_proposal(proposal_id)
    git = get_git_info()
    reasons: List[str] = []
    warnings: List[str] = []
    required_tests: List[str] = []
    approved = True

    if not proposal:
        return {
            "proposal_id": proposal_id,
            "approved_to_build": False,
            "reasons": ["Proposal not found"],
            "required_tests": [],
            "recommended_branch": None,
            "risk_warnings": [],
            "research_only": True,
        }

    blob = " ".join(
        str(proposal.get(k) or "")
        for k in ("title", "suggested_solution", "category", "problem_solved")
    )
    if BROKER_PATTERNS.search(blob):
        approved = False
        reasons.append("Broker/trade execution proposals are permanently blocked")

    excluded = excluded_proposal_ids()
    if excluded is None:
        approved = False
        reasons.append("Test-contamination exclusion list unreadable — gate blocked (fail closed)")
    elif str(proposal.get("proposal_id") or proposal_id).upper() in excluded:
        approved = False
        reasons.append("Test-written proposal — excluded from authorization and blocked "
                       "(configs/test_contamination_exclusions.json)")

    if proposal.get("status") != "approved":
        approved = False
        reasons.append(f"Proposal status is '{proposal.get('status')}' — requires approved status")

    if git.get("dirty"):
        approved = False
        reasons.append("Dirty git working tree — commit or stash unrelated changes first")

    if not git.get("branch"):
        warnings.append("Could not detect git branch")

    risk = str(proposal.get("risk_level") or "medium").lower()
    if risk == "high":
        warnings.append("High-risk change — manual owner review required even if approved")

    category = str(proposal.get("category") or "").lower()
    if "data" in category or "financial_data" in category:
        required_tests.append("python main.py source-health-check")
        required_tests.append("python main.py verify-data-edge")
        warnings.append("Data provider changes require source/security review")

    if "llm" in category:
        required_tests.append("python -m pytest tests/ -q -k ai_research or evaluator")
        warnings.append("LLM changes require prompt/guardrail tests")

    required_tests.extend(proposal.get("tests_needed") or ["python -m pytest tests/ -q"])
    required_tests = list(dict.fromkeys(required_tests))

    if "dashboard" in category:
        warnings.append("Dashboard-only changes — lower risk but still test routes")

    branch = f"cursor/supervisor-{proposal_id.lower().replace('prop-', '')}"

    if approved and not reasons:
        reasons.append("Gate checks passed — proceed only with explicit Cursor/owner prompt")

    return {
        "proposal_id": proposal_id,
        "proposal_title": proposal.get("title"),
        "approved_to_build": approved and not any("blocked" in r.lower() for r in reasons),
        "reasons": reasons or ["All gate checks passed"],
        "required_tests": required_tests,
        "recommended_branch": branch,
        "risk_warnings": warnings,
        "acceptance_criteria": [
            "Tests pass",
            "No evidence gates weakened",
            "No buy/sell/trade-now language added",
            proposal.get("rollback_plan") or "Document rollback steps",
        ],
        "research_only": True,
    }


def format_implementation_gate_console(result: Dict[str, Any]) -> str:
    flag = "✅ APPROVED" if result.get("approved_to_build") else "❌ BLOCKED"
    lines = [
        "",
        f"🚧 Implementation Gate — {result.get('proposal_id')} {flag}",
        f"   Proposal: {result.get('proposal_title') or '—'}",
    ]
    for r in result.get("reasons") or []:
        lines.append(f"   · {r}")
    for w in result.get("risk_warnings") or []:
        lines.append(f"   ⚠️  {w}")
    if result.get("required_tests"):
        lines.append("   Tests:")
        for t in result["required_tests"][:6]:
            lines.append(f"     $ {t}")
    if result.get("recommended_branch"):
        lines.append(f"   Branch: {result['recommended_branch']}")
    return "\n".join(lines)
