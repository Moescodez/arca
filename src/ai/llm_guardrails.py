"""TERMINAL-8 — LLM output guardrails (extends research guardrails)."""

from __future__ import annotations

import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Tuple

import yaml

ROOT = Path(__file__).resolve().parents[2]
GUARDRAILS_CONFIG = ROOT / "configs" / "ai_guardrails.yaml"


def _load_guardrails() -> Dict[str, Any]:
    if GUARDRAILS_CONFIG.exists():
        return yaml.safe_load(GUARDRAILS_CONFIG.read_text(encoding="utf-8")) or {}
    return {}


def _compile_patterns() -> List[re.Pattern]:
    cfg = _load_guardrails()
    pats = []
    for p in cfg.get("forbidden_patterns") or []:
        try:
            pats.append(re.compile(p, re.I))
        except re.error:
            continue
    if not pats:
        pats = [
            re.compile(r"\bbuy\s+now\b", re.I),
            re.compile(r"\bsell\s+now\b", re.I),
            re.compile(r"\btrade\s+now\b", re.I),
            re.compile(r"\bmust\s+enter\b", re.I),
            re.compile(r"\bguaranteed\b", re.I),
        ]
    return pats


FORBIDDEN_PATTERNS = _compile_patterns()


def scan_forbidden_language(text: str) -> List[str]:
    hits = []
    for pat in FORBIDDEN_PATTERNS:
        if pat.search(text or ""):
            hits.append(pat.pattern)
    return hits


def detect_fake_citations(output: Dict[str, Any], packet: Dict[str, Any]) -> List[str]:
    """Flag citations not matching known evidence sections."""
    warnings = []
    refs = output.get("source_references") or []
    sections = packet.get("sections") or {}
    for ref in refs:
        sec = ref.get("section", "") if isinstance(ref, dict) else ""
        evidence = sections.get(sec) or {}
        if not sec or not evidence or evidence.get("missing_or_available") == "missing":
            warnings.append(f"unverified_citation:{str(sec)[:40]}")
        elif any(ref.get(k) and ref[k] != evidence.get(k) for k in ("source", "artifact_path")):
            warnings.append(f"mismatched_citation:{str(sec)[:40]}")
    return warnings


def detect_analyst_target_misuse(output: Dict[str, Any], packet: Dict[str, Any]) -> List[str]:
    warnings = []
    blob = json.dumps(output, default=str).lower()
    analysts = ((packet.get("sections") or {}).get("analysts") or {}).get("value") or {}
    if isinstance(analysts, dict):
        av = analysts.get("analyst_view") or {}
        atgt = str(av.get("price_target_range") or "")
        if atgt and "system target" in blob and atgt[:4] in blob:
            warnings.append("analyst_target_may_be_used_as_system_target")
    if re.search(r"analyst.{0,20}target.{0,20}system", blob):
        warnings.append("analyst_target_misuse_detected")
    return warnings


def apply_llm_guardrails(
    output: Dict[str, Any],
    packet: Dict[str, Any],
) -> Tuple[Dict[str, Any], List[str], str]:
    """Returns (output, warnings, status). status: ok | NEEDS_REVIEW | RULES_ONLY_FALLBACK."""
    result = deepcopy(output)
    warnings: List[str] = []
    blob = json.dumps(result, default=str)

    if result.get("ticker") != packet.get("ticker"):
        result["ticker"] = packet.get("ticker")
        warnings.append("ticker_identity_corrected")
    gate = packet.get("evidence_gate_status")
    if gate and result.get("evidence_gate_status") != gate:
        result["evidence_gate_status"] = gate
        warnings.append("evidence_gate_corrected")
    if gate == "BLOCKED":
        result["manual_review_required"] = True
        result["research_label"] = "Manual Review Required"
    missing = packet.get("missing_data") or []
    omitted = [m for m in missing if m not in (result.get("missing_evidence") or [])]
    if omitted:
        result["missing_evidence"] = list(dict.fromkeys((result.get("missing_evidence") or []) + missing))
        result["manual_review_required"] = True
        warnings.append("missing_evidence_restored")

    forbidden = scan_forbidden_language(blob)
    if forbidden:
        warnings.extend([f"forbidden_language:{p}" for p in forbidden[:5]])
        result["manual_review_required"] = True

    citations = detect_fake_citations(result, packet)
    warnings.extend(citations)
    warnings.extend(detect_analyst_target_misuse(result, packet))

    missing = packet.get("missing_data") or []
    if missing and result.get("confidence_label") == "HIGH_CONFIDENCE_SOURCE_GROUNDED":
        result["confidence_label"] = "LOW_CONFIDENCE_MISSING_DATA"
        warnings.append("overconfidence_with_missing_data")

    if "unsupported" in blob and not result.get("source_references"):
        warnings.append("unsupported_claim_without_source")

    status = "ok"
    if forbidden or len(warnings) >= 3:
        status = "NEEDS_REVIEW"
    if forbidden or citations:
        status = "RULES_ONLY_FALLBACK"

    result["guardrail_status"] = status
    result["guardrail_warnings"] = warnings
    result["forbidden_language_check"] = "fail" if forbidden else "pass"
    return result, warnings, status
