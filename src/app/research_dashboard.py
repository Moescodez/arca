"""
Swing / 6-month research dashboard — data layer for the local FastAPI UI.

Reads the latest research_board_full JSON (or watchlist fallback).
Thesis scoring ignores daily R/R gates; it surfaces conviction for longer horizons.
"""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.opportunity.evidence_completeness_gate import (
    cap_swing_thesis_grade,
    evaluate_evidence_completeness,
)

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

_STRONG_FUNDAMENTALS = frozenset(
    {"Elite Foundation", "Strong Foundation", "Good Speculative"}
)
_SUPPORT_DISCOUNT_LABELS = frozenset(
    {"Near Support", "Deep Discount", "Accumulation Watch", "Pullback to Trend"}
)
_POSITIVE_EPS = frozenset({"Beat", "Strong Beat", "Slight Beat"})


def _latest_file(pattern: str) -> Optional[Path]:
    if not REPORTS.exists():
        return None
    files = sorted(REPORTS.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def load_latest_research_records() -> Tuple[List[Dict[str, Any]], Optional[str], Optional[str]]:
    """Return (records, source_path, generated_at)."""
    latest_pointer = REPORTS / "research_board_full_latest.json"
    if latest_pointer.exists():
        try:
            data = json.loads(latest_pointer.read_text(encoding="utf-8"))
            records = data.get("records") or []
            if records:
                from src.data.datafill.enrichment_bridge import enrich_records_if_needed

                return (
                    enrich_records_if_needed(list(records)),
                    str(latest_pointer),
                    str(data.get("generated_at") or ""),
                )
        except Exception:
            pass

    path = _latest_file("research_board_full_*.json")
    if path:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            records = data.get("records") or []
            if records:
                from src.data.datafill.enrichment_bridge import enrich_records_if_needed

                return enrich_records_if_needed(list(records)), str(path), str(data.get("generated_at") or "")
        except Exception:
            pass

    from src.app.watchlist_loader import latest_watchlist_path, load_watchlist_json, records_from_watchlist_data

    wl = latest_watchlist_path()
    if not wl:
        return [], None, None
    data = load_watchlist_json(wl)
    return records_from_watchlist_data(data), str(wl), str(data.get("generated_at") or "")


def _desk(record: Dict[str, Any], name: str) -> Dict[str, Any]:
    return (record.get("analyst_reports") or {}).get(name) or {}


def _board(record: Dict[str, Any]) -> Dict[str, Any]:
    return record.get("research_board_summary") or _desk(record, "research_board") or {}


def _fundamentals_label(record: Dict[str, Any]) -> str:
    fund = _desk(record, "fundamentals")
    return str(
        fund.get("foundation_label")
        or fund.get("company_label")
        or record.get("company_evaluation_label")
        or ""
    )


def _technical_grade(record: Dict[str, Any]) -> str:
    tech = _desk(record, "technical")
    return str(tech.get("technical_grade") or record.get("setup_label") or "")


def _catalyst_score(record: Dict[str, Any]) -> Optional[float]:
    cat = _desk(record, "catalyst_quartr")
    raw = cat.get("catalyst_score") or record.get("catalyst_composite_score")
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _backtest_edge(record: Dict[str, Any]) -> str:
    bt = _desk(record, "backtest")
    return str(
        bt.get("backtest_edge_label")
        or record.get("historical_dependability_label")
        or ""
    )


def _support_summary(record: Dict[str, Any]) -> str:
    levels = record.get("key_levels") or {}
    supports = levels.get("support") or []
    discount = str(record.get("discount_label") or "")
    nearest = record.get("nearest_support")
    parts: List[str] = []
    if discount:
        parts.append(discount)
    if nearest:
        try:
            parts.append(f"support ${float(nearest):.2f}")
        except (TypeError, ValueError):
            parts.append(f"support {nearest}")
    elif supports:
        try:
            parts.append(f"support ${float(supports[0]):.2f}")
        except (TypeError, ValueError):
            pass
    return " · ".join(parts) if parts else "—"


def compute_swing_thesis(record: Dict[str, Any]) -> Dict[str, Any]:
    """
    6-month conviction score (0–100). Ignores daily trade_allowed / R/R gates.
    """
    score = 0.0
    strengths: List[str] = []
    gaps: List[str] = []

    grade = _technical_grade(record)
    if grade == "A":
        score += 25
        strengths.append("technical A setup")
    elif grade == "B":
        score += 18
        strengths.append("technical B setup")
    elif grade == "C":
        score += 8
    elif grade:
        gaps.append(f"technical grade {grade}")

    fund = _fundamentals_label(record)
    if fund in ("Elite Foundation", "Strong Foundation"):
        score += 25
        strengths.append("strong fundamentals")
    elif fund == "Good Speculative":
        score += 18
        strengths.append("good speculative fundamentals")
    elif fund.startswith("Neutral"):
        score += 10
    elif fund in ("ETF / Foundation N/A", "Missing Data"):
        gaps.append("fundamentals thin")
    elif fund:
        gaps.append(f"fundamentals {fund}")

    cat_score = _catalyst_score(record)
    if cat_score is not None:
        score += min(25.0, cat_score * 0.25)
        if cat_score >= 70:
            strengths.append("supportive catalyst")
        elif cat_score < 55:
            gaps.append("weak catalyst")

    discount = str(record.get("discount_label") or "")
    if discount in _SUPPORT_DISCOUNT_LABELS:
        score += 15
        strengths.append(discount.lower())

    eps_label = str(record.get("eps_surprise_label") or record.get("earnings_reaction_label") or "")
    if eps_label in _POSITIVE_EPS:
        score += 10
        strengths.append("recent earnings beat")
    elif not record.get("catalyst_research_available") and not record.get("quartr_summary_available"):
        gaps.append("catalyst research missing")

    edge = _backtest_edge(record).upper()
    if edge in ("DEPENDABLE", "DEVELOPING", "PROMISING"):
        score += 10
        strengths.append(f"backtest {edge.lower()}")
    elif edge == "AVOID":
        score -= 15
        gaps.append("backtest avoid")
    elif edge == "INSUFFICIENT":
        gaps.append("backtest sample insufficient")

    score = max(0.0, min(100.0, round(score, 1)))

    if score >= 70:
        thesis_grade = "High Conviction"
    elif score >= 50:
        thesis_grade = "Mixed / Research"
    else:
        thesis_grade = "Weak / Pass"

    completeness = evaluate_evidence_completeness(record)
    thesis_grade = cap_swing_thesis_grade(thesis_grade, completeness)

    return {
        "thesis_score": score,
        "thesis_grade": thesis_grade,
        "thesis_strengths": strengths[:5],
        "thesis_gaps": gaps[:5],
        "thesis_summary": _thesis_summary(record, thesis_grade, strengths, gaps),
        "evidence_completeness": completeness,
    }


def _thesis_summary(
    record: Dict[str, Any],
    grade: str,
    strengths: List[str],
    gaps: List[str],
) -> str:
    ticker = record.get("ticker") or "Ticker"
    if grade == "High Conviction":
        lead = f"{ticker} shows aligned swing-thesis signals"
    elif grade == "Mixed / Research":
        lead = f"{ticker} has partial swing-thesis alignment — manual chart review"
    else:
        lead = f"{ticker} lacks clean 6-month thesis alignment"
    if strengths:
        lead += f" ({strengths[0]}"
        if len(strengths) > 1:
            lead += f", {strengths[1]}"
        lead += ")"
    if gaps:
        lead += f"; gaps: {gaps[0]}"
    return lead


def _support_pattern_evidence(record: Dict[str, Any]) -> str:
    patterns = record.get("patterns") or record.get("matched_patterns") or []
    support = _support_summary(record)
    if patterns:
        pat = ", ".join(str(p) for p in patterns[:3])
        return f"{support} · patterns: {pat}" if support != "—" else f"patterns: {pat}"
    return support


def _row_company_name(record: Dict[str, Any]) -> Optional[str]:
    name = record.get("company_name")
    if name and str(name).lower() not in ("unknown", "—", ""):
        return str(name)
    fund = _desk(record, "fundamentals")
    for key in ("company_name", "name", "short_name"):
        val = fund.get(key)
        if val and str(val).lower() not in ("unknown", "—", ""):
            return str(val)
    profile = record.get("company_profile") or record.get("profile") or {}
    for key in ("company_name", "name", "shortName", "longName"):
        val = profile.get(key)
        if val and str(val).lower() not in ("unknown", "—", ""):
            return str(val)
    return record.get("ticker")


def _row_logo_url(record: Dict[str, Any]) -> str:
    from src.ui.ticker_logo import resolve_logo_url

    raw = record.get("logo_url")
    if not raw:
        profile = record.get("company_profile") or record.get("profile") or {}
        raw = profile.get("logo_url") or profile.get("logo")
    return resolve_logo_url(str(record.get("ticker") or ""), raw)


def _row_current_price(record: Dict[str, Any]) -> Optional[float]:
    for key in ("current_price", "last_price", "regular_market_price"):
        val = record.get(key)
        if val is not None:
            try:
                return float(val)
            except (TypeError, ValueError):
                continue
    rp = record.get("risk_plan") or {}
    val = rp.get("current_price")
    if val is not None:
        try:
            return float(val)
        except (TypeError, ValueError):
            pass
    return None


def _row_daily_change_pct(record: Dict[str, Any]) -> Optional[float]:
    for key in ("daily_change_pct", "quote_vs_close_pct", "change_pct", "regular_market_change_pct"):
        val = record.get(key)
        if val is not None:
            try:
                return float(val)
            except (TypeError, ValueError):
                continue
    return None


def _row_sparkline_closes(record: Dict[str, Any]) -> Optional[List[float]]:
    try:
        from src.ui.sparkline import load_sparkline_closes

        return load_sparkline_closes(str(record.get("ticker") or ""))
    except Exception:
        return None


def build_research_row(record: Dict[str, Any]) -> Dict[str, Any]:
    board = _board(record)
    thesis = compute_swing_thesis(record)
    pipeline = record.get("ticker_pipeline") or {}
    if pipeline.get("tracking_score") is not None:
        try:
            tracking = float(pipeline["tracking_score"])
            thesis = {
                **thesis,
                "thesis_score": record.get("ticker_pipeline_thesis_score") or round(tracking * 10, 1),
                "thesis_grade": record.get("ticker_pipeline_thesis_grade")
                or thesis.get("thesis_grade"),
            }
        except (TypeError, ValueError):
            pass
    cat = _desk(record, "catalyst_quartr")
    tech = _desk(record, "technical")
    completeness = thesis.get("evidence_completeness") or evaluate_evidence_completeness(record)

    outcome = {}
    try:
        from src.research.outcome_quality import evaluate_outcome_legitimacy

        outcome = evaluate_outcome_legitimacy(record)
    except Exception:
        pass

    return {
        "ticker": record.get("ticker"),
        "company_name": _row_company_name(record),
        "logo_url": _row_logo_url(record),
        "current_price": _row_current_price(record),
        "daily_change_pct": _row_daily_change_pct(record),
        "sparkline_closes": _row_sparkline_closes(record),
        "data_status": record.get("data_status"),
        "sector": record.get("sector"),
        "category": record.get("category"),
        "universe": record.get("universe"),
        "research_classification": board.get("research_classification"),
        "analyst_consensus": board.get("analyst_consensus"),
        "thesis_score": thesis["thesis_score"],
        "thesis_grade": thesis["thesis_grade"],
        "thesis_summary": thesis["thesis_summary"],
        "technical_grade": _technical_grade(record),
        "technical_bias": tech.get("technical_bias") or record.get("trade_bias"),
        "fundamentals_label": _fundamentals_label(record),
        "fundamentals_score": _desk(record, "fundamentals").get("fundamentals_score")
        or record.get("company_evaluation_score"),
        "catalyst_label": cat.get("catalyst_label") or record.get("catalyst_type"),
        "catalyst_score": _catalyst_score(record),
        "move_driver": cat.get("move_driver") or record.get("likely_move_driver"),
        "backtest_edge_label": _backtest_edge(record) or "—",
        "discount_label": record.get("discount_label"),
        "support_context": _support_summary(record),
        "support_pattern_evidence": _support_pattern_evidence(record),
        "eps_surprise_label": record.get("eps_surprise_label"),
        "next_earnings_date": record.get("next_earnings_date") or cat.get("next_earnings_date"),
        "earnings_timing_phase": record.get("earnings_timing_phase"),
        "in_earnings_thesis_window": record.get("in_earnings_thesis_window"),
        "earnings_timing_note": record.get("earnings_timing_note"),
        "daily_risk_gate": "PASS" if record.get("trade_allowed") else "BLOCKED",
        "options_label": _desk(record, "options").get("options_label") or record.get("options_label"),
        "source_confidence_label": record.get("source_confidence_label")
        or record.get("research_board_confidence_label"),
        "evidence_completeness_label": completeness.get("evidence_completeness_label"),
        "evidence_completeness_score": completeness.get("evidence_completeness_score"),
        "data_coverage_label": completeness.get("data_coverage_label"),
        "source_agreement_status": record.get("source_agreement_status"),
        "critical_single_source_fields": completeness.get("critical_single_source_fields"),
        "conflicting_fields": completeness.get("conflicting_fields"),
        "manual_review_required": completeness.get("manual_review_required"),
        "manual_review_priority": record.get("manual_review_priority"),
        "watch_reason": (record.get("watch_reason") or "")[:160],
        "outcome_legitimacy_score": outcome.get("outcome_legitimacy_score"),
        "outcome_legitimacy_label": outcome.get("outcome_legitimacy_label"),
        "datafill_enrichment": record.get("datafill_enrichment"),
        "risk_plan_type": (record.get("risk_plan") or {}).get("risk_plan_type") or record.get("risk_plan_type"),
        "risk_label": (record.get("risk_plan") or {}).get("risk_label") or record.get("risk_label"),
        "target_price": (record.get("risk_plan") or {}).get("target_price") or record.get("target_price"),
        "invalidation_price": (record.get("risk_plan") or {}).get("invalidation_price") or record.get("invalidation_price"),
        "estimated_rr": (record.get("risk_plan") or {}).get("estimated_rr") or record.get("estimated_rr"),
        "target_source": (record.get("risk_plan") or {}).get("target_source"),
        "invalidation_source": (record.get("risk_plan") or {}).get("invalidation_source"),
        "structure_confidence": (record.get("risk_plan") or {}).get("structure_confidence"),
        "risk_plan_blockers": (record.get("risk_plan") or {}).get("block_reasons") or [],
        "risk_plan_next_action": (record.get("risk_plan") or {}).get("next_research_action"),
        "risk_plan_unavailable_reason": (record.get("risk_plan") or {}).get("unavailable_reason") or record.get("risk_plan_unavailable_reason"),
        "risk_plan_next_command": (record.get("risk_plan") or {}).get("next_research_action")
        or f"python main.py diagnose-risk-plan --tickers {record.get('ticker')} --latest",
        "tracking_score": pipeline.get("tracking_score"),
        "overall_bias": pipeline.get("overall_bias") or record.get("trade_bias"),
        "pipeline_generated_at": pipeline.get("generated_at") or record.get("generated_at"),
        "pipeline_active": pipeline.get("active", record.get("active")),
        "evidence_issues": completeness.get("evidence_issues") or [],
        "missing_catalyst_inputs": cat.get("missing_catalyst_inputs") or [],
        "top_technical_risks": tech.get("top_technical_risks") or [],
        "catalyst_evidence_gaps": [
            str(r.get("category"))
            for r in (cat.get("catalyst_evidence") or [])
            if r.get("missing_data") or r.get("warning")
        ][:8],
    }


def _latest_risk_plan_diagnostics_path() -> Optional[str]:
    reports = Path(__file__).resolve().parents[2] / "reports"
    if not reports.exists():
        return None
    files = sorted(reports.glob("risk_plan_diagnostics_*.md"), reverse=True)
    return str(files[0]) if files else None


def _latest_options_diagnostics_path() -> Optional[str]:
    if not REPORTS.exists():
        return None
    files = sorted(REPORTS.glob("options_chain_diagnostics_*.md"), reverse=True)
    return str(files[0]) if files else None


def build_research_board_payload() -> Dict[str, Any]:
    records, source, generated_at = load_latest_research_records()
    from src.app.trading_workspace import read_object

    source_health = {}
    top5: List[Dict[str, Any]] = []
    blocked_candidates: List[Dict[str, Any]] = []
    try:
        path = _latest_file("source_health_check_*.json")
        source_health = read_object(path) if path else {}
    except Exception:
        pass
    try:
        from src.opportunity.backtest_first_ranker import rank_top_candidates_from_latest

        ranked = rank_top_candidates_from_latest(top_n=5)
        top5 = ranked.get("candidates") or []
        blocked_candidates = ranked.get("blocked_candidates") or []
    except Exception:
        blocked_candidates = []

    top_blockers: Dict[str, Any] = {}
    market_context: Dict[str, Any] = {}
    market_movers: Dict[str, Any] = {}
    candidate_partitions: Dict[str, Any] = {}
    actionable_blockers: List[Dict[str, Any]] = []
    readiness: Dict[str, Any] = {}
    try:
        from src.data.datafill.enrichment_bridge import top_blocker_summary
        from src.data.datafill.refresh_market_context import load_market_context_cache
        from src.research.actionable_blockers import build_actionable_blocker_summary
        from src.research.build_risk_plans import merge_risk_plan_into_record
        from src.research.market_context_panel import build_market_context_panel
        from src.research.readiness_score import compute_readiness_scores
        from src.research.watchlist_candidates import partition_candidates

        records = [merge_risk_plan_into_record(r) for r in records]
        top_blockers = top_blocker_summary(records)
        market_context = build_market_context_panel(load_market_context_cache())
        try:
            from src.research.market_movers import cached_market_movers

            market_movers = cached_market_movers()
        except Exception:
            market_movers = {"movers": [], "summary": None, "freshness": "missing"}
        candidate_partitions = partition_candidates(records, top5=top5)
        actionable_blockers = build_actionable_blocker_summary(
            top_blockers.get("block_reason_counts") or [],
            sample_tickers=[str(r.get("ticker") or "") for r in records[:8]],
        )
        readiness = compute_readiness_scores()
    except Exception:
        pass

    rows = [build_research_row(r) for r in records if r.get("ticker")]
    rows.sort(key=lambda r: (-float(r.get("thesis_score") or 0), str(r.get("ticker") or "")))

    grade_counts: Dict[str, int] = {}
    for row in rows:
        g = str(row.get("thesis_grade") or "unknown")
        grade_counts[g] = grade_counts.get(g, 0) + 1

    datafill_panels = _build_datafill_panels(rows)

    coverage_snapshot = {
        "partial": sum(1 for r in rows if r.get("evidence_completeness_label") == "Partial"),
        "usable": sum(1 for r in rows if r.get("evidence_completeness_label") in ("Complete", "Usable With Warnings")),
        "failed": sum(1 for r in rows if r.get("evidence_completeness_label") == "Failed"),
        "bad_data": sum(1 for r in rows if str(r.get("data_status") or "") == "BAD_DATA"),
    }

    try:
        from src.research.manual_review import build_manual_review_queue

        manual_queue = build_manual_review_queue(rows)
    except Exception:
        manual_queue = _load_manual_review_queue(rows)

    risk_plan_coverage = {
        "with_target": sum(1 for r in records if (r.get("risk_plan") or {}).get("target_price")),
        "with_invalidation": sum(
            1
            for r in records
            if (r.get("risk_plan") or {}).get("invalidation_price")
            or (r.get("risk_plan") or {}).get("invalidation_level")
        ),
        "promotable": sum(1 for r in records if (r.get("risk_plan") or {}).get("risk_plan_type") == "promotable"),
        "watchlist_only": sum(1 for r in records if (r.get("risk_plan") or {}).get("risk_plan_type") == "watchlist_only"),
        "diagnostic_only": sum(1 for r in records if (r.get("risk_plan") or {}).get("risk_plan_type") == "diagnostic_only"),
        "missing": sum(
            1
            for r in records
            if not (r.get("risk_plan") or {}).get("target_price")
            and (r.get("risk_plan") or {}).get("risk_plan_type", "unavailable") in ("unavailable", None)
        ),
        "total": len(records),
    }

    options_coverage = {
        "with_chain": sum(1 for r in records if r.get("options_chain_available")),
        "manual_only": sum(
            1
            for r in records
            if not r.get("options_chain_available")
            and str((r.get("datafill_enrichment") or {}).get("options_data_status") or "").startswith("MANUAL")
        ),
        "missing": sum(
            1
            for r in records
            if not r.get("options_chain_available")
            and not (r.get("datafill_enrichment") or {}).get("options_data_status")
        ),
        "total": len(records),
    }

    from src.ui.research_dashboard_live import (
        build_ai_insights,
        build_chart_analytics,
        build_live_data_status,
    )

    chart_analytics = build_chart_analytics(rows)
    live_data_status = build_live_data_status(records, source_health=source_health)
    ai_insights = build_ai_insights(rows, readiness)

    payload = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_path": source,
        "research_generated_at": generated_at,
        "record_count": len(rows),
        "thesis_grade_counts": grade_counts,
        "live_data_status": live_data_status,
        "chart_analytics": chart_analytics,
        "ai_insights": ai_insights,
        "source_health_snapshot": {
            "overall_status": source_health.get("overall_status"),
            "summary": source_health.get("summary"),
        },
        "data_coverage_snapshot": coverage_snapshot,
        "top5_candidates": top5,
        "datafill_panels": datafill_panels,
        "top_blockers": top_blockers,
        "actionable_blockers": actionable_blockers,
        "market_context": market_context,
        "market_movers": market_movers,
        "candidate_partitions": candidate_partitions,
        "readiness": readiness,
        "risk_plan_coverage": risk_plan_coverage,
        "risk_plan_diagnostics_link": _latest_risk_plan_diagnostics_path(),
        "options_coverage": options_coverage,
        "options_diagnostics_link": _latest_options_diagnostics_path(),
        "rows": rows,
        "research_journal": _load_journal_panel(),
        "manual_review_queue": manual_queue,
        "ai_evaluation_board": _load_ai_evaluation_board(rows),
        "blocked_candidates": blocked_candidates,
        "pro_dashboard_links": _load_pro_dashboard_links(),
        "system_status_brief": _load_system_status_brief(),
        "chart_watch_panel": _load_chart_watch_board_panel(),
        "supervisor_panel": build_supervisor_page_payload(cached_only=True),
    }
    try:
        from src.research.confluence_board_export import build_confluence_panel
        from src.research.options_board_export import build_options_research_panel

        tickers = [str(r.get("ticker") or "") for r in rows[:30]]
        payload["confluence_panel"] = build_confluence_panel(tickers)
        payload["options_research_panel"] = build_options_research_panel(tickers)
    except Exception:
        payload["confluence_panel"] = {}
        payload["options_research_panel"] = {}

    try:
        from src.research.freshness import workspace_freshness

        fresh_tickers = [str(r.get("ticker") or "") for r in rows if r.get("ticker")]
        if not fresh_tickers:
            from src.research.freshness import resolve_freshness_tickers

            fresh_tickers = resolve_freshness_tickers(watchlist=True)
        payload["workspace_freshness"] = workspace_freshness(fresh_tickers[:20])
    except Exception:
        payload["workspace_freshness"] = {}

    try:
        from src.research.gate_explain import build_gate_summary_for_tickers

        board_tickers = [str(r.get("ticker") or "") for r in rows[:30] if r.get("ticker")]
        payload["gate_summary"] = build_gate_summary_for_tickers(board_tickers)
    except Exception:
        payload["gate_summary"] = {
            "counts": {},
            "top_blockers": [],
            "gate_explain_command": "python main.py gate-explain --watchlist core",
        }

    return payload


