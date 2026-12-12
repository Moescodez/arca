"""
Phase P2 — PLTR driver universe ecosystem context summary (research only).

Uses existing scan record catalyst blueprint scores — does not change PLTR or driver scoring.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from configs.opportunity_universes import PLTR_DRIVER_GROUPS

STRONG_THRESHOLD = 70.0
MIXED_THRESHOLD = 55.0

GROUP_KEY_TO_FIELD = {
    "cloud_infrastructure": "cloud_infrastructure_strength",
    "implementation_consulting": "implementation_partner_strength",
    "defense_government_ai": "defense_government_ai_strength",
    "commercial_healthcare": "healthcare_expansion_strength",
}


def _context_score(record: Dict[str, Any]) -> Optional[float]:
    score = record.get("catalyst_composite_score")
    if score is None:
        reports = record.get("analyst_reports") or {}
        cat = reports.get("catalyst_quartr") or {}
        score = cat.get("catalyst_score")
    if score is None:
        return None
    try:
        return float(score)
    except (TypeError, ValueError):
        return None


def _strength_label(avg: Optional[float]) -> str:
    if avg is None:
        return "Missing Data"
    if avg >= STRONG_THRESHOLD:
        return "Strong"
    if avg >= MIXED_THRESHOLD:
        return "Mixed"
    return "Weak"


def build_pltr_driver_summary(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Summarize pltr_drivers scan for PLTR ecosystem context."""
    by_ticker = {str(r.get("ticker", "")).upper(): r for r in records if r.get("ticker")}
    group_details: List[Dict[str, Any]] = []
    scored_groups: List[Tuple[str, str, float, str]] = []

    for group in PLTR_DRIVER_GROUPS:
        key = str(group["key"])
        label = str(group["label"])
        tickers = [str(t).upper() for t in group["tickers"]]
        scores: List[float] = []
        for ticker in tickers:
            rec = by_ticker.get(ticker)
            if rec:
                s = _context_score(rec)
                if s is not None:
                    scores.append(s)
        avg = round(sum(scores) / len(scores), 2) if scores else None
        strength = _strength_label(avg)
        group_details.append(
            {
                "group_key": key,
                "group_label": label,
                "strength_label": strength,
                "average_context_score": avg,
                "tickers_scored": len(scores),
                "tickers_total": len(tickers),
            }
        )
        if avg is not None:
            scored_groups.append((key, label, avg, strength))

    if not scored_groups:
        overall = "Missing Data"
        strongest = "N/A"
        weakest = "N/A"
    else:
        avg_all = sum(g[2] for g in scored_groups) / len(scored_groups)
        overall = _strength_label(round(avg_all, 2))
        strongest = max(scored_groups, key=lambda x: x[2])[1]
        weakest = min(scored_groups, key=lambda x: x[2])[1]

    summary = (
        f"PLTR ecosystem context appears {overall}. "
        f"Strongest driver group: {strongest}. Weakest driver group: {weakest}. "
        "Research context only — not a buy/sell signal for PLTR."
    )

    payload: Dict[str, Any] = {
        "overall_pltr_driver_strength": overall,
        "driver_strength_summary": summary,
        "strongest_driver_group": strongest,
        "weakest_driver_group": weakest,
        "group_details": group_details,
    }
    for detail in group_details:
        field = GROUP_KEY_TO_FIELD.get(detail["group_key"])
        if field:
            payload[field] = detail["strength_label"]
    return payload


def format_pltr_driver_console(summary: Dict[str, Any]) -> str:
    lines = [
        "",
        "=" * 60,
        "PLTR DRIVER ECOSYSTEM CONTEXT (research only)",
        "=" * 60,
        summary.get("driver_strength_summary", ""),
    ]
    for detail in summary.get("group_details") or []:
        avg = detail.get("average_context_score")
        avg_txt = f"{avg:.0f}" if avg is not None else "N/A"
        lines.append(
            f"   · {detail.get('group_label')}: {detail.get('strength_label')} "
            f"(context avg {avg_txt}, {detail.get('tickers_scored')}/{detail.get('tickers_total')} tickers)"
        )
    lines.append("=" * 60)
    return "\n".join(lines)


def pltr_driver_summary_excel_rows(summary: Dict[str, Any]) -> List[List[Any]]:
    """Rows for PLTR Driver Summary sheet (header + groups + overall)."""
    rows: List[List[Any]] = [
        ["section", "label", "strength", "avg_context_score", "tickers_scored", "tickers_total"],
    ]
    for detail in summary.get("group_details") or []:
        rows.append(
            [
                detail.get("group_key"),
                detail.get("group_label"),
                detail.get("strength_label"),
                detail.get("average_context_score"),
                detail.get("tickers_scored"),
                detail.get("tickers_total"),
            ]
        )
    rows.append(
        [
            "overall",
            "PLTR ecosystem",
            summary.get("overall_pltr_driver_strength"),
            "",
            "",
            "",
        ]
    )
    rows.append(["summary_text", summary.get("driver_strength_summary", ""), "", "", "", ""])
    return rows
