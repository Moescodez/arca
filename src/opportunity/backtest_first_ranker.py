"""
PD1B — Backtest-first research candidate ranking (research-only, no trade execution).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.analyst.analyst_execution_audit import audit_ticker_record
from src.opportunity.research_board_export import (
    ensure_analyst_reports,
    find_latest_research_board_json,
    load_records_from_full_json,
    research_board_row,
)
from src.opportunity.target_projection import build_target_projection

RESEARCH_ONLY_NOTE = "Research only — not financial advice. No automatic execution."

BACKTEST_EDGE_SCORES = {
    "DEPENDABLE": 95,
    "DEVELOPING": 75,
    "PROMISING": 70,
    "INSUFFICIENT": 35,
    "WEAK": 20,
    "AVOID": 5,
}

RISK_SCORES = {"OK": 90, "WARNING": 55, "BAD_RISK": 10}
TECH_GRADE_SCORES = {"A": 90, "B": 75, "C": 50, "D": 30, "F": 10}
SOURCE_CONF_PENALTY = {"Conflict": -40, "Missing": -50, "Low": -20, "Medium": 0, "High": 10}


@dataclass
class RankedCandidate:
    rank: int
    ticker: str
    trade_ready: bool
    watchlist_only: bool
    rank_score: float
    hard_blocks: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    row: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rank": self.rank,
            "ticker": self.ticker,
            "trade_ready": self.trade_ready,
            "watchlist_only": self.watchlist_only,
            "rank_score": self.rank_score,
            "hard_blocks": self.hard_blocks,
            "warnings": self.warnings,
            **self.row,
        }


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _check_price_sanity(
    record: Dict[str, Any],
    projection: Dict[str, Any],
    export_row: Dict[str, str],
) -> Tuple[bool, List[str], List[str]]:
    """Return (passed, block_reasons, warnings)."""
    blocks: List[str] = []
    warnings: List[str] = []
    price = _safe_float(projection.get("current_price") or record.get("current_price") or record.get("last_price"))

    if price is None:
        blocks.append("price_missing")
    elif price <= 0:
        blocks.append("price_non_positive")

    agreement = str(export_row.get("source_agreement_status") or record.get("source_agreement_status") or "")
    if agreement == "Conflict":
        blocks.append("price_source_conflict")
    elif agreement in ("Single Source", "Missing", "Low"):
        warnings.append(f"price_single_or_weak_source:{agreement or 'unknown'}")

    data_status = str(record.get("data_status") or "OK").upper()
    if data_status in ("BAD_DATA", "STALE"):
        blocks.append(f"price_data_status_{data_status.lower()}")

    return len(blocks) == 0, blocks, warnings


def _top5_evidence_blocks(
    *,
    export_row: Dict[str, str],
    projection: Dict[str, Any],
    completeness: Dict[str, Any],
    backtest_edge: str,
    risk_status: str,
    price_blocks: List[str],
) -> Tuple[List[str], List[str]]:
    """Return (hard_block_reasons, gate_warnings)."""
    blocks: List[str] = list(price_blocks)
    warnings: List[str] = []

    classification = str(export_row.get("research_classification") or "")
    if "Avoid / Poor Evidence" in classification or classification.startswith("Avoid"):
        blocks.append("classification_avoid")

    risk_label = str(export_row.get("risk_label") or risk_status or "").upper()
    if risk_label == "BAD_RISK":
        blocks.append("BAD_RISK")

    bt = backtest_edge.upper()
    if bt in ("INSUFFICIENT", "AVOID"):
        blocks.append(f"backtest_{bt}")

    if not projection.get("target_price"):
        blocks.append("missing_target")
    if not projection.get("invalidation_price"):
        blocks.append("missing_invalidation")
    if projection.get("estimated_RR") is None:
        blocks.append("missing_rr")

    plan_type = str((export_row.get("risk_plan_type") or projection.get("risk_plan_type") or "unavailable"))
    if plan_type != "promotable":
        if plan_type == "watchlist_only" and projection.get("target_price"):
            blocks.append("risk_plan_watchlist_only")
        elif plan_type in ("diagnostic_only", "unavailable"):
            reason = projection.get("unavailable_reason") or f"risk_plan_{plan_type}"
            if reason not in blocks:
                blocks.append(reason if len(reason) < 40 else "risk_plan_unavailable")

    ev_label = str(completeness.get("evidence_completeness_label") or "")
    if ev_label in ("Failed", "Insufficient"):
        blocks.append(f"evidence_{ev_label.lower()}")

    cov_label = str(completeness.get("data_coverage_label") or "")
    if cov_label in ("Missing", "Weak"):
        blocks.append(f"coverage_{cov_label.lower()}")

    agreement = str(export_row.get("source_agreement_status") or "")
    if agreement == "Conflict":
        blocks.append("source_agreement_conflict")

    return blocks, warnings


def _source_confidence_score(record: Dict[str, Any], export_row: Dict[str, str]) -> float:
    raw = _safe_float(record.get("source_confidence_score") or export_row.get("source_confidence_score"))
    if raw is not None:
        return raw
    label = str(record.get("source_confidence_label") or export_row.get("source_confidence_label") or "")
    agreement = str(record.get("source_agreement_status") or export_row.get("source_agreement_status") or "")
    base = 50.0
    if "High" in label:
        base = 85
    elif "Medium" in label:
        base = 65
    elif "Low" in label:
        base = 40
    if agreement in ("Conflict", "Missing"):
        base += SOURCE_CONF_PENALTY.get(agreement, -30)
    return base


def _options_structure(record: Dict[str, Any]) -> Tuple[str, bool]:
    """Return candidate options structure text and manual_contract_review_required."""
    opts = (record.get("analyst_reports") or {}).get("options") or {}
    chain_available = bool(opts.get("options_chain_data_available"))
    if chain_available:
        return (
            "Live options-chain data present — manual contract review still required before sizing.",
            True,
        )
    bias = str(record.get("trade_bias") or record.get("technical_bias") or "neutral").lower()
    direction = "call" if "long" in bias or "bull" in bias else "put" if "short" in bias or "bear" in bias else "call/put"
    dte = record.get("preferred_expiration_window") or opts.get("preferred_expiration_window") or "2-6 weeks"
    return (
        (
            f"{dte} {direction} candidate only if bid/ask spread is acceptable, "
            "OI/volume confirm liquidity, IV is not extreme, and risk gate improves. "
            "No specific strike/expiration — manual chain checklist required."
        ),
        True,
    )


def _why_ranked(record: Dict[str, Any], export_row: Dict[str, str], projection: Dict[str, Any]) -> str:
    parts = []
    bt = export_row.get("backtest_edge_label") or "INSUFFICIENT"
    tech = export_row.get("technical_grade") or "—"
    risk = export_row.get("risk_label") or record.get("risk_status") or "—"
    parts.append(f"Backtest edge {bt}")
    parts.append(f"technical grade {tech}")
    parts.append(f"risk gate {risk}")
    if projection.get("estimated_RR"):
        parts.append(f"estimated R/R {projection['estimated_RR']}")
    src = export_row.get("source_confidence_label") or record.get("source_confidence_label")
    if src:
        parts.append(f"source confidence {src}")
    return "; ".join(parts)


def _what_would_invalidate(record: Dict[str, Any], export_row: Dict[str, str], projection: Dict[str, Any]) -> str:
    inv = projection.get("invalidation_price")
    board = (record.get("analyst_reports") or {}).get("research_board") or record.get("research_board_summary") or {}
    risks = export_row.get("key_risks") or board.get("key_risks") or ""
    parts = []
    if inv:
        parts.append(f"Price breaks invalidation near {inv}")
    if risks:
        parts.append(str(risks)[:120])
    if export_row.get("risk_label") == "BAD_RISK":
        parts.append("Risk gate failure")
    return "; ".join(parts) if parts else "Resolve risk gate and confirm structure invalidation."


def _what_would_improve(record: Dict[str, Any], export_row: Dict[str, str]) -> str:
    return (
        export_row.get("what_would_improve_setup")
        or export_row.get("confirmation_needed")
        or record.get("next_manual_check")
        or "Improve backtest evidence and source confidence."
    )


def evaluate_candidate(record: Dict[str, Any], *, cached_only: bool = False) -> Tuple[float, bool, bool, List[str], List[str], Dict[str, Any]]:
    """Score one record; return score, trade_ready, watchlist_only, blocks, warnings, row."""
    from src.data.datafill.enrichment_bridge import enrich_record_full_cycle
    from src.data.market_data_service import refresh_record_live_price

    base = dict(record) if cached_only else refresh_record_live_price(ensure_analyst_reports(record))
    if cached_only:
        from src.data.datafill.enrichment_bridge import enrich_records_if_needed
        rec = enrich_records_if_needed([base])[0]
    elif base.get("full_cycle_enriched_at"):
        rec = dict(base)
    else:
        rec = enrich_record_full_cycle(dict(base))
    category = rec.get("category") or (rec.get("categories") or ["Custom Watchlist"])[0]
    export_row = research_board_row(rec, str(category))
    audit = audit_ticker_record(rec)
    projection = build_target_projection(rec)
    reports = rec.get("analyst_reports") or {}
    bt = reports.get("backtest") or {}
    opts_structure, manual_chain = _options_structure(rec)

    hard_blocks: List[str] = []
    warnings: List[str] = list(audit.warnings)
    validation_status = bt.get("validation_status") or rec.get("backtest_validation_status")
    if validation_status and validation_status != "passed":
        hard_blocks.append(f"backtest_validation:{validation_status}")

    backtest_edge = str(
        bt.get("backtest_edge_label") or rec.get("historical_dependability_label") or "INSUFFICIENT"
    ).upper()
    risk_status = str(rec.get("risk_status") or export_row.get("risk_label") or "WARNING").upper()
    data_status = str(rec.get("data_status") or "OK")

    if audit.execution_status == "FAIL":
        hard_blocks.append("analyst_audit_fail")
    if not audit.top5_eligible:
        hard_blocks.append("analyst_not_top5_eligible")
        trade_ready = False
    if audit.desks_missing:
        hard_blocks.append(f"missing_desks:{','.join(audit.desks_missing)}")

    trade_ready = True
    watchlist_only = False

    if risk_status == "BAD_RISK":
        hard_blocks.append("BAD_RISK")
        trade_ready = False
        watchlist_only = True

    if backtest_edge == "AVOID":
        hard_blocks.append("backtest_AVOID")
        trade_ready = False
        watchlist_only = True

    if data_status in ("BAD_DATA", "WARNING"):
        hard_blocks.append(f"data_status_{data_status}")
        trade_ready = False

    if not projection.get("target_price"):
        hard_blocks.append("no_valid_target")
        trade_ready = False

    if projection.get("backtest_edge_blocks_promotion"):
        trade_ready = False
        watchlist_only = True

    agreement = str(export_row.get("source_agreement_status") or "")
    if agreement in ("Conflict", "Missing"):
        warnings.append(f"source_agreement_{agreement}")
        trade_ready = False

    from src.opportunity.evidence_completeness_gate import evaluate_evidence_completeness

    completeness = evaluate_evidence_completeness(rec)
    if completeness.get("critical_single_source_fields"):
        warnings.append("critical_single_source_fields")
        trade_ready = False
    if completeness.get("conflicting_fields"):
        warnings.append("source_conflicts")
        trade_ready = False
    if not completeness.get("high_conviction_allowed"):
        watchlist_only = True

    if rec.get("backtest_insufficient_sample") or backtest_edge == "INSUFFICIENT":
        warnings.append("insufficient_backtest_sample")

    price_ok, price_blocks, price_warnings = _check_price_sanity(rec, projection, export_row)
    warnings.extend(price_warnings)

    top5_blocks, top5_gate_warnings = _top5_evidence_blocks(
        export_row=export_row,
        projection=projection,
        completeness=completeness,
        backtest_edge=backtest_edge,
        risk_status=risk_status,
        price_blocks=[] if price_ok else price_blocks,
    )
    warnings.extend(top5_gate_warnings)
    top5_qualified = len(top5_blocks) == 0

    # Ranking score (backtest-first weights)
    bt_score = BACKTEST_EDGE_SCORES.get(backtest_edge, 30)
    risk_score = RISK_SCORES.get(risk_status.replace(" ", "_"), 40)
    rr = _safe_float(projection.get("estimated_RR")) or 0
    rr_score = min(100, rr * 30) if rr else 0
    src_score = _source_confidence_score(rec, export_row)
    tech_grade = str(export_row.get("technical_grade") or rec.get("setup_label") or "C").upper()
    tech_score = TECH_GRADE_SCORES.get(tech_grade[:1] if tech_grade else "C", 40)
    cat_label = str(export_row.get("catalyst_label") or "")
    cat_score = 70 if cat_label and cat_label not in ("Unknown", "N/A") else 35
    fund_label = str(export_row.get("fundamentals_label") or "")
    fund_score = 70 if fund_label and "N/A" not in fund_label else 40
    opts_label = str(export_row.get("options_label") or "")
    opts_score = 65 if opts_label in ("Options Suitable", "Needs Chain Check") else 30
    manual_burden = 20 if manual_chain else 10

    rank_score = (
        bt_score * 0.28
        + risk_score * 0.18
        + rr_score * 0.12
        + src_score * 0.12
        + tech_score * 0.10
        + cat_score * 0.08
        + fund_score * 0.07
        + opts_score * 0.05
        - manual_burden * 0.05
    )

    if hard_blocks:
        rank_score *= 0.55
    if not trade_ready:
        rank_score *= 0.7

    row = {
        "ticker": export_row.get("ticker"),
        "current_price": projection.get("current_price"),
        "target_price": projection.get("target_price"),
        "target_source": projection.get("target_source"),
        "distance_to_target_pct": projection.get("distance_to_target_pct"),
        "invalidation_price": projection.get("invalidation_price"),
        "invalidation_distance_pct": projection.get("invalidation_distance_pct"),
        "estimated_RR": projection.get("estimated_RR"),
        "setup_grade": export_row.get("technical_grade"),
        "technical_bias": export_row.get("technical_bias"),
        "research_classification": export_row.get("research_classification"),
        "backtest_edge_label": backtest_edge,
        "backtest_sample_size": bt.get("sample_size") or rec.get("historical_sample_size"),
        "backtest_win_rate": bt.get("historical_win_rate") or rec.get("historical_win_rate"),
        "avg_forward_return": rec.get("historical_avg_forward_return"),
        "false_breakout_rate": bt.get("false_breakout_rate") or rec.get("historical_false_breakout_rate"),
        "risk_label": export_row.get("risk_label"),
        "source_confidence_score": _source_confidence_score(rec, export_row),
        "source_agreement_status": export_row.get("source_agreement_status"),
        "fundamentals_label": export_row.get("fundamentals_label"),
        "catalyst_label": export_row.get("catalyst_label"),
        "options_realism_label": (reports.get("options") or {}).get("options_realism_label") or opts_label,
        "candidate_options_structure": opts_structure,
        "manual_contract_review_required": manual_chain,
        "why_ranked": _why_ranked(rec, export_row, projection),
        "what_would_improve": _what_would_improve(rec, export_row),
        "what_would_invalidate": _what_would_invalidate(rec, export_row, projection),
        "research_page_handle": export_row.get("research_page_handle") or f"@{export_row.get('ticker')}ResearchDossier",
        "projection_confidence": projection.get("projection_confidence"),
        "projection_warning": projection.get("projection_warning"),
        "analyst_audit_status": audit.execution_status,
        "trade_ready": trade_ready,
        "watchlist_only": watchlist_only,
        "research_only": True,
        "evidence_completeness_label": completeness.get("evidence_completeness_label"),
        "data_coverage_label": completeness.get("data_coverage_label"),
        "critical_single_source_fields": completeness.get("critical_single_source_fields"),
        "conflicting_fields": completeness.get("conflicting_fields"),
        "conservative_target": projection.get("conservative_target"),
        "optimistic_target": projection.get("optimistic_target"),
        "manual_review_required": completeness.get("manual_review_required"),
        "top5_qualified": top5_qualified,
        "top5_block_reasons": top5_blocks,
        "risk_plan_type": (rec.get("risk_plan") or {}).get("risk_plan_type"),
    }
    return round(rank_score, 2), trade_ready, watchlist_only, hard_blocks, warnings, row


def rank_top_candidates(
    records: Sequence[Dict[str, Any]],
    *,
    top_n: int = 5,
    cached_only: bool = False,
) -> Dict[str, Any]:
    """Rank candidates backtest-first; return top N with metadata."""
    evaluated: List[Tuple[float, Dict[str, Any], bool, bool, List[str], List[str]]] = []
    for rec in records:
        ticker = str(rec.get("ticker") or "").upper()
        if not ticker:
            continue
        score, trade_ready, watchlist_only, blocks, warnings, row = evaluate_candidate(rec, cached_only=True) if cached_only else evaluate_candidate(rec)
        evaluated.append((score, row, trade_ready, watchlist_only, blocks, warnings))

    qualified = [(s, r, tr, wo, b, w) for s, r, tr, wo, b, w in evaluated if r.get("top5_qualified")]
    blocked = [(s, r, tr, wo, b, w) for s, r, tr, wo, b, w in evaluated if not r.get("top5_qualified")]

    qualified.sort(key=lambda x: (-x[0], x[1].get("ticker", "")))
    blocked.sort(key=lambda x: (-x[0], x[1].get("ticker", "")))

    candidates: List[RankedCandidate] = []
    for i, (score, row, trade_ready, watchlist_only, blocks, warnings) in enumerate(qualified[:top_n], start=1):
        candidates.append(
            RankedCandidate(
                rank=i,
                ticker=row.get("ticker", ""),
                trade_ready=trade_ready,
                watchlist_only=watchlist_only,
                rank_score=score,
                hard_blocks=blocks,
                warnings=warnings,
                row=row,
            )
        )

    blocked_candidates: List[Dict[str, Any]] = []
    for score, row, trade_ready, watchlist_only, blocks, warnings in blocked:
        blocked_candidates.append(
            {
                "ticker": row.get("ticker"),
                "classification": row.get("research_classification"),
                "risk_label": row.get("risk_label"),
                "backtest_edge_label": row.get("backtest_edge_label"),
                "missing_target": row.get("target_price") is None,
                "missing_invalidation": row.get("invalidation_price") is None,
                "missing_rr": row.get("estimated_RR") is None,
                "block_reasons": row.get("top5_block_reasons") or [],
                "what_would_improve": row.get("what_would_improve"),
                "rank_score": score,
                "trade_ready": trade_ready,
                "watchlist_only": True,
                "warnings": warnings,
                "row": row,
            }
        )

    defensive = len(candidates) == 0

    return {
        "top_n": top_n,
        "total_evaluated": len(evaluated),
        "candidates": [c.to_dict() for c in candidates],
        "blocked_candidates": blocked_candidates,
        "defensive_mode": defensive,
        "research_only_note": RESEARCH_ONLY_NOTE,
        "no_candidates_message": (
            "No Top 5 research candidates passed the evidence gate. System is correctly defensive."
            if defensive
            else None
        ),
    }


def rank_top_candidates_from_latest(*, top_n: int = 5, cached_only: bool = True) -> Dict[str, Any]:
    json_path = find_latest_research_board_json()
    if not json_path:
        return {
            "top_n": top_n,
            "total_evaluated": 0,
            "candidates": [],
            "defensive_mode": True,
            "source_path": None,
            "no_candidates_message": "No Top 5 research candidates passed the evidence gate. System is correctly defensive.",
        }
    records = load_records_from_full_json(json_path)
    from src.data.datafill.enrichment_bridge import enrich_records_if_needed

    records = enrich_records_if_needed(records)
    from src.research.build_risk_plans import merge_risk_plan_into_record

    records = [merge_risk_plan_into_record(r) for r in records]
    payload = rank_top_candidates(records, top_n=top_n, cached_only=cached_only)
    payload["source_path"] = str(json_path)
    return payload
