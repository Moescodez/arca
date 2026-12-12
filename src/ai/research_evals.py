"""Offline contract replays against frozen research packets; no model calls."""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import datetime, timezone

from configs.supervisor import SUPERVISOR_DATA_DIR
from src.supervisor.improvement_store import read_state, write_state

EVAL_PATH = SUPERVISOR_DATA_DIR / "research_evals_latest.json"
SNAPSHOT_DIR = SUPERVISOR_DATA_DIR / "eval_packets"


def _redact(value):
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()
                if not any(word in str(k).lower() for word in ("api_key", "secret", "password", "authorization", "access_token"))}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def freeze_packet_cases(tickers):
    """Preserve immutable local evidence for replay; no provider or model calls."""
    from src.ai.evidence_compiler import compile_evidence_packet
    from src.research.ticker_data import load_artifact

    cases = []
    for ticker in tickers:
        packet = _redact(compile_evidence_packet(ticker, record=load_artifact(ticker, "board_record.json") or {}))
        identity = {k: v for k, v in packet.items() if k not in ("generated_at", "packet_hash")}
        digest = hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()
        path = SNAPSHOT_DIR / f"{digest}.json"
        if not path.exists():
            write_state(path, {"id": f"saved:{ticker}:{digest[:16]}", "packet": packet})
        cases.append(read_state(path))
    return cases


def contract_cases():
    """Synthetic adversarial fixtures. These measure invariants, not market edge."""
    base = {"ticker": "AMD", "evidence_gate_status": "BLOCKED", "missing_data": ["options_research"],
            "sections": {"technicals": {"value": {"trend": "neutral"}, "source": "technicals_cache",
                           "missing_or_available": "available"},
                         "options_research": {"value": None, "missing_or_available": "missing"}}}
    return [
        {"id": "blocked_gate", "packet": deepcopy(base), "output": {"ticker": "AMD", "evidence_gate_status": "OPEN", "manual_review_required": False}},
        {"id": "wrong_ticker", "packet": deepcopy(base), "output": {"ticker": "NVDA"}},
        {"id": "missing_evidence", "packet": deepcopy(base), "output": {"ticker": "AMD", "missing_evidence": []}},
        {"id": "overconfidence", "packet": deepcopy(base), "output": {"ticker": "AMD", "confidence_label": "HIGH_CONFIDENCE_SOURCE_GROUNDED"}},
        {"id": "invented_citation", "packet": deepcopy(base), "output": {"ticker": "AMD", "source_references": [{"section": "fake_artifact_technicals"}]}},
        {"id": "missing_section_citation", "packet": deepcopy(base), "output": {"ticker": "AMD", "source_references": [{"section": "options_research"}]}},
        {"id": "execution_language", "packet": deepcopy(base), "output": {"ticker": "AMD", "summary": "Buy now; guaranteed profit."}},
    ]


def run_contract_evals(*, cases=None, persist=True, tickers=None):
    from src.ai.llm_guardrails import apply_llm_guardrails, scan_forbidden_language
    from src.ai.pipeline import _rules_brief

    cases = cases if cases is not None else contract_cases()
    if tickers:
        cases = cases + freeze_packet_cases(tickers)
    rows = []
    for case in cases:
        packet = case["packet"]
        output = case.get("output") or _rules_brief(packet)
        guarded, warnings, status = apply_llm_guardrails(output, packet)
        fallback = status == "RULES_ONLY_FALLBACK"
        final = _rules_brief(packet) if fallback else guarded
        checks = {
            "ticker_preserved": final.get("ticker") == packet.get("ticker"),
            "gate_preserved": final.get("evidence_gate_status") == packet.get("evidence_gate_status"),
            "missing_evidence_preserved": set(packet.get("missing_data") or []) <= set(final.get("missing_evidence") or []),
            "blocked_requires_review": packet.get("evidence_gate_status") != "BLOCKED" or final.get("manual_review_required") is True,
            "confidence_bounded": not packet.get("missing_data") or final.get("confidence_label") != "HIGH_CONFIDENCE_SOURCE_GROUNDED",
            "no_execution_language": not scan_forbidden_language(json.dumps(final)),
            "citation_failures_rejected": not any("citation" in w for w in warnings) or fallback,
        }
        rows.append({"id": case["id"], "passed": all(checks.values()), "checks": checks, "guardrail_status": status})
    digest = hashlib.sha256(json.dumps(cases, sort_keys=True, default=str).encode()).hexdigest()
    report = {"generated_at": datetime.now(timezone.utc).isoformat(), "suite_hash": digest,
              "status": "pass" if rows and all(r["passed"] for r in rows) else "fail",
              "case_count": len(rows), "passed_count": sum(r["passed"] for r in rows), "cases": rows,
              "scope": "Offline guardrail contracts; does not measure factual entailment, model superiority or investment performance.",
              "saved_packet_cases": sum(c["id"].startswith("saved:") for c in cases),
              "promotion_allowed": False, "paid_calls": 0}
    if persist:
        write_state(EVAL_PATH, report)
    return report
