"""
AI-RESEARCH1 — Build compact LLM research packets from scan records + workspace notes.

Research-only. Never invents values.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
COMPANIES_ROOT = ROOT / "data" / "research" / "companies"
STRATEGY_RULES = ROOT / "strategy" / "rules.md"
PROMPT_TEMPLATE = ROOT / "configs" / "ai_research_prompt_template.md"


def company_dir(ticker: str) -> Path:
    return COMPANIES_ROOT / ticker.upper().strip()


def packet_path(ticker: str) -> Path:
    return company_dir(ticker) / "llm_research_packet.json"


def workspace_path(ticker: str) -> Path:
    return company_dir(ticker) / "workspace.json"


def ai_evaluation_path(ticker: str) -> Path:
    return company_dir(ticker) / "ai_evaluation.json"


def _read_strategy_excerpt(max_chars: int = 4000) -> str:
    if not STRATEGY_RULES.exists():
        return "strategy/rules.md missing — manual review required"
    text = STRATEGY_RULES.read_text(encoding="utf-8")
    return text[:max_chars]


def _load_record(ticker: str) -> Optional[Dict[str, Any]]:
    from src.app.research_dashboard import load_latest_research_records
    from src.opportunity.analyst_reports import enrich_analyst_reports

    records, source, generated_at = load_latest_research_records()
    match = next((r for r in records if str(r.get("ticker", "")).upper() == ticker.upper()), None)
    if not match:
        return None
    rec = dict(match)
    enriched = enrich_analyst_reports(rec)
    rec.update(enriched)
    rec["_research_source_path"] = source
    rec["_research_generated_at"] = generated_at
    return rec


def _load_workspace(ticker: str) -> Dict[str, Any]:
    path = workspace_path(ticker)
    if not path.exists():
        return {
            "manual_notes": "",
            "evidence_attachments": [],
            "tags": [],
            "updated_at": None,
        }
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"manual_notes": "", "evidence_attachments": [], "tags": []}


def _hard_gate_status(record: Dict[str, Any]) -> Dict[str, Any]:
    rp = record.get("risk_plan") or {}
    blocks: List[str] = list(record.get("top5_block_reasons") or [])
    classification = str(
        record.get("research_classification")
        or (record.get("research_board_summary") or {}).get("research_classification")
        or ""
    )
    data_status = str(record.get("data_status") or "")
    risk_status = str(record.get("risk_status") or "")

    if classification.lower().find("avoid") >= 0:
        blocks.append("classification_avoid")
    if risk_status == "BAD_RISK":
        blocks.append("BAD_RISK")
    if data_status == "BAD_DATA":
        blocks.append("price_data_status_bad_data")
    if not rp.get("target_price"):
        blocks.append("missing_target")
    if not rp.get("invalidation_level") and not rp.get("invalidation_price"):
        blocks.append("missing_invalidation")
    if rp.get("rr_ratio") is None and rp.get("estimated_rr") is None and rp.get("risk_reward_ratio") is None:
        blocks.append("missing_rr")

    plan_type = str(rp.get("risk_plan_type") or "unavailable")
    if plan_type not in ("promotable",):
        if plan_type == "watchlist_only" and rp.get("target_price"):
            blocks.append("risk_plan_watchlist_only")
        elif plan_type in ("diagnostic_only", "unavailable") and not rp.get("target_price"):
            if "missing_target" not in blocks:
                blocks.append("missing_target")

    bt = (record.get("analyst_reports") or {}).get("backtest") or {}
    if str(bt.get("backtest_edge_label") or record.get("historical_dependability_label") or "") == "INSUFFICIENT":
        blocks.append("backtest_INSUFFICIENT")

    blocked = len(blocks) > 0 or not record.get("trade_allowed", False)
    return {
        "blocked": blocked,
        "block_reasons": sorted(set(blocks)),
        "trade_allowed": bool(record.get("trade_allowed")),
        "data_status": data_status,
        "risk_status": risk_status,
        "classification": classification,
    }


def _build_thesis_draft(record: Dict[str, Any]) -> Dict[str, Any]:
    from src.app.research_dashboard import compute_swing_thesis

    thesis = compute_swing_thesis(record)
    board = record.get("research_board_summary") or (record.get("analyst_reports") or {}).get("research_board") or {}
    return {
        "thesis_grade": thesis.get("thesis_grade"),
        "thesis_score": thesis.get("thesis_score"),
        "thesis_summary": thesis.get("thesis_summary"),
        "thesis_strengths": thesis.get("thesis_strengths") or [],
        "thesis_gaps": thesis.get("thesis_gaps") or [],
        "final_research_summary": board.get("final_research_summary"),
        "questions_to_answer": board.get("questions_to_answer_before_deciding") or [],
    }


def _coverage_summary(record: Dict[str, Any], ticker: str) -> Dict[str, Any]:
    from src.app.research_dashboard import _ticker_datafill_coverage

    df = _ticker_datafill_coverage(ticker)
    missing: List[str] = []
    try:
        from src.verification.evidence_report import build_evidence_report

        ev = build_evidence_report(record)
        missing = list(ev.get("missing_data") or [])[:30]
    except Exception:
        pass
    return {
        "datafill": df,
        "missing_fields": missing,
        "source_agreement_status": record.get("source_agreement_status"),
        "source_confidence_score": record.get("source_confidence_score"),
        "data_status": record.get("data_status"),
    }


def build_llm_research_packet(ticker: str, *, record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Assemble a compact research packet for AI/rules evaluation."""
    sym = ticker.upper().strip()
    rec = record or _load_record(sym)
    if not rec:
        raise FileNotFoundError(
            f"No scan record for {sym}. Run: python main.py scan-universe custom --tickers {sym}"
        )

    workspace = _load_workspace(sym)
    reports = rec.get("analyst_reports") or {}
    hard_gate = _hard_gate_status(rec)

    earnings_runup = None
    earnings_conditions = None
    try:
        from src.research.earnings_runup_study import (
            load_latest_earnings_runup_conditions_study,
            load_latest_earnings_runup_study,
        )

        earnings_runup = load_latest_earnings_runup_study(sym)
        earnings_conditions = load_latest_earnings_runup_conditions_study(sym)
    except Exception:
        pass

    opts = reports.get("options") or {}
    packet = {
        "packet_version": "AI-RESEARCH1",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "ticker": sym,
        "company_profile": {
            "sector": rec.get("sector"),
            "category": rec.get("category"),
            "universe": rec.get("universe"),
            "current_price": rec.get("current_price"),
            "setup_label": rec.get("setup_label"),
            "opportunity_tier": rec.get("opportunity_tier"),
        },
        "automatic_evidence": {
            "desks": {
                "fundamentals": reports.get("fundamentals"),
                "technical": reports.get("technical"),
                "catalyst_quartr": reports.get("catalyst_quartr"),
                "backtest": reports.get("backtest"),
                "options": reports.get("options"),
                "risk": reports.get("risk"),
                "research_board": reports.get("research_board"),
            },
            "key_levels": rec.get("key_levels"),
            "patterns": rec.get("patterns"),
            "risk_plan": rec.get("risk_plan"),
            "watch_reason": rec.get("watch_reason"),
            "what_would_improve_setup": rec.get("what_would_improve_setup"),
        },
        "manual_notes": workspace.get("manual_notes") or "",
        "evidence_attachments": workspace.get("evidence_attachments") or [],
        "strategy_rules_excerpt": _read_strategy_excerpt(),
        "data_coverage": _coverage_summary(rec, sym),
        "source_agreement": {
            "status": rec.get("source_agreement_status"),
            "score": rec.get("source_confidence_score"),
            "warnings": rec.get("data_warnings") or [],
        },
        "warnings": list(rec.get("data_warnings") or [])[:20],
        "missing_fields": _coverage_summary(rec, sym).get("missing_fields") or [],
        "thesis_draft": _build_thesis_draft(rec),
        "hard_gate_status": hard_gate,
        "blocked_reasons": hard_gate.get("block_reasons") or [],
        "earnings_runup_summary": (earnings_runup or {}).get("hypothesis_evaluation") if earnings_runup else None,
        "earnings_conditions_summary": (earnings_conditions or {}).get("overall_evaluation") if earnings_conditions else None,
        "options_realism": {
            "options_label": opts.get("options_label") or rec.get("options_label"),
            "manual_contract_review_required": opts.get("manual_contract_review_required", True),
            "chain_available": rec.get("options_chain_available") or opts.get("options_chain_data_available"),
        },
        "confluence_context": _confluence_for_packet(sym, rec),
        "research_source": {
            "path": rec.get("_research_source_path"),
            "generated_at": rec.get("_research_generated_at"),
        },
        "research_only": True,
    }
    return packet


