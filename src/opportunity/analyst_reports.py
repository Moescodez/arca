"""
Phase L2 — Analyst report envelope (Research Analyst Network).

Builds seven desk payloads from existing scan record fields only.
No new data sources, scoring, or trade instructions.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.opportunity.research_board import build_research_board_narrative


def build_analyst_reports(record: Dict[str, Any]) -> Dict[str, Any]:
    """Assemble all seven analyst desk reports from an enriched scan record."""
    reports = {
        "fundamentals": _build_fundamentals_desk(record),
        "technical": _build_technical_desk(record),
        "backtest": _build_backtest_desk(record),
        "catalyst_quartr": _build_catalyst_quartr_desk(record),
        "options": _build_options_desk(record),
        "risk": _build_risk_desk(record),
    }
    reports["research_board"] = build_research_board_narrative(record, reports)
    return reports


def enrich_analyst_reports(record: Dict[str, Any]) -> Dict[str, Any]:
    """Attach analyst_reports and research_board_summary to a record."""
    reports = build_analyst_reports(record)
    try:
        from src.data.source_confidence import enrich_analyst_reports_with_sources

        enrich_analyst_reports_with_sources(record, reports)
    except Exception:
        pass
    board = reports["research_board"]
    return {"analyst_reports": reports, "research_board_summary": board}


def format_analyst_reports_console_line(record: Dict[str, Any]) -> str:
    """Delegate to Phase L3 Research Board console formatter."""
    from src.opportunity.research_board import format_research_board_console

    return format_research_board_console(record)


def _build_fundamentals_desk(record: Dict[str, Any]) -> Dict[str, Any]:
    from src.strategy.fundamentals_analyst import build_fundamentals_analyst_report

    return build_fundamentals_analyst_report(record)


def _build_technical_desk(record: Dict[str, Any]) -> Dict[str, Any]:
    from src.strategy.technical_analyst import build_technical_analyst_report

    return build_technical_analyst_report(record)


def _build_backtest_desk(record: Dict[str, Any]) -> Dict[str, Any]:
    edge = record.get("historical_dependability_label") or "INSUFFICIENT"
    weak_patterns = _weak_patterns_from_stats(record.get("matched_pattern_stats") or [])

    best_tf = None
    tfs = record.get("best_timeframes")
    if isinstance(tfs, list) and tfs:
        best_tf = tfs[0]
    elif record.get("backtest_context_available"):
        for stat in record.get("matched_pattern_stats") or []:
            tf = stat.get("timeframe")
            if tf:
                best_tf = tf
                break

    summary = record.get("backtest_context_note") or (
        "Backtest desk: no accuracy report attached — run pattern backtest for historical context."
        if not record.get("backtest_context_available")
        else f"Backtest desk: {edge} — see matched patterns for detail."
    )

    return {
        "backtest_edge_label": edge,
        "historical_win_rate": record.get("historical_win_rate"),
        "sample_size": record.get("historical_sample_size"),
        "false_breakout_rate": record.get("historical_false_breakout_rate"),
        "average_realized_rr": record.get("historical_avg_realized_rr"),
        "best_timeframe": best_tf,
        "weak_patterns": weak_patterns,
        "backtest_summary": summary,
    }


def _weak_patterns_from_stats(stats: List[Dict[str, Any]]) -> List[str]:
    weak: List[str] = []
    for stat in stats:
        label = stat.get("dependability_label") or stat.get("label")
        name = stat.get("pattern") or stat.get("name") or "pattern"
        if label in ("AVOID", "WEAK"):
            weak.append(f"{name} ({label})")
        elif stat.get("win_rate_pct") is not None and float(stat["win_rate_pct"]) < 45:
            weak.append(f"{name} (low win rate)")
    return weak[:6]


def _build_catalyst_quartr_desk(record: Dict[str, Any]) -> Dict[str, Any]:
    from src.strategy.catalyst_quartr_analyst import build_catalyst_quartr_analyst_report

    return build_catalyst_quartr_analyst_report(record)


def _build_options_desk(record: Dict[str, Any]) -> Dict[str, Any]:
    from src.options.options_realism import build_options_realism

    realism = build_options_realism(record)
    label = record.get("options_label") or "Needs Chain Check"
    warnings = list(record.get("options_warnings") or [])
    style = record.get("likely_option_style")
    direction = record.get("suggested_direction")
    expression = style or direction or "watch"

    summary = realism.get("options_realism_summary") or (
        f"Options desk: {label} — research only, manual chain review."
    )
    if warnings:
        summary += f" Note: {warnings[0]}"

    return {
        "options_suitability_score": record.get("options_opportunity_score"),
        "options_label": label,
        "likely_expression": expression,
        "manual_chain_check_required": True,
        "options_warnings": warnings,
        "options_summary": summary,
        "options_realism_label": realism.get("options_realism_label"),
        "options_manual_checklist": realism.get("options_manual_checklist"),
        "options_chain_data_available": realism.get("options_chain_data_available"),
        "options_realism_summary": realism.get("options_realism_summary"),
    }


def _build_risk_desk(record: Dict[str, Any]) -> Dict[str, Any]:
    rp = record.get("risk_plan") or {}
    risk_status = record.get("risk_status") or "UNKNOWN"
    rr_q = rp.get("rr_quality") or record.get("rr_quality")
    inv_q = rp.get("invalidation_quality") or record.get("invalidation_quality")
    blockers = list(record.get("block_reasons") or [])
    summary = record.get("blocked_reason_summary") or _default_risk_summary(record, risk_status)

    return {
        "risk_score": None,
        "risk_label": risk_status,
        "rr_quality": rr_q,
        "invalidation_quality": inv_q,
        "risk_blockers": blockers,
        "risk_summary": summary,
    }


def _default_risk_summary(record: Dict[str, Any], risk_status: str) -> str:
    gate = "passed" if record.get("trade_allowed") else "failed"
    return (
        f"Risk desk: status {risk_status}; research risk gate {gate}. "
        "Review invalidation, R/R, and blockers before deciding."
    )
