"""FIX-READINESS1 — Watchlist Candidate tier (between Top 5 and Blocked)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Set

ROOT = Path(__file__).resolve().parents[2]


def _company_research_exists(ticker: str) -> bool:
    d = ROOT / "data" / "research" / "companies" / ticker.upper()
    return (d / "llm_research_packet.json").exists() or (d / "ai_evaluation.json").exists()


def _ai_evaluation_exists(ticker: str) -> bool:
    return (ROOT / "data" / "research" / "companies" / ticker.upper() / "ai_evaluation.json").exists()


def _resolve_classification(record: Dict[str, Any]) -> str:
    board = record.get("research_board_summary") or {}
    reports = record.get("analyst_reports") or {}
    rb = reports.get("research_board") or {}
    return str(
        record.get("research_classification")
        or board.get("research_classification")
        or rb.get("research_classification")
        or ""
    ).lower()


def _resolve_backtest_label(record: Dict[str, Any]) -> str:
    bt = (record.get("analyst_reports") or {}).get("backtest") or {}
    return str(
        record.get("historical_dependability_label")
        or record.get("backtest_edge_label")
        or bt.get("backtest_edge_label")
        or ""
    ).upper()


def _prepare_record(record: Dict[str, Any]) -> Dict[str, Any]:
    from src.opportunity.evidence_completeness_gate import evaluate_evidence_completeness
    from src.research.build_risk_plans import merge_risk_plan_into_record

    rec = merge_risk_plan_into_record(dict(record))
    if not rec.get("evidence_completeness_label"):
        ev = evaluate_evidence_completeness(rec)
        rec["evidence_completeness_label"] = ev.get("evidence_completeness_label")
    return rec


def _watchlist_blockers(record: Dict[str, Any]) -> List[str]:
    reasons: List[str] = []
    rp = record.get("risk_plan") or {}
    plan_type = str(rp.get("risk_plan_type") or "unavailable")

    if not rp.get("target_price"):
        reasons.append("missing target")
    if not (rp.get("invalidation_price") or rp.get("invalidation_level")):
        reasons.append("missing invalidation")
    if plan_type in ("watchlist_only", "diagnostic_only"):
        reasons.append(f"risk plan {plan_type.replace('_', ' ')}")
    elif plan_type == "unavailable" and rp.get("unavailable_reason"):
        reasons.append(str(rp.get("unavailable_reason"))[:80])

    bt = _resolve_backtest_label(record)
    if bt in ("INSUFFICIENT", "AVOID"):
        reasons.append(f"backtest {bt.lower()}")

    classification = _resolve_classification(record)
    if "avoid" in classification:
        reasons.append("classification avoid")

    risk_label = str(rp.get("risk_label") or record.get("risk_label") or "").upper()
    if risk_label in ("WEAK_RISK", "BAD_RISK"):
        reasons.append(f"risk label {risk_label.lower().replace('_', ' ')}")

    rr = rp.get("estimated_rr") or rp.get("risk_reward_ratio")
    if rr is not None and float(rr) < 1.5:
        reasons.append(f"R/R {rr} below minimum")

    return reasons


def classify_candidate_tier(
    record: Dict[str, Any],
    *,
    top5_tickers: Set[str] | None = None,
) -> Dict[str, Any]:
    """Top 5 Qualified | Watchlist Candidate | Blocked Candidate."""
    rec = _prepare_record(record)
    sym = str(rec.get("ticker") or "").upper()
    top5_tickers = top5_tickers or set()
    data_status = str(rec.get("data_status") or "OK")

    if sym in top5_tickers:
        return {
            "tier": "Top 5 Qualified",
            "tier_reason": "Passed strict Top 5 evidence gates.",
            "researchable": True,
        }

    if data_status == "BAD_DATA":
        return {
            "tier": "Blocked Candidate",
            "tier_reason": "Price data BAD_DATA — fix before manual research.",
            "researchable": False,
            "next_command": f"python main.py diagnose-price-data --tickers {sym} --latest",
        }

    has_research = _company_research_exists(sym)
    has_ai = _ai_evaluation_exists(sym)
    evidence = str(rec.get("evidence_completeness_label") or "")
    usable_evidence = evidence in ("Complete", "Usable With Warnings", "Partial")
    rp = rec.get("risk_plan") or {}
    has_risk_structure = bool(
        rp.get("target_price") and (rp.get("invalidation_price") or rp.get("invalidation_level"))
    )

    if data_status in ("OK", "WARNING") and (
        has_research or has_ai or usable_evidence or has_risk_structure
    ):
        reasons = _watchlist_blockers(rec)
        return {
            "tier": "Watchlist Candidate",
            "tier_reason": (
                f"Worth manual research — Top 5 blocked: {', '.join(reasons)}."
                if reasons
                else "Desk evidence present — manual research tier."
            ),
            "researchable": True,
            "watchlist_blockers": reasons,
            "risk_plan_type": rp.get("risk_plan_type"),
            "next_command": f"python main.py company-research-ai-run --ticker {sym} --safe",
        }

    if data_status == "WARNING":
        return {
            "tier": "Watchlist Candidate",
            "tier_reason": "Data WARNING — verify prices; some desk evidence may be usable.",
            "researchable": True,
            "next_command": f"python main.py diagnose-price-data --tickers {sym} --latest",
        }

    return {
        "tier": "Blocked Candidate",
        "tier_reason": "Insufficient evidence or hard gates — not research-ready.",
        "researchable": False,
        "next_command": f"python main.py full-cycle-run --tickers {sym} --safe --fast",
    }


def partition_candidates(
    records: List[Dict[str, Any]],
    *,
    top5: List[Dict[str, Any]] | None = None,
) -> Dict[str, List[Dict[str, Any]]]:
    top5_tickers = {str(c.get("ticker", "")).upper() for c in (top5 or [])}
    qualified: List[Dict[str, Any]] = []
    watchlist: List[Dict[str, Any]] = []
    blocked: List[Dict[str, Any]] = []

    for rec in records:
        sym = str(rec.get("ticker") or "").upper()
        if not sym:
            continue
        tier_info = classify_candidate_tier(rec, top5_tickers=top5_tickers)
        row = {"ticker": sym, **tier_info}
        if tier_info["tier"] == "Top 5 Qualified":
            qualified.append(row)
        elif tier_info["tier"] == "Watchlist Candidate":
            watchlist.append(row)
        else:
            blocked.append(row)

    return {
        "qualified": qualified,
        "watchlist": watchlist,
        "blocked": blocked,
    }