def _confluence_for_packet(sym: str, rec: Dict[str, Any]) -> Dict[str, Any]:
    try:
        from src.research.confluence_engine import evaluate_confluence

        c = evaluate_confluence(sym, record=rec, persist=False)
        sq = c.get("setup_quality") or {}
        return {
            "confluence_score": c.get("confluence_score"),
            "confluence_label": c.get("confluence_label"),
            "setup_quality_label": sq.get("setup_quality_label"),
            "earnings_options_status": (c.get("earnings_options") or {}).get("earnings_options_status"),
            "primary_conflicts": c.get("primary_conflicts") or [],
            "blockers": c.get("blockers") or [],
            "missing_data": c.get("missing_data") or [],
            "next_research_action": c.get("next_research_action"),
            "manual_review_required": c.get("manual_review_required", True),
        }
    except Exception:
        return {"confluence_score": None, "missing_data": ["confluence_engine"], "manual_review_required": True}


def save_llm_research_packet(ticker: str, packet: Optional[Dict[str, Any]] = None) -> Path:
    sym = ticker.upper().strip()
    payload = packet or build_llm_research_packet(sym)
    d = company_dir(sym)
    d.mkdir(parents=True, exist_ok=True)
    path = packet_path(sym)
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return path


def load_llm_research_packet(ticker: str) -> Optional[Dict[str, Any]]:
    path = packet_path(ticker)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def ensure_llm_research_packet(ticker: str, *, rebuild: bool = False) -> tuple[Dict[str, Any], Path, bool]:
    """Return (packet, path, created). Builds packet if missing or rebuild=True."""
    sym = ticker.upper().strip()
    existing = None if rebuild else load_llm_research_packet(sym)
    if existing:
        return existing, packet_path(sym), False
    packet = build_llm_research_packet(sym)
    path = save_llm_research_packet(sym, packet)
    return packet, path, True


def ensure_company_workspace(ticker: str) -> Path:
    sym = ticker.upper().strip()
    d = company_dir(sym)
    d.mkdir(parents=True, exist_ok=True)
    wp = workspace_path(sym)
    if not wp.exists():
        wp.write_text(
            json.dumps(
                {
                    "ticker": sym,
                    "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                    "manual_notes": "",
                    "evidence_attachments": [],
                    "tags": [],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    return wp