def _load_journal_panel() -> Dict[str, Any]:
    try:
        from src.research.outcome_journal import build_journal_dashboard_payload

        return build_journal_dashboard_payload()
    except Exception:
        return {
            "count": 0,
            "open_count": 0,
            "entries": [],
            "suggested_command": "python main.py journal-add --ticker PLTR --from-latest",
        }


def _load_manual_review_queue(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    queue = []
    for r in rows:
        if not r.get("manual_review_required") and str(r.get("manual_review_priority") or "").lower() not in (
            "high",
            "medium-high",
        ):
            continue
        queue.append(
            {
                "ticker": r.get("ticker"),
                "priority": r.get("manual_review_priority") or "—",
                "thesis_grade": r.get("thesis_grade"),
                "evidence_label": r.get("evidence_completeness_label"),
                "watch_reason": (r.get("watch_reason") or "")[:120],
                "company_link": f"/research/company/{r.get('ticker')}",
            }
        )
    priority_order = {"high": 0, "medium-high": 1, "medium": 2, "low": 3}
    queue.sort(key=lambda x: priority_order.get(str(x.get("priority") or "").lower(), 9))
    return queue[:25]


def _load_ai_evaluation_board(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "data" / "research" / "companies"
    evaluated: List[Dict[str, Any]] = []
    missing: List[str] = []
    for r in rows[:30]:
        sym = str(r.get("ticker") or "").upper()
        if not sym:
            continue
        path = root / sym / "ai_evaluation.json"
        if not path.exists():
            missing.append(sym)
            continue
        try:
            import json

            ev = json.loads(path.read_text(encoding="utf-8"))
            evaluated.append(
                {
                    "ticker": sym,
                    "final_label": ev.get("final_research_label"),
                    "mode": ev.get("evaluation_mode"),
                    "can_be_promoted": ev.get("can_be_promoted"),
                    "link": f"/research/{sym}",
                }
            )
        except Exception:
            missing.append(sym)
    return {
        "evaluated_count": len(evaluated),
        "missing_count": len(missing),
        "evaluations": evaluated[:15],
        "missing_tickers": missing[:10],
        "suggested_command": "python main.py ai-research-batch --tickers TICKER --rules-only",
    }


def _load_pro_dashboard_links() -> Dict[str, Any]:
    from pathlib import Path

    reports = Path(__file__).resolve().parents[2] / "reports"

    def _latest(pattern: str) -> Optional[str]:
        files = sorted(reports.glob(pattern), reverse=True)
        return str(files[0]) if files else None

    return {
        "top5_markdown": _latest("top5_research_candidates_*.md"),
        "top5_json": _latest("top5_research_candidates_*.json"),
        "market_summary_md": _latest("market_summary_*.md"),
        "full_cycle_latest": str(reports / "full_cycle_latest.json") if (reports / "full_cycle_latest.json").exists() else None,
        "blocker_report_latest": str(reports / "blocker_report_latest.json")
        if (reports / "blocker_report_latest.json").exists()
        else None,
        "system_status_latest": str(reports / "system_status_latest.json")
        if (reports / "system_status_latest.json").exists()
        else None,
    }


def _load_system_status_brief() -> Dict[str, Any]:
    from pathlib import Path
    import json

    path = Path(__file__).resolve().parents[2] / "reports" / "system_status_latest.json"
    if not path.exists():
        return {
            "available": False,
            "suggested_command": "python main.py system-status-report",
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {
            "available": True,
            "overall": data.get("overall_system_health"),
            "last_full_cycle": (data.get("last_full_cycle") or {}).get("status"),
            "dashboard_readiness": data.get("dashboard_readiness"),
            "next_fixes": (data.get("next_highest_impact_fixes") or [])[:3],
        }
    except Exception:
        return {"available": False, "suggested_command": "python main.py system-status-report"}


def _build_datafill_panels(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """DATAFILL1 coverage panels for /research dashboard."""
    panels: Dict[str, Any] = {}
    try:
        from src.app.trading_workspace import read_object
        from configs.data_source_capabilities import capability_summary

        health_path = _latest_file("source_health_check_*.json")
        health = read_object(health_path) if health_path else {}
        panels["source_health"] = {
            "overall_status": health.get("overall_status"),
            "sources": [
                {"name": s.get("source_name"), "status": s.get("health_status")}
                for s in (health.get("sources") or [])[:12]
            ],
        }
        panels["source_capabilities"] = capability_summary()
    except Exception:
        panels["source_health"] = {"overall_status": "unknown"}

    try:
        from src.data.datafill.refresh_market_context import load_market_context_cache
        from src.research.market_context_panel import build_market_context_panel

        panels["market_context"] = build_market_context_panel(load_market_context_cache())
    except Exception:
        panels["market_context"] = {
            "status": "missing",
            "next_command": "python main.py refresh-market-context --safe",
        }

    panels["fundamentals_coverage"] = {"tickers_with_cache": 0}
    panels["sec_coverage"] = {"tickers_with_filings": 0}
    panels["catalyst_coverage"] = {"tickers_with_cache": 0}
    panels["options_data_status"] = {"manual_review": 0, "partial_chain": 0}
    panels["pattern_backtest_coverage"] = {"insufficient": 0, "usable": 0}
    panels["top5_evidence_gate"] = {
        "qualified": 0,
        "blocked": len(rows),
        "defensive": True,
    }

    try:
        from src.opportunity.backtest_first_ranker import rank_top_candidates_from_latest

        ranked = rank_top_candidates_from_latest(top_n=5)
        panels["top5_evidence_gate"] = {
            "qualified": len(ranked.get("candidates") or []),
            "blocked": len(ranked.get("blocked_candidates") or []),
            "defensive": ranked.get("defensive_mode"),
            "message": ranked.get("no_candidates_message"),
        }
    except Exception:
        pass

    for row in rows[:20]:
        t = str(row.get("ticker") or "").upper()
        if not t:
            continue
        try:
            from src.data.datafill.refresh_fundamentals import load_fundamentals_cache
            from src.data.datafill.refresh_catalysts import load_catalyst_cache
            from src.data.sec_edgar_provider import SEC_CACHE

            if load_fundamentals_cache(t):
                panels["fundamentals_coverage"]["tickers_with_cache"] += 1
            if load_catalyst_cache(t):
                panels["catalyst_coverage"]["tickers_with_cache"] += 1
            sec_path = SEC_CACHE / f"{t}_sec_summary.json"
            if sec_path.exists():
                import json

                sec = json.loads(sec_path.read_text(encoding="utf-8"))
                if int(sec.get("filings_found") or 0) > 0:
                    panels["sec_coverage"]["tickers_with_filings"] += 1
        except Exception:
            pass

    panels["tv_equivalent_coverage"] = _build_tv_equivalent_panels(rows)
    return panels


def _build_tv_equivalent_panels(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    from src.data.tradingview_equivalent_router import GROUP_FETCHERS, load_tv_equivalent_cache
    from configs.tradingview_equivalent_field_map import fields_for_group, build_tradingview_equivalent_field_map

    panel: Dict[str, Any] = {
        "no_scraping_policy": True,
        "groups": list(GROUP_FETCHERS.keys()),
        "tickers_with_cache": 0,
        "group_coverage_avg": {},
        "unavailable_fields": [
            f.canonical_field_name
            for f in build_tradingview_equivalent_field_map()
            if f.tradingview_direct_pull_status == "unavailable_without_license"
        ],
    }
    group_totals: Dict[str, List[float]] = {g: [] for g in GROUP_FETCHERS}
    tickers_seen = set()
    for row in rows[:20]:
        t = str(row.get("ticker") or "").upper()
        if not t:
            continue
        has_any = False
        for g in GROUP_FETCHERS:
            cached = load_tv_equivalent_cache(t, g)
            if not cached:
                continue
            has_any = True
            expected = len(fields_for_group(g))
            missing = len(cached.get("missing_fields") or [])
            cov = round(100.0 * max(0, expected - missing) / expected, 2) if expected else 0
            group_totals[g].append(cov)
        if has_any:
            tickers_seen.add(t)
    panel["tickers_with_cache"] = len(tickers_seen)
    for g, vals in group_totals.items():
        panel["group_coverage_avg"][g] = round(sum(vals) / len(vals), 2) if vals else 0
    return panel


def build_ticker_detail_payload(ticker: str, *, cached_only: bool = False) -> Dict[str, Any]:
    t = ticker.upper().strip()
    records, source, generated_at = load_latest_research_records()
    record = next((r for r in records if str(r.get("ticker", "")).upper() == t), None)
    if not record:
        return {
            "ticker": t,
            "error": f"No research data for {t}. Run: python main.py scan-universe custom --tickers {t}",
            "suggested_command": f"python main.py scan-universe custom --tickers {t}",
        }

    from src.opportunity.analyst_reports import enrich_analyst_reports
    from src.research.build_risk_plans import merge_risk_plan_into_record
    from src.verification.evidence_report import build_evidence_report

    rec = merge_risk_plan_into_record(dict(record))
    if not cached_only:
        rec.update(enrich_analyst_reports(rec))
    reports = rec.get("analyst_reports") or {}
    board = rec.get("research_board_summary") or reports.get("research_board") or {}
    thesis = compute_swing_thesis(rec)
    evidence = build_evidence_report(rec, cached_only=cached_only)
    datafill = _ticker_datafill_coverage(t)
    rp = rec.get("risk_plan") or {}

    return {
        "ticker": t,
        "source_path": source,
        "research_generated_at": generated_at,
        "thesis": thesis,
        "summary_row": build_research_row(rec),
        "research_board": board,
        "key_levels": rec.get("key_levels"),
        "discount_label": rec.get("discount_label"),
        "evidence": evidence,
        "datafill_coverage": datafill,
        "desks": {
            "fundamentals": reports.get("fundamentals"),
            "technical": reports.get("technical"),
            "catalyst": reports.get("catalyst_quartr"),
            "backtest": reports.get("backtest"),
            "options": reports.get("options"),
            "risk": reports.get("risk"),
        },
        "watch_reason": rec.get("watch_reason"),
        "what_would_improve_setup": rec.get("what_would_improve_setup"),
        "questions": board.get("questions_to_answer_before_deciding"),
        "final_summary": board.get("final_research_summary"),
        "earnings_runup": _load_earnings_runup_panel(t),
        "earnings_runup_conditions": _load_earnings_runup_conditions_panel(t),
        "tv_equivalent_hub": _load_tv_equivalent_hub(t),
        "ai_evaluation": _load_ai_evaluation_panel(t),
        "journal_outcomes": _load_ticker_journal_panel(t),
        "chart_watch": _load_chart_watch_ticker_panel(t),
        "risk_plan": {
            "target_price": rp.get("target_price"),
            "invalidation_price": rp.get("invalidation_price") or rp.get("invalidation_level"),
            "estimated_rr": rp.get("estimated_rr") or rp.get("risk_reward_ratio"),
            "target_source": rp.get("target_source") or rp.get("target_method"),
            "invalidation_source": rp.get("invalidation_source") or rp.get("invalidation_method"),
            "target_quality": rp.get("target_quality"),
            "invalidation_quality": rp.get("invalidation_quality"),
            "risk_label": rp.get("risk_label"),
            "risk_plan_type": rp.get("risk_plan_type"),
            "structure_confidence": rp.get("structure_confidence"),
            "volume_confirmation": rp.get("volume_confirmation"),
            "trend_alignment": rp.get("trend_alignment"),
            "block_reasons": rp.get("block_reasons") or [],
            "unavailable_reason": rp.get("unavailable_reason") or rec.get("risk_plan_unavailable_reason"),
            "analyst_target": rp.get("analyst_target"),
            "next_research_action": rp.get("next_research_action"),
            "next_command": rp.get("next_research_action") or f"python main.py diagnose-risk-plan --tickers {t} --latest",
        },
    }


def _load_chart_watch_board_panel() -> Dict[str, Any]:
    """Aggregate chart watch state for /research board."""
    import json
    from pathlib import Path

    from configs.chart_watcher import DEFAULT_WATCH_TICKERS

    cache = Path(__file__).resolve().parents[2] / "data" / "cache" / "chart_watch" / "dashboard_summary.json"
    if cache.exists():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            tickers = data.get("tickers") or []
            events: List[Dict[str, Any]] = []
            for row in tickers:
                events.extend(row.get("recent_events") or [])
            bullish = [e for e in events if e.get("direction") == "bullish"]
            bearish = [e for e in events if e.get("direction") == "bearish"]
            neutral = [e for e in events if e.get("direction") not in ("bullish", "bearish")]
            manual = [e for e in events if e.get("manual_review_required")]
            return {
                "available": True,
                "generated_at": data.get("generated_at"),
                "watched_tickers": [r.get("ticker") for r in tickers if r.get("ticker")],
                "ticker_rows": tickers,
                "latest_events": events[:20],
                "bullish_events": bullish[:10],
                "bearish_events": bearish[:10],
                "neutral_events": neutral[:10],
                "manual_review_events": manual[:10],
                "volume_spikes": [e for e in events if e.get("event_type") == "volume_spike"][:8],
                "vwap_events": [e for e in events if "vwap" in str(e.get("event_type", ""))][:8],
                "pattern_events": [e for e in events if "wedge" in str(e.get("event_type", "")) or "flag" in str(e.get("event_type", ""))][:8],
                "suggested_command": "python main.py chart-watch --tickers PLTR AMD NVDA META TSLA --timeframes 45m 1D --safe",
            }
        except Exception:
            pass

    try:
        from src.research.chart_watcher import load_chart_watch_state

        rows = []
        all_events: List[Dict[str, Any]] = []
        for sym in DEFAULT_WATCH_TICKERS:
            state = load_chart_watch_state(sym)
            if not state:
                continue
            evs = state.get("recent_events") or []
            all_events.extend(evs)
            rows.append({"ticker": sym, "status": "ok", "event_count": len(evs), "recent_events": evs[:5]})
        if rows:
            bullish = [e for e in all_events if e.get("direction") == "bullish"]
            bearish = [e for e in all_events if e.get("direction") == "bearish"]
            return {
                "available": True,
                "watched_tickers": [r["ticker"] for r in rows],
                "ticker_rows": rows,
                "latest_events": all_events[:20],
                "bullish_events": bullish[:10],
                "bearish_events": bearish[:10],
                "neutral_events": [e for e in all_events if e.get("direction") not in ("bullish", "bearish")][:10],
                "manual_review_events": [e for e in all_events if e.get("manual_review_required")][:10],
                "volume_spikes": [e for e in all_events if e.get("event_type") == "volume_spike"][:8],
                "vwap_events": [e for e in all_events if "vwap" in str(e.get("event_type", ""))][:8],
                "pattern_events": [e for e in all_events if "candidate" in str(e.get("event_type", ""))][:8],
                "suggested_command": "python main.py chart-watch --tickers PLTR AMD NVDA META TSLA --timeframes 45m 1D --safe",
            }
    except Exception:
        pass

    return {
        "available": False,
        "suggested_command": "python main.py chart-watch --tickers PLTR AMD NVDA META TSLA --timeframes 45m 1D --safe",
    }


def _load_chart_watch_ticker_panel(ticker: str) -> Dict[str, Any]:
    try:
        from src.research.chart_events import load_chart_events
        from src.research.chart_watcher import load_chart_watch_state
        from src.research.tradingview_alert_validation import validate_recent_alerts

        state = load_chart_watch_state(ticker)
        cmd = f"python main.py chart-watch --ticker {ticker.upper()} --timeframes 45m 1D --safe"
        if not state:
            return {"available": False, "suggested_command": cmd}
        events = load_chart_events(ticker, limit=15)
        tv_validation = []
        if state.get("timeframes"):
            tv_validation = validate_recent_alerts(state)
        rp = None
        try:
            from src.research.build_risk_plans import merge_risk_plan_into_record

            records, _, _ = load_latest_research_records()
            rec = next((r for r in records if str(r.get("ticker", "")).upper() == ticker.upper()), None)
            if rec:
                rp = merge_risk_plan_into_record(rec).get("risk_plan") or {}
        except Exception:
            rp = {}
        nearby_levels = []
        target = rp.get("target_price") if rp else None
        inv = rp.get("invalidation_price") or (rp.get("invalidation_level") if rp else None)
        price = None
        for _tf, block in (state.get("timeframes") or {}).items():
            ind = block.get("indicators") or {}
            if ind.get("status") == "ok":
                price = ind.get("price")
                break
        if price and target:
            dist = abs(float(price) - float(target)) / float(price) * 100
            if dist <= 3:
                nearby_levels.append({"type": "target", "level": target, "distance_pct": round(dist, 2)})
        if price and inv:
            dist = abs(float(price) - float(inv)) / float(price) * 100
            if dist <= 3:
                nearby_levels.append({"type": "invalidation", "level": inv, "distance_pct": round(dist, 2)})
        return {
            "available": True,
            "state": state,
            "timeframes": state.get("timeframes") or {},
            "recent_events": events,
            "tradingview_validation": tv_validation,
            "risk_plan_levels_nearby": nearby_levels,
            "suggested_command": cmd,
            "research_only_note": "Research-only chart observation — not a trade signal.",
        }
    except Exception:
        return {
            "available": False,
            "suggested_command": f"python main.py chart-watch --ticker {ticker.upper()} --timeframes 45m 1D --safe",
        }


def _chart_watch_panel_html(panel: Dict[str, Any], ticker: str) -> str:
    if not panel.get("available"):
        cmd = panel.get("suggested_command") or f"python main.py chart-watch --ticker {ticker} --timeframes 45m 1D --safe"
        return f"""<div class="panel">
    <h3>Chart Watch</h3>
    <p class="muted">No chart watch data on file.</p>
    <p><code>{_esc(cmd)}</code></p>
    <p class="muted">Research-only — local OHLCV indicators and pattern candidates.</p>
  </div>"""

    tf_blocks = []
    for tf, block in (panel.get("timeframes") or {}).items():
        ind = block.get("indicators") or {}
        if ind.get("status") != "ok":
            tf_blocks.append(f"<h4>{_esc(tf)}</h4><p class='muted'>Insufficient data</p>")
            continue
        ma = ind.get("moving_averages") or {}
        mom = ind.get("momentum") or {}
        vol = ind.get("volume") or {}
        vwap = ind.get("vwap") or {}
        atr = (ind.get("volatility") or {}).get("atr_14")
        trend = (ind.get("trend") or {}).get("label", "—")
        zones = ind.get("zones") or []
        zone_lines = "".join(
            f"<li>{_esc(z.get('type'))} @ {_esc(z.get('price'))} ({_esc(z.get('strength'))})</li>"
            for z in zones[:6]
        )
        patterns = block.get("patterns") or []
        pat_lines = "".join(
            f"<li>{_esc(p.get('pattern_name'))} conf={_esc(p.get('confidence'))}</li>" for p in patterns[:4]
        ) or "<li class='muted'>None</li>"
        tf_blocks.append(
            f"""<h4>{_esc(tf)}</h4>
    <p>Price: {_esc(ind.get('price'))} · Trend: {_esc(trend)}<br>
    SMA20: {_esc(ma.get('sma_20'))} · EMA20: {_esc(ma.get('ema_20'))} · EMA50: {_esc(ma.get('ema_50'))} · EMA200: {_esc(ma.get('ema_200'))}<br>
    VWAP: {_esc(vwap.get('value'))} · RSI: {_esc(mom.get('rsi_14'))} · ATR: {_esc(atr)} · RelVol: {_esc(vol.get('relative_volume'))}</p>
    <p><strong>Zones</strong></p><ul>{zone_lines or '<li class="muted">None</li>'}</ul>
    <p><strong>Pattern candidates</strong></p><ul>{pat_lines}</ul>"""
        )

    ev_lines = "".join(
        f"<li>[{_esc(e.get('timeframe'))}] {_esc(e.get('event_type'))} ({_esc(e.get('direction'))}) — {_esc(str(e.get('evidence') or '')[:100])}</li>"
        for e in (panel.get("recent_events") or [])[:8]
    ) or "<li class='muted'>None</li>"

    tv_lines = "".join(
        f"<li>{_esc(v.get('alert_type'))}: {_esc(v.get('status'))} — {_esc(v.get('detail'))}</li>"
        for v in (panel.get("tradingview_validation") or [])[:4]
    )
    tv_block = (
        f"<p><strong>TradingView validation</strong></p><ul>{tv_lines}</ul>"
        if tv_lines
        else "<p class='muted'>No TradingView alerts to validate.</p>"
    )

    nearby = panel.get("risk_plan_levels_nearby") or []
    nearby_lines = "".join(
        f"<li>{_esc(n.get('type'))} @ {_esc(n.get('level'))} ({_esc(n.get('distance_pct'))}% away)</li>"
        for n in nearby
    )

    return f"""<div class="panel">
    <h3>Chart Watch</h3>
    <p class="muted">{_esc(panel.get('research_only_note') or '')}</p>
    {''.join(tf_blocks)}
    <p><strong>Latest events</strong></p><ul>{ev_lines}</ul>
    {f'<p><strong>Risk plan levels nearby</strong></p><ul>{nearby_lines}</ul>' if nearby_lines else ''}
    {tv_block}
    <p><code>{_esc(panel.get('suggested_command') or '')}</code></p>
  </div>"""


def _load_supervisor_panel() -> Dict[str, Any]:
    try:
        from src.supervisor.project_memory import load_action_queue, load_decision_log, load_roadmap
        from src.supervisor.supervisor_plan import build_action_plan
        from src.supervisor.supervisor_state import run_supervisor_status
        from src.supervisor.upgrade_proposals import list_upgrade_proposals

        state = run_supervisor_status(persist=False)
        plan = build_action_plan(state)
        proposals = list_upgrade_proposals()[:5]
        queue = load_action_queue()
        desk_summary = {}
        try:
            from src.research.analyst_inspection import DESK_KEYS, inspect_universe_desks

            desk_summary = inspect_universe_desks("core_watchlist", limit=12)
            desk_summary["desk_keys"] = list(DESK_KEYS)
        except Exception:
            desk_summary = {}
        bob_audit: List[Dict[str, Any]] = []
        try:
            from src.supervisor.bob_audit import run_bob_audit

            bob_audit = run_bob_audit()
        except Exception:
            bob_audit = []
        system_operations: Dict[str, Any] = {}
        try:
            from src.supervisor.system_status import run_system_operations_status

            system_operations = run_system_operations_status(live_market_check=False)
        except Exception:
            system_operations = {}
        supervision_hierarchy: Dict[str, Any] = {}
        try:
            from src.supervisor.supervision_hierarchy import build_supervision_hierarchy

            supervision_hierarchy = build_supervision_hierarchy(bob_audit)
        except Exception:
            supervision_hierarchy = {}
        return {
            "available": True,
            "state": state,
            "roadmap": load_roadmap(),
            "bob_audit": bob_audit,
            "system_operations": system_operations,
            "supervision_hierarchy": supervision_hierarchy,
            "action_plan": {
                "do_now": plan.get("do_now") or [],
                "do_next": plan.get("do_next") or [],
                "later": plan.get("later") or [],
            },
            "action_queue": queue.get("items") or [],
            "upgrade_proposals": proposals,
            "decision_log": load_decision_log(limit=8),
            "latest_review": state.get("latest_supervisor_review"),
            "desk_inspection_summary": desk_summary,
            "suggested_command": "python main.py supervisor-daily --safe",
            "supervisor_link": "/research/supervisor",
            "research_only_note": state.get("research_only_note"),
        }
    except Exception:
        return {
            "available": False,
            "suggested_command": "python main.py supervisor-daily --safe",
            "supervisor_link": "/research/supervisor",
        }


def build_supervisor_page_payload(*, cached_only: bool = False) -> Dict[str, Any]:
    if cached_only:
        from src.supervisor.workspace_service import cached_payload

        return cached_payload()
    panel = _load_supervisor_panel()
    if not panel.get("available"):
        return {
            "available": False,
            "suggested_command": panel.get("suggested_command"),
        }
    return {"available": True, **panel}


def render_supervisor_page() -> str:
    from src.ui.supervisor_page import render_supervisor_page as _render

    return _render(build_supervisor_page_payload())


def _load_ticker_journal_panel(ticker: str) -> Dict[str, Any]:
    try:
        from src.research.outcome_journal import show_ticker_journal

        data = show_ticker_journal(ticker)
        if not data.get("entries"):
            return {
                "available": False,
                "suggested_command": f"python main.py journal-add --ticker {ticker} --from-latest",
            }
        return {"available": True, **data}
    except Exception:
        return {
            "available": False,
            "suggested_command": f"python main.py journal-add --ticker {ticker} --from-latest",
        }


def _journal_outcomes_panel_html(panel: Dict[str, Any], ticker: str) -> str:
    if not panel.get("available"):
        cmd = panel.get("suggested_command") or f"python main.py journal-add --ticker {ticker} --from-latest"
        return f"""<div class="panel">
    <h3>Journal &amp; Outcomes</h3>
    <p class="muted">No journal entries for this ticker yet.</p>
    <p><code>{_esc(cmd)}</code></p>
    <p class="muted">Research accountability only — not trade execution.</p>
  </div>"""
    lines = []
    for e in (panel.get("entries") or [])[:5]:
        out = e.get("outcome") or {}
        lines.append(
            f"<li><strong>{_esc(e.get('journal_id'))}</strong> — {_esc(e.get('research_type'))} · "
            f"status={_esc(e.get('status'))} · outcome={_esc(out.get('outcome_label'))} · "
            f"return={out.get('current_return_pct', '—')}% vs SPY={out.get('relative_return_vs_spy', '—')}%</li>"
        )
    return f"""<div class="panel">
    <h3>Journal &amp; Outcomes</h3>
    <p>Open: {panel.get('open_count', 0)} · Total: {panel.get('count', 0)} · <a href="/research/journal?ticker={_esc(ticker)}">All journal</a></p>
    <ul>{''.join(lines) or '<li class="muted">None</li>'}</ul>
    <p class="muted">Theoretical research returns only — not live P&amp;L.</p>
  </div>"""


def _load_ai_evaluation_panel(ticker: str) -> Dict[str, Any]:
    try:
        from src.research.ai_research_evaluator import load_ai_evaluation

        ev = load_ai_evaluation(ticker)
        if not ev:
            return {
                "available": False,
                "suggested_command": f"python main.py ai-research-evaluate --ticker {ticker} --rules-only",
            }
        return {"available": True, **ev}
    except Exception:
        return {
            "available": False,
            "suggested_command": f"python main.py ai-research-evaluate --ticker {ticker} --rules-only",
        }


def _ai_evaluation_panel_html(panel: Dict[str, Any], ticker: str) -> str:
    if not panel.get("available"):
        cmd = panel.get("suggested_command") or f"python main.py ai-research-evaluate --ticker {ticker} --rules-only"
        return f"""<div class="panel">
    <h3>AI Research Evaluation</h3>
    <p class="muted">No AI evaluation generated yet.</p>
    <p><code>{_esc(cmd)}</code></p>
    <p class="muted">AI is a research reviewer only — not a trading bot. Does not override hard evidence gates.</p>
  </div>"""

    def _ul(key: str) -> str:
        items = panel.get(key) or []
        if not items:
            return "<li class='muted'>None</li>"
        return "".join(f"<li>{_esc(x)}</li>" for x in items[:12])

    return f"""<div class="panel">
    <h3>AI Research Evaluation</h3>
    <p><strong>Mode:</strong> {_esc(panel.get('evaluation_mode'))} · {_esc(panel.get('llm_status'))}<br>
    <strong>Research quality:</strong> {_esc(panel.get('research_quality_label'))}<br>
    <strong>Strategy fit:</strong> {_esc(panel.get('strategy_fit_label'))}<br>
    <strong>Final label:</strong> {_esc(panel.get('final_research_label'))}<br>
    <strong>Can be promoted:</strong> {'yes' if panel.get('can_be_promoted') else 'no'}<br>
    <strong>Hard gate respected:</strong> {'yes' if panel.get('hard_gate_respected') else 'no'}</p>
    <p class="muted">{_esc(panel.get('summary', '')[:600])}</p>
    <h3>Evidence strengths</h3><ul>{_ul('evidence_strengths')}</ul>
    <h3>Evidence weaknesses</h3><ul>{_ul('evidence_weaknesses')}</ul>
    <h3>Contradictions</h3><ul>{_ul('contradictions')}</ul>
    <h3>Missing data</h3><ul>{_ul('missing_data')}</ul>
    <h3>Unsupported claims</h3><ul>{_ul('unsupported_claims')}</ul>
    <h3>Manual review questions</h3><ul>{_ul('manual_review_questions')}</ul>
    <h3>Thesis revision suggestions</h3><ul>{_ul('thesis_revision_suggestions')}</ul>
    <h3>Guardrail warnings</h3><ul>{_ul('guardrail_warnings')}</ul>
    <p class="muted">Generated {_esc(panel.get('generated_at'))} — research-only, no buy/sell language.</p>
  </div>"""


def _load_tv_equivalent_hub(ticker: str) -> Dict[str, Any]:
    try:
        from src.data.tv_equivalent.run import ticker_hub_payload

        return ticker_hub_payload(ticker)
    except Exception:
        return {
            "available": False,
            "suggested_command": f"python main.py refresh-tv-equivalent-data --tickers {ticker} --safe",
        }


def _tv_equivalent_hub_html(hub: Dict[str, Any], ticker: str) -> str:
    if not hub.get("available") and not hub.get("groups"):
        cmd = hub.get("suggested_command") or f"python main.py refresh-tv-equivalent-data --tickers {ticker} --safe"
        return f"""<div class="panel">
    <h3>TradingView-Equivalent Data Hub</h3>
    <p class="muted">No TV-equivalent cache on file. Run: <code>{_esc(cmd)}</code></p>
    <p class="muted">TradingView is the schema blueprint only — data pulled from official providers (no scraping).</p>
  </div>"""

    rows = []
    for g, info in (hub.get("groups") or {}).items():
        missing = info.get("missing_fields") or []
        conflicts = info.get("conflicting_fields") or []
        rows.append(
            f"<tr><td>{_esc(g)}</td><td>{_esc(info.get('coverage_pct', 0))}%</td>"
            f"<td>{_esc(info.get('source_agreement', '—'))}</td>"
            f"<td>{len(missing)}</td><td>{len(conflicts)}</td></tr>"
        )
    table = (
        "<table><thead><tr><th>Group</th><th>Coverage</th><th>Agreement</th><th>Missing</th><th>Conflicts</th></tr></thead><tbody>"
        + ("".join(rows) or "<tr><td colspan='5' class='muted'>No groups</td></tr>")
        + "</tbody></table>"
    )
    return f"""<div class="panel">
    <h3>TradingView-Equivalent Data Hub</h3>
    <p class="muted">Schema mirrors TradingView categories; machine-readable data from allowed providers only.</p>
    {table}
    <p class="muted">Next: <code>python main.py tv-equivalent-coverage --ticker {_esc(ticker)}</code></p>
  </div>"""


def _load_earnings_timing_fallback(ticker: str) -> Dict[str, Any]:
    try:
        from src.data.earnings_history.timing import build_earnings_timing_context

        return build_earnings_timing_context(ticker.upper())
    except Exception:
        return {}


def _earnings_timing_panel_html(timing: Dict[str, Any]) -> str:
    if not timing.get("next_earnings_date"):
        return ""
    future_rows = []
    for ev in timing.get("future_events") or []:
        future_rows.append(
            f"<tr><td>{_esc(ev.get('earnings_date'))}</td>"
            f"<td>{_esc(ev.get('fiscal_quarter') or '—')}</td>"
            f"<td>{_esc(ev.get('actual_release_timing') or '—')}</td></tr>"
        )
    future_table = ""
    if future_rows:
        future_table = (
            "<h4>Upcoming earnings dates</h4>"
            "<table><thead><tr><th>Date</th><th>Quarter</th><th>Timing</th></tr></thead><tbody>"
            + "".join(future_rows)
            + "</tbody></table>"
        )
    return f"""<div class="panel" style="border-left:3px solid #2563eb">
    <h3>📅 Earnings Timing (trade window)</h3>
    <p><strong>Next earnings:</strong> {_esc(timing.get('next_earnings_date'))} ({_esc(timing.get('report_timing'))})
    · <strong>{_esc(timing.get('days_until_next_earnings'))} days away</strong><br>
    <strong>Thesis window:</strong> {_esc(timing.get('thesis_window_start'))} → {_esc(timing.get('thesis_window_end'))}
    ({_esc(timing.get('thesis_window_trading_days'))}d pre) ·
    <strong>Phase:</strong> {_esc(timing.get('timing_phase'))} ·
    in window: {_esc(timing.get('in_thesis_window'))}</p>
    <p class="muted">{_esc(timing.get('trade_timing_note'))}</p>
    {future_table}
  </div>"""


def _load_earnings_runup_conditions_panel(ticker: str) -> Dict[str, Any]:
    try:
        from src.research.earnings_runup_study import load_latest_earnings_runup_conditions_study

        study = load_latest_earnings_runup_conditions_study(ticker)
        if not study:
            return {
                "available": False,
                "suggested_command": f"python main.py earnings-runup-conditions --ticker {ticker}",
            }
        return {
            "available": True,
            "generated_at": study.get("generated_at"),
            "runup1_conclusion": study.get("runup1_conclusion"),
            "baseline": study.get("baseline") or {},
            "overall_evaluation": study.get("overall_evaluation") or {},
            "best_conditions": study.get("best_conditions") or [],
            "weak_conditions": study.get("weak_conditions") or [],
            "insufficient_conditions": study.get("insufficient_conditions") or [],
            "benchmark": study.get("benchmark"),
            "earnings_timing": study.get("earnings_timing") or _load_earnings_timing_fallback(ticker),
        }
    except Exception:
        return {
            "available": False,
            "suggested_command": f"python main.py earnings-runup-conditions --ticker {ticker}",
        }


def _earnings_runup_conditions_panel_html(panel: Dict[str, Any], ticker: str) -> str:
    if not panel.get("available"):
        cmd = panel.get("suggested_command") or f"python main.py earnings-runup-conditions --ticker {ticker}"
        return f"""<div class="panel">
    <h3>Conditional Earnings Run-Up</h3>
    <p class="muted">No conditional study on file. Run: <code>{_esc(cmd)}</code></p>
  </div>"""

    baseline = panel.get("baseline") or {}
    overall = panel.get("overall_evaluation") or {}
    bench = panel.get("benchmark") or "QQQ"
    rows = []
    for c in panel.get("best_conditions") or []:
        wt = c.get("when_true") or {}
        rows.append(
            f"<tr><td>{_esc(c.get('condition_label'))}</td>"
            f"<td>{_esc(wt.get('events'))}</td>"
            f"<td>{_esc(wt.get('avg_30d_pre_return'))}</td>"
            f"<td>{_esc(wt.get('pct_outperform_benchmark'))}</td>"
            f"<td>{_esc(c.get('edge_label'))}</td></tr>"
        )
    weak_rows = []
    for c in (panel.get("weak_conditions") or [])[:3]:
        wt = c.get("when_true") or {}
        weak_rows.append(
            f"<li>{_esc(c.get('condition_label'))} — n={_esc(wt.get('events'))}, "
            f"avg={_esc(wt.get('avg_30d_pre_return'))}% ({_esc(c.get('edge_label'))})</li>"
        )
    insufficient = panel.get("insufficient_conditions") or []
    warn = ""
    if insufficient or overall.get("conclusion") == "Insufficient sample":
        warn = "<p class='muted'>⚠️ Some conditions have interesting patterns but sample size is below 6 events.</p>"

    table = (
        "<table><thead><tr><th>Condition</th><th>N</th><th>Avg 30d Pre</th>"
        f"<th>% vs {_esc(bench)}</th><th>Edge</th></tr></thead><tbody>"
        + ("".join(rows) or "<tr><td colspan='5' class='muted'>No supported conditions</td></tr>")
        + "</tbody></table>"
    )
    timing_html = _earnings_timing_panel_html(panel.get("earnings_timing") or {})
    return f"""{timing_html}<div class="panel">
    <h3>Conditional Earnings Run-Up</h3>
    <p><strong>RUNUP1 baseline (unchanged):</strong> {_esc(panel.get('runup1_conclusion'))}<br>
    <strong>Baseline avg 30d pre:</strong> {_esc(baseline.get('avg_30d_pre_return'))}% ·
    <strong>% positive:</strong> {_esc(baseline.get('pct_positive_30d_pre'))}% ·
    <strong>% vs {_esc(bench)}:</strong> {_esc(baseline.get('pct_outperform_benchmark'))}%</p>
    <p><strong>Conditional conclusion:</strong> {_esc(overall.get('conclusion'))}<br>
    <span class="muted">{_esc(overall.get('detail'))}</span></p>
    {warn}
    <h3>Best-performing conditions</h3>
    {table}
    <h3>Weak / no-edge conditions</h3>
    <ul>{''.join(weak_rows) or '<li class="muted">None highlighted</li>'}</ul>
    <p class="muted">Generated {_esc(panel.get('generated_at'))} — research-only, not a trade signal.</p>
  </div>"""


def _load_earnings_runup_panel(ticker: str) -> Dict[str, Any]:
    try:
        from src.research.earnings_runup_study import load_latest_earnings_runup_study

        study = load_latest_earnings_runup_study(ticker)
        if not study:
            return {
                "available": False,
                "suggested_command": f"python main.py earnings-runup-study --ticker {ticker}",
            }
        return {
            "available": True,
            "generated_at": study.get("generated_at"),
            "summary": study.get("summary") or {},
            "hypothesis_evaluation": study.get("hypothesis_evaluation") or {},
            "events": [e for e in (study.get("events") or []) if e.get("status") == "ok"],
            "report_paths": study.get("report_paths") or {},
            "benchmark": study.get("benchmark"),
            "earnings_timing": study.get("earnings_timing") or _load_earnings_timing_fallback(ticker),
        }
    except Exception:
        return {
            "available": False,
            "suggested_command": f"python main.py earnings-runup-study --ticker {ticker}",
        }


def _earnings_runup_panel_html(panel: Dict[str, Any], ticker: str) -> str:
    if not panel.get("available"):
        cmd = panel.get("suggested_command") or f"python main.py earnings-runup-study --ticker {ticker}"
        return f"""<div class="panel">
    <h3>Earnings Run-Up Study</h3>
    <p class="muted">No study on file. Run: <code>{_esc(cmd)}</code></p>
  </div>"""

    summary = panel.get("summary") or {}
    hyp = panel.get("hypothesis_evaluation") or {}
    events = panel.get("events") or []
    bench = panel.get("benchmark") or "QQQ"
    rows = []
    for ev in events[:12]:
        rows.append(
            f"<tr><td>{_esc(ev.get('earnings_date'))}</td>"
            f"<td>{_esc(ev.get('return_30d_pre'))}</td>"
            f"<td>{_esc(ev.get('qqq_relative_30d_pre'))}</td>"
            f"<td>{_esc(ev.get('spy_relative_30d_pre'))}</td>"
            f"<td>{_esc(ev.get('return_1d_post'))}</td>"
            f"<td>{_esc(ev.get('return_5d_post'))}</td>"
            f"<td>{_esc(ev.get('result_label'))}</td>"
            f"<td>{'yes' if ev.get('volume_expansion') else 'no' if ev.get('volume_expansion') is not None else '—'}</td></tr>"
        )
    table = (
        "<table><thead><tr>"
        "<th>Date</th><th>30d Pre</th><th>QQQ Rel</th><th>SPY Rel</th>"
        "<th>+1d</th><th>+5d</th><th>Label</th><th>Vol Exp</th>"
        "</tr></thead><tbody>"
        + ("".join(rows) or "<tr><td colspan='8' class='muted'>No usable events</td></tr>")
        + "</tbody></table>"
    )
    sample_note = (
        "<p class='muted'>⚠️ Sample limited — fewer than 6 usable events.</p>"
        if summary.get("sample_limited")
        else ""
    )
    timing_html = _earnings_timing_panel_html(panel.get("earnings_timing") or {})
    return f"""{timing_html}<div class="panel">
    <h3>Earnings Run-Up Study</h3>
    <p><strong>Conclusion:</strong> {_esc(hyp.get('conclusion'))}<br>
    <span class="muted">{_esc(hyp.get('detail'))}</span></p>
    <p><strong>Avg 30d pre-earnings return:</strong> {_esc(summary.get('avg_30d_pre_return'))}% ·
    <strong>% positive:</strong> {_esc(summary.get('pct_positive_30d_pre'))}% ·
    <strong>% outperform {_esc(bench)}:</strong> {_esc(summary.get('pct_outperform_qqq') if bench == 'QQQ' else summary.get('pct_outperform_spy'))}% ·
    <strong>Post pattern:</strong> {_esc(summary.get('post_earnings_pattern'))} ·
    <strong>Volume confirmation:</strong> {_esc(summary.get('volume_confirmation_rate'))}%</p>
    {sample_note}
    {table}
    <p class="muted">Generated {_esc(panel.get('generated_at'))} — research-only, not a trade signal.</p>
  </div>"""


def _ticker_datafill_coverage(ticker: str) -> Dict[str, Any]:
    """Normalized cache tables for ticker detail page."""
    t = ticker.upper()
    out: Dict[str, Any] = {"ticker": t, "research_only": True}
    try:
        from src.data.datafill.refresh_fundamentals import load_fundamentals_cache
        from src.data.datafill.refresh_catalysts import load_catalyst_cache
        from src.data.datafill.refresh_market_context import load_market_context_cache
        from src.research.outcome_quality import evaluate_outcome_legitimacy
        from pathlib import Path
        import json

        fund = load_fundamentals_cache(t)
        out["fundamentals_cache"] = {
            "present": bool(fund),
            "fields_present": (fund or {}).get("fields_present"),
            "agreement": (fund or {}).get("agreement"),
            "next_action": "python main.py refresh-fundamentals --tickers {t} --safe".format(t=t),
        }
        cat = load_catalyst_cache(t)
        out["catalyst_cache"] = {
            "present": bool(cat),
            "source_count": (cat or {}).get("source_count"),
            "next_action": "python main.py refresh-catalysts --tickers {t} --safe".format(t=t),
        }
        sec_path = ROOT / "data" / "cache" / "sec" / f"{t}_sec_summary.json"
        if sec_path.exists():
            out["sec_summary"] = json.loads(sec_path.read_text(encoding="utf-8"))
        else:
            out["sec_summary"] = {"sec_status": "missing", "next_action": f"python main.py refresh-sec-filings --tickers {t} --safe"}
        opt_path = ROOT / "data" / "cache" / "options" / f"{t}_options_chain_normalized.json"
        manual_path = ROOT / "data" / "manual" / "options" / f"{t}_manual_chain_checklist.md"
        if opt_path.exists():
            out["options_status"] = json.loads(opt_path.read_text(encoding="utf-8"))
        elif manual_path.exists():
            out["options_status"] = {"options_data_status": "MANUAL_REVIEW_REQUIRED", "checklist": str(manual_path)}
        else:
            out["options_status"] = {"options_data_status": "missing", "next_action": f"python main.py refresh-options-data --tickers {t} --safe"}
        out["market_context"] = load_market_context_cache()
        records, _, _ = load_latest_research_records()
        rec = next((r for r in records if str(r.get("ticker", "")).upper() == t), {"ticker": t})
        out["outcome_legitimacy"] = evaluate_outcome_legitimacy(rec)
    except Exception as exc:
        out["error"] = str(exc)[:120]
    return out


def _esc(text: Any) -> str:
    return html.escape(str(text if text is not None else ""))


def _grade_class(grade: str) -> str:
    g = (grade or "").lower()
    if "high" in g:
        return "pill-high"
    if "mixed" in g:
        return "pill-mixed"
    return "pill-weak"


def render_research_dashboard_page() -> str:
    """Futuristic light UI — charts, live data banner, completeness rings."""
    from src.ui.research_dashboard_v2 import render_research_dashboard_page as _render_v2

    return _render_v2()


def _evidence_table_html(rows: List[Dict[str, Any]], *, empty_msg: str = "Missing data — not scored.") -> str:
    if not rows:
        return f"<p class='muted'>{_esc(empty_msg)}</p>"
    out = ["<table style='width:100%;border-collapse:collapse;font-size:0.85rem'>"]
    out.append(
        "<tr><th>Category</th><th>Score</th><th>Evidence</th><th>Missing</th><th>Warning</th></tr>"
    )
    for row in rows:
        out.append(
            "<tr>"
            f"<td>{_esc(row.get('category'))}</td>"
            f"<td>{_esc(row.get('score'))}</td>"
            f"<td>{_esc(str(row.get('evidence') or '')[:200])}</td>"
            f"<td>{'yes' if row.get('missing_data') else 'no'}</td>"
            f"<td>{_esc(row.get('warning') or '—')}</td>"
            "</tr>"
        )
    out.append("</table>")
    return "".join(out)


def _risk_plan_panel_html(rp: Dict[str, Any], ticker: str) -> str:
    if not rp.get("target_price") and not rp.get("unavailable_reason"):
        cmd = rp.get("next_command") or f"python main.py diagnose-risk-plan --tickers {ticker} --latest"
        return f"""<p class="muted">No structure-based risk plan yet.</p>
    <p><code>{_esc(cmd)}</code></p>"""
    reason = rp.get("unavailable_reason") or "—"
    analyst = rp.get("analyst_target")
    analyst_line = f"<br><strong>Analyst target (not used):</strong> {_esc(analyst)}" if analyst else ""
    if not rp.get("target_price"):
        return f"""<p><strong>Type:</strong> {_esc(rp.get('risk_plan_type') or 'unavailable')}<br>
    <strong>Reason:</strong> {_esc(reason)}</p>
    <p><code>{_esc(rp.get('next_command') or '')}</code></p>{analyst_line}"""
    return f"""<p><strong>Type:</strong> {_esc(rp.get('risk_plan_type'))} · <strong>Label:</strong> {_esc(rp.get('risk_label'))}<br>
    <strong>Target:</strong> {_esc(rp.get('target_price'))} ({_esc(rp.get('target_source'))}) · <strong>Quality:</strong> {_esc(rp.get('target_quality') or '—')}<br>
    <strong>Invalidation:</strong> {_esc(rp.get('invalidation_price'))} ({_esc(rp.get('invalidation_source'))}) · <strong>Quality:</strong> {_esc(rp.get('invalidation_quality') or '—')}<br>
    <strong>Estimated R/R:</strong> {_esc(rp.get('estimated_rr'))} · <strong>Structure confidence:</strong> {_esc(rp.get('structure_confidence') or '—')}<br>
    <strong>Volume confirmation:</strong> {_esc(rp.get('volume_confirmation') or '—')} · <strong>Trend alignment:</strong> {_esc(rp.get('trend_alignment') or '—')}<br>
    <strong>Blockers:</strong> {_esc(', '.join(rp.get('block_reasons') or []) or '—')}</p>
    <p class="muted">Research-only levels — not execution instructions.</p>
    <p><strong>Next research action:</strong> <code>{_esc(rp.get('next_research_action') or rp.get('next_command') or '')}</code></p>{analyst_line}"""


def render_ticker_detail_page(payload: Dict[str, Any]) -> str:
    if payload.get("error"):
        return f"""<!DOCTYPE html><html><body style="font-family:sans-serif;padding:24px">
        <h1>{_esc(payload.get('ticker'))}</h1>
        <p>{_esc(payload['error'])}</p>
        <p><code>{_esc(payload.get('suggested_command'))}</code></p>
        <p><a href="/research">← Back to board</a></p></body></html>"""

    row = payload.get("summary_row") or {}
    thesis = payload.get("thesis") or {}
    board = payload.get("research_board") or {}
    evidence = payload.get("evidence") or {}
    completeness = evidence.get("evidence_completeness") or {}
    grade = thesis.get("thesis_grade") or ""
    strengths = thesis.get("thesis_strengths") or []
    gaps = thesis.get("thesis_gaps") or []

    def desk_block(title: str, desk: Optional[Dict[str, Any]]) -> str:
        if not desk:
            return f"<h3>{_esc(title)}</h3><p class='muted'>Missing data — not scored.</p>"
        summary_key = {
            "Fundamentals": "fundamentals_summary",
            "Technical": "technical_summary",
            "Catalyst": "catalyst_summary",
            "Backtest": "backtest_summary",
            "Risk (daily lens)": "risk_summary",
        }.get(title, "")
        summary = desk.get(summary_key) or desk.get("summary") or ""
        body = f"<p>{_esc(str(summary)[:800])}</p>" if summary else "<p class='muted'>Missing data — not scored.</p>"
        return f"<h3>{_esc(title)}</h3>{body}"

    levels = payload.get("key_levels") or {}
    supports = ", ".join(str(x) for x in (levels.get("support") or [])[:4])
    resistances = ", ".join(str(x) for x in (levels.get("resistance") or [])[:4])
    pat = evidence.get("pattern_evidence") or {}
    src = evidence.get("source_confidence") or {}
    missing = evidence.get("missing_data") or []
    df = payload.get("datafill_coverage") or {}
    leg = df.get("outcome_legitimacy") or {}

    datafill_html = ""
    if df:
        datafill_html = f"""<div class="panel">
    <h3>Data Coverage (DATAFILL)</h3>
    <p><strong>Outcome legitimacy:</strong> {_esc(leg.get('outcome_legitimacy_label'))} ({_esc(leg.get('outcome_legitimacy_score'))})<br>
    <strong>Fundamentals cache:</strong> {_esc((df.get('fundamentals_cache') or {}).get('fields_present', '—'))} fields<br>
    <strong>Catalyst sources:</strong> {_esc((df.get('catalyst_cache') or {}).get('source_count', '—'))}<br>
    <strong>Options status:</strong> {_esc((df.get('options_status') or {}).get('options_data_status', '—'))}</p>
    <p class="muted">Next: {_esc((df.get('fundamentals_cache') or {}).get('next_action', 'python main.py datafill-run --safe --fast'))}</p>
  </div>"""

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{_esc(payload.get('ticker'))} — Swing Thesis</title>
<style>
  body {{ font-family: ui-sans-serif, system-ui, sans-serif; background:#0f1419; color:#e7ecf3; margin:0; padding:24px; }}
  a {{ color:#3b82f6; }} .panel {{ background:#1a2332; border:1px solid #2d3a4f; border-radius:10px; padding:16px; margin-bottom:14px; }}
  h1 {{ margin-top:0; }} h3 {{ margin:0 0 8px; color:#8b9cb3; font-size:0.95rem; text-transform:uppercase; letter-spacing:.04em; }}
  .pill-high {{ background:rgba(34,197,94,.15); color:#86efac; padding:2px 8px; border-radius:999px; }}
  .pill-mixed {{ background:rgba(245,158,11,.15); color:#fcd34d; padding:2px 8px; border-radius:999px; }}
  .pill-weak {{ background:rgba(148,163,184,.15); color:#cbd5e1; padding:2px 8px; border-radius:999px; }}
  ul {{ margin:0; padding-left:18px; }} li {{ margin-bottom:6px; }} .muted {{ color:#8b9cb3; }}
  table th, table td {{ border-bottom:1px solid #2d3a4f; padding:6px 8px; text-align:left; vertical-align:top; }}
  table th {{ color:#8b9cb3; }}
</style></head><body>
  <p><a href="/research">← Research board</a></p>
  <h1>{_esc(payload.get('ticker'))} <span class="pill {_grade_class(grade)}">{_esc(grade)} · score {_esc(thesis.get('thesis_score'))}</span></h1>
  <p class="muted">{_esc(thesis.get('thesis_summary'))}</p>
  <div class="panel">
    <h3>Evidence Summary</h3>
    <p><strong>Completeness:</strong> {_esc(completeness.get('evidence_completeness_label'))} ({_esc(completeness.get('evidence_completeness_score'))})<br>
    <strong>Manual review:</strong> {'yes' if completeness.get('manual_review_required') else 'no'}<br>
    <strong>Verdict:</strong> {_esc(evidence.get('final_evidence_verdict') or '—')}</p>
  </div>
  <div class="panel">
    <h3>Risk Plan (structure-based)</h3>
    {_risk_plan_panel_html(payload.get('risk_plan') or {}, str(payload.get('ticker') or ''))}
  </div>
  <div class="panel">
    <h3>Key levels</h3>
    <p>Support: {_esc(supports or '—')}<br>Resistance: {_esc(resistances or '—')}<br>Discount: {_esc(payload.get('discount_label') or '—')}</p>
    <h3>Strengths</h3><ul>{''.join(f'<li>{_esc(s)}</li>' for s in strengths) or '<li class="muted">None tagged</li>'}</ul>
    <h3>Gaps</h3><ul>{''.join(f'<li>{_esc(g)}</li>' for g in gaps) or '<li class="muted">None tagged</li>'}</ul>
  </div>
  <div class="panel">
    <h3>Research board</h3>
    <p><strong>Classification:</strong> {_esc(board.get('research_classification'))}<br>
    <strong>Consensus:</strong> {_esc(board.get('analyst_consensus'))}</p>
    <p class="muted">{_esc(board.get('final_research_summary') or payload.get('final_summary') or '')[:1200]}</p>
  </div>
  <div class="panel"><h3>Fundamentals Evidence</h3>{_evidence_table_html(evidence.get('fundamentals_evidence_table') or [])}</div>
  <div class="panel"><h3>Technical Evidence</h3>{_evidence_table_html(evidence.get('technical_evidence_table') or [])}</div>
  <div class="panel">
    <h3>Pattern Evidence</h3>
    <p><strong>Detected:</strong> {_esc(', '.join(pat.get('detected_patterns') or []) or 'none')}<br>
    <strong>Primary:</strong> {_esc(pat.get('primary_pattern') or '—')}<br>
    <strong>Dependability:</strong> {_esc(pat.get('pattern_dependability_label') or '—')}<br>
    <strong>Warning:</strong> {_esc(pat.get('pattern_warning') or '—')}</p>
  </div>
  <div class="panel">{desk_block('Backtest', (payload.get('desks') or {}).get('backtest'))}</div>
  <div class="panel">
    <h3>Source Confidence</h3>
    <p><strong>Label:</strong> {_esc(src.get('source_confidence_label'))}<br>
    <strong>Agreement:</strong> {_esc(src.get('source_agreement_status'))}<br>
    <strong>OHLCV:</strong> {_esc(src.get('ohlcv_source'))}</p>
  </div>
  <div class="panel">
    <h3>Missing Data</h3>
    <ul>{''.join(f'<li>{_esc(m)}</li>' for m in missing[:15]) or '<li class="muted">None flagged</li>'}</ul>
  </div>
  <div class="panel">{desk_block('Fundamentals', (payload.get('desks') or {}).get('fundamentals'))}</div>
  <div class="panel">{desk_block('Technical', (payload.get('desks') or {}).get('technical'))}</div>
  <div class="panel">{desk_block('Catalyst', (payload.get('desks') or {}).get('catalyst'))}</div>
  <div class="panel">{desk_block('Risk (daily lens)', (payload.get('desks') or {}).get('risk'))}</div>
  {datafill_html}
  {_earnings_runup_panel_html(payload.get('earnings_runup') or {}, str(payload.get('ticker') or ''))}
  {_earnings_runup_conditions_panel_html(payload.get('earnings_runup_conditions') or {}, str(payload.get('ticker') or ''))}
  {_chart_watch_panel_html(payload.get('chart_watch') or {}, str(payload.get('ticker') or ''))}
  {_tv_equivalent_hub_html(payload.get('tv_equivalent_hub') or {}, str(payload.get('ticker') or ''))}
  {_ai_evaluation_panel_html(payload.get('ai_evaluation') or {}, str(payload.get('ticker') or ''))}
  {_journal_outcomes_panel_html(payload.get('journal_outcomes') or {}, str(payload.get('ticker') or ''))}
  <p class="muted">Research-only — manual chart + earnings review required before any decision.</p>
</body></html>"""


def render_journal_page(*, status_filter: Optional[str] = None, ticker: Optional[str] = None) -> str:
    from src.research.outcome_journal import build_journal_dashboard_payload
    from src.ui.journal_page import render_journal_page as _render

    payload = build_journal_dashboard_payload(status_filter=status_filter, ticker=ticker)
    return _render(payload, status_filter=status_filter, ticker=ticker)
