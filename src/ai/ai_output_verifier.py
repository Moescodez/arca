"""TERMINAL-8 — Verify AI output against evidence packet."""

from __future__ import annotations

import re
from typing import Any, Dict, List

from src.ai.llm_guardrails import apply_llm_guardrails, scan_forbidden_language


def verify_ai_output(
    output: Dict[str, Any],
    packet: Dict[str, Any],
    *,
    evidence_prices: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Full verification report."""
    corrected, warnings, status = apply_llm_guardrails(output, packet)
    checks: List[Dict[str, str]] = []

    checks.append({"check": "forbidden_language", "status": "FAIL" if scan_forbidden_language(str(output)) else "OK"})
    checks.append({"check": "guardrail_status", "status": status})
    checks.append({"check": "missing_evidence_listed", "status": "OK" if corrected.get("missing_evidence") or packet.get("missing_data") else "WARN"})

    if evidence_prices:
        blob = str(output)
        for key, val in evidence_prices.items():
            if val and str(val) in blob:
                checks.append({"check": f"price_ref_{key}", "status": "OK"})
            elif val and re.search(rf"\b{val}\b", blob):
                checks.append({"check": f"price_ref_{key}", "status": "OK"})

    unsupported_targets = []
    rp = ((packet.get("sections") or {}).get("risk_plan") or {}).get("value") or {}
    if isinstance(rp, dict):
        sys_tgt = rp.get("target") or rp.get("target_price")
        summary = str(output.get("summary") or "")
        if sys_tgt and str(sys_tgt) not in summary and "target" in summary.lower():
            unsupported_targets.append("target_not_in_evidence")

    return {
        "ticker": packet.get("ticker"),
        "verification_status": status,
        "checks": checks,
        "warnings": warnings,
        "unsupported_targets": unsupported_targets,
        "output": corrected,
        "research_only": True,
    }
