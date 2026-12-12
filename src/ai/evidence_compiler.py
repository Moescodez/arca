"""TERMINAL-8 — Canonical evidence packet compiler for AI review."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.ticker_data import artifact_path, load_artifact, load_ticker_bundle, save_artifact

ROOT = Path(__file__).resolve().parents[2]
TOKEN_BUDGET = 12000


def _field(
    value: Any,
    *,
    source: str,
    source_type: str = "internal_artifact",
    freshness: str = "unknown",
    confidence: str = "unknown",
    artifact: str = "",
    fetched_at: str = "",
) -> Dict[str, Any]:
    missing = value is None or value == "" or value == [] or value == {}
    return {
        "value": value if not missing else None,
        "source": source,
        "source_type": source_type,
        "freshness": freshness,
        "confidence": confidence if not missing else "missing",
        "missing_or_available": "missing" if missing else "available",
        "artifact_path": artifact,
        "fetched_at": fetched_at or "",
    }


def _artifact_freshness(data: Optional[Dict[str, Any]]) -> str:
    if not data:
        return "missing"
    ts = data.get("evidence_as_of") or data.get("fetched_at") or data.get("updated_at") or data.get("generated_at") or ""
    return ts or "unknown"


def _estimate_tokens(obj: Any) -> int:
    return len(json.dumps(obj, default=str)) // 4


def _trim_section(section: Dict[str, Any], max_tokens: int) -> tuple[Dict[str, Any], bool]:
    est = _estimate_tokens(section)
    if est <= max_tokens:
        return section, False
    trimmed = dict(section)
    val = trimmed.get("value")
    if isinstance(val, dict):
        trimmed["value"] = {k: val[k] for k in list(val.keys())[:8]}
    elif isinstance(val, list):
        trimmed["value"] = val[:5]
    elif isinstance(val, str) and len(val) > 800:
        trimmed["value"] = val[:800] + "...[truncated]"
    trimmed["truncated"] = True
    return trimmed, True


def compile_evidence_packet(ticker: str, *, record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Build token-budgeted canonical evidence packet."""
    sym = ticker.upper().strip()
    bundle = load_ticker_bundle(sym)
    if record is None:
        try:
            from src.app.ticker_terminal import load_ticker_record

            record = load_ticker_record(sym)
        except Exception:
            record = None

    sections: Dict[str, Any] = {}
    missing: List[str] = []
    sources: List[str] = []
    truncations: List[str] = []

    def add(key: str, artifact_name: str, source_label: str, extractor=None):
        data = bundle.get(artifact_name.replace(".json", "")) or load_artifact(sym, artifact_name)
        val = extractor(data) if extractor and data else data
        fresh = _artifact_freshness(data)
        field = _field(
            val, source=source_label, freshness=fresh,
            confidence="verified" if data else "missing",
            artifact=str(artifact_path(sym, artifact_name)), fetched_at=fresh,
        )
        if field["missing_or_available"] == "missing":
            missing.append(key)
        else:
            sources.append(source_label)
        sections[key] = field

    add("profile", "profile.json", "ticker_profile")
    add("company_summary", "fundamentals.json", "fundamentals", lambda d: {
        "summary": d.get("fundamentals_summary") or d.get("company_label"),
        "sector": d.get("sector"),
    })
    price = None
    if record and record.get("current_price") is not None:
        price = {
            "current_price": record.get("current_price"),
            "daily_change_pct": record.get("quote_vs_close_pct") or record.get("daily_change_pct"),
        }
    sections["price_snapshot"] = _field(price, source="research_record", freshness=_artifact_freshness(record))
    if not price:
        missing.append("price_snapshot")

    add("technicals", "technicals.json", "technicals_cache")
    add("patterns", "patterns.json", "pattern_engine")
    add("strategy_match", "strategy_backtests.json", "strategy_backtest")
    add("risk_plan", "risk_plan.json", "risk_plan_builder")
    add("options_research", "options_research.json", "options_research")
    add("confluence", "confluence.json", "confluence_engine")
    add("news", "news.json", "news_intelligence")
    add("earnings_intel", "earnings_intel.json", "earnings_intelligence")
    add("analysts", "analysts.json", "analyst_consensus")
    add("journal", "journal.json", "outcome_journal")

    # Legacy packet merge if present
    legacy = load_artifact(sym, "llm_research_packet.json")
    if legacy:
        sections["legacy_packet"] = _field(
            {
                "hard_gate_status": legacy.get("hard_gate_status"),
                "data_coverage": legacy.get("data_coverage"),
                "thesis_draft": legacy.get("thesis_draft"),
            },
            source="llm_research_packet",
            freshness=_artifact_freshness(legacy),
            artifact=str(artifact_path(sym, "llm_research_packet.json")),
        )

    gate_status = "unknown"
    if legacy:
        hard = legacy.get("hard_gate_status") or {}
        if hard.get("blocked") is True:
            gate_status = "BLOCKED"
        elif hard.get("blocked") is False:
            gate_status = "OPEN"
    elif record:
        daily_gate = record.get("daily_risk_gate")
        if daily_gate == "BLOCKED" or record.get("trade_allowed") is False:
            gate_status = "BLOCKED"
        elif daily_gate in ("OPEN", "PASS") or record.get("trade_allowed") is True:
            gate_status = "OPEN"

    per_section = max(TOKEN_BUDGET // max(len(sections), 1), 800)
    trimmed_sections = {}
    for k, v in sections.items():
        trimmed, was = _trim_section(v, per_section)
        trimmed_sections[k] = trimmed
        if was:
            truncations.append(k)

    packet = {
        "ticker": sym,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "research_only": True,
        "sections": trimmed_sections,
        "missing_data": missing,
        "source_quality": sources,
        "evidence_gate_status": gate_status,
        "token_budget_estimate": _estimate_tokens(trimmed_sections),
        "section_priority": list(trimmed_sections.keys()),
        "truncation_warnings": truncations,
        "packet_hash": "",
    }
    packet["packet_hash"] = hashlib.sha256(
        json.dumps({"ticker": sym, "sections": trimmed_sections, "missing_data": missing,
                    "evidence_gate_status": gate_status}, sort_keys=True, default=str).encode()
    ).hexdigest()[:16]
    return packet


def save_evidence_packet(ticker: str, packet: Optional[Dict[str, Any]] = None) -> Path:
    sym = ticker.upper().strip()
    payload = packet or compile_evidence_packet(sym)
    return save_artifact(sym, "ai_evidence_packet.json", payload)


def load_evidence_packet(ticker: str) -> Optional[Dict[str, Any]]:
    return load_artifact(ticker, "ai_evidence_packet.json")
