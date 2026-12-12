"""
AI-RESEARCH1 — Guardrails for AI research evaluator output.
"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from typing import Any, Dict, List, Optional, Tuple

FORBIDDEN_PATTERNS = [
    re.compile(r"\bbuy\b", re.I),
    re.compile(r"\bsell\b", re.I),
    re.compile(r"\btrade now\b", re.I),
    re.compile(r"\bguaranteed\b", re.I),
    re.compile(r"\brisk-free\b", re.I),
    re.compile(r"\bsure profit\b", re.I),
    re.compile(r"\bmust enter\b", re.I),
    re.compile(r"\bexact contract recommendation\b", re.I),
    re.compile(r"\btake this contract\b", re.I),
]

ALLOWED_RESEARCH_LABELS = frozenset(
    {
        "Strong Research Candidate",
        "Usable With Manual Review",
        "Watchlist Only",
        "Weak / Incomplete",
        "Blocked",
    }
)

ALLOWED_STRATEGY_FIT = frozenset({"Strong Fit", "Partial Fit", "Weak Fit", "No Fit"})


def _scan_forbidden(text: str) -> List[str]:
    hits = []
    for pat in FORBIDDEN_PATTERNS:
        if pat.search(text or ""):
            hits.append(pat.pattern)
    return hits


def _downgrade_label(label: str) -> str:
    order = [
        "Strong Research Candidate",
        "Usable With Manual Review",
        "Watchlist Only",
        "Weak / Incomplete",
        "Blocked",
    ]
    try:
        idx = order.index(label)
    except ValueError:
        return "Weak / Incomplete"
    return order[min(idx + 1, len(order) - 1)]


def apply_guardrails(
    output: Dict[str, Any],
    packet: Dict[str, Any],
    *,
    raw_llm: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """
    Enforce guardrails on evaluator output.
    Returns (corrected_output, guardrail_warnings).
    """
    result = deepcopy(output)
    warnings: List[str] = []
    hard = packet.get("hard_gate_status") or {}
    blocked = bool(hard.get("blocked"))
    rp = (packet.get("automatic_evidence") or {}).get("risk_plan") or {}
    missing_target = not rp.get("target_price")
    missing_inv = not (rp.get("invalidation_level") or rp.get("invalidation_price"))
    missing_rr = (
        rp.get("rr_ratio") is None
        and rp.get("estimated_rr") is None
        and rp.get("risk_reward_ratio") is None
    )
    source_conflict = str((packet.get("source_agreement") or {}).get("status") or "") == "Conflict"
    opts = packet.get("options_realism") or {}
    manual_options = opts.get("manual_contract_review_required", True) or not opts.get("chain_available")

    blob = json.dumps(result, default=str)
    forbidden = _scan_forbidden(blob)
    if forbidden:
        warnings.append(f"forbidden_language_detected:{len(forbidden)}")
        result["final_research_label"] = _downgrade_label(str(result.get("final_research_label") or "Blocked"))
        result["research_quality_label"] = _downgrade_label(str(result.get("research_quality_label") or "Blocked"))

    label = str(result.get("final_research_label") or result.get("research_quality_label") or "")
    if label not in ALLOWED_RESEARCH_LABELS:
        result["final_research_label"] = "Weak / Incomplete"
        result["research_quality_label"] = "Weak / Incomplete"
        warnings.append("invalid_label_corrected")

    if blocked and label == "Strong Research Candidate":
        result["final_research_label"] = "Blocked"
        result["research_quality_label"] = "Blocked"
        result["can_be_promoted"] = False
        warnings.append("hard_gate_override: blocked packet cannot be Strong Research Candidate")

    if blocked:
        result["can_be_promoted"] = False
        result["hard_gate_respected"] = True

    if missing_target or missing_inv or missing_rr:
        if result.get("final_research_label") == "Strong Research Candidate":
            result["final_research_label"] = "Usable With Manual Review"
            result["research_quality_label"] = "Usable With Manual Review"
        missing_bits = []
        if missing_target:
            missing_bits.append("target")
        if missing_inv:
            missing_bits.append("invalidation")
        if missing_rr:
            missing_bits.append("R/R")
        warnings.append(f"missing_risk_plan:{','.join(missing_bits)}")
        md = list(result.get("missing_data") or [])
        for bit in missing_bits:
            token = f"risk_plan.{bit}"
            if token not in md:
                md.append(token)
        result["missing_data"] = md

    if source_conflict:
        warnings.append("source_conflict_manual_review_required")
        mrq = list(result.get("manual_review_questions") or [])
        q = "Resolve source agreement conflict before relying on price or fundamentals."
        if q not in mrq:
            mrq.append(q)
        result["manual_review_questions"] = mrq
        if result.get("final_research_label") == "Strong Research Candidate":
            result["final_research_label"] = "Usable With Manual Review"

    if manual_options:
        conf = str(result.get("confidence") or "")
        summary = str(result.get("summary") or "")
        if re.search(r"contract|strike|expiration|0dte|1dte", summary, re.I):
            warnings.append("options_manual_only_no_contract_confidence")
            result["summary"] = summary + " Options chain requires manual contract review — no contract-level confidence."

    strengths = result.get("evidence_strengths") or []
    if not strengths and label in ("Strong Research Candidate", "Usable With Manual Review"):
        warnings.append("evidence_citation_weak:no_strengths_listed")

    if warnings:
        result["ai_output_status"] = "corrected_by_guardrail"
    else:
        result["ai_output_status"] = "ok"

    result["guardrail_warnings"] = warnings
    if raw_llm is not None:
        result["_raw_llm_stored"] = False  # never persist raw LLM in main artifact
    return result, warnings
