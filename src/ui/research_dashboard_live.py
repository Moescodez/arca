"""Live data banner + chart analytics payloads for /research dashboard."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def build_live_data_status(
    records: List[Dict[str, Any]],
    *,
    source_health: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    from src.utils.market_session import get_market_session

    session = get_market_session()
    total = len(records)
    ok = sum(1 for r in records if str(r.get("data_status") or "") in ("OK", "WARNING"))
    bad = sum(1 for r in records if str(r.get("data_status") or "") == "BAD_DATA")
    stale = max(0, total - ok - bad)

    if session.prefer_live_quotes and session.phase.value == "regular":
        feed_mode = "live"
        feed_label = "Live quotes · regular session"
        accuracy_label = "Real-time price sync active"
    elif session.prefer_live_quotes:
        feed_mode = "extended"
        feed_label = "Extended hours · live quotes when available"
        accuracy_label = "Extended session — verify spread vs last close"
    else:
        feed_mode = "close"
        feed_label = "Last official close (market closed)"
        accuracy_label = "Weekend/overnight — prices anchored to last session close"

    accuracy_pct = round(100.0 * ok / total, 1) if total else 0.0

    return {
        "feed_mode": feed_mode,
        "feed_label": feed_label,
        "accuracy_label": accuracy_label,
        "session_phase": session.phase.value,
        "session_label": session.label,
        "market_open": session.market_open,
        "prefer_live_quotes": session.prefer_live_quotes,
        "now_et": session.now_et.strftime("%Y-%m-%d %H:%M %Z"),
        "tickers_total": total,
        "price_data_ok": ok,
        "price_data_stale": stale,
        "price_data_bad": bad,
        "price_accuracy_pct": accuracy_pct,
        "source_health": (source_health or {}).get("overall_status") or "unknown",
        "updated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }


def build_chart_analytics(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Chart.js-friendly series derived from research board rows."""
    tickers: List[str] = []
    thesis_scores: List[float] = []
    completeness: List[float] = []
    tech_scores: List[float] = []
    fund_scores: List[float] = []
    cat_scores: List[float] = []
    grade_map = {"A": 90, "B": 75, "C": 55, "No Trade": 20}

    for r in rows:
        sym = str(r.get("ticker") or "")
        if not sym:
            continue
        tickers.append(sym)
        thesis_scores.append(float(r.get("thesis_score") or 0))
        completeness.append(float(r.get("evidence_completeness_score") or 0))
        tech_scores.append(float(grade_map.get(str(r.get("technical_grade") or ""), 40)))
        fund_scores.append(float(r.get("fundamentals_score") or 50))
        cat_scores.append(float(r.get("catalyst_score") or 50))

    grade_counts: Dict[str, int] = {}
    for r in rows:
        g = str(r.get("thesis_grade") or "unknown")
        grade_counts[g] = grade_counts.get(g, 0) + 1

    avg_completeness = round(sum(completeness) / len(completeness), 1) if completeness else 0
    avg_thesis = round(sum(thesis_scores) / len(thesis_scores), 1) if thesis_scores else 0

    return {
        "tickers": tickers,
        "thesis_scores": thesis_scores,
        "completeness_scores": completeness,
        "technical_scores": tech_scores,
        "fundamentals_scores": fund_scores,
        "catalyst_scores": cat_scores,
        "thesis_grade_counts": grade_counts,
        "avg_completeness": avg_completeness,
        "avg_thesis": avg_thesis,
    }


def build_ai_insights(rows: List[Dict[str, Any]], readiness: Dict[str, Any]) -> List[Dict[str, str]]:
    """Short contextual hints — research assistant tone, not trade advice."""
    insights: List[Dict[str, str]] = []

    label = str(readiness.get("readiness_label") or "")
    if label:
        insights.append(
            {
                "type": "system",
                "text": f"System readiness is {label}. This reflects data coverage and gate health — not a buy/sell signal.",
            }
        )

    for r in rows[:6]:
        sym = str(r.get("ticker") or "")
        grade = str(r.get("thesis_grade") or "")
        tech = str(r.get("technical_grade") or "")
        ev = str(r.get("evidence_completeness_label") or "")
        if grade == "High Conviction":
            insights.append(
                {
                    "type": "ticker",
                    "ticker": sym,
                    "text": f"{sym}: Swing thesis aligns across desks — still research-only until Top 5 gates pass.",
                }
            )
        elif grade == "Mixed / Research":
            insights.append(
                {
                    "type": "ticker",
                    "ticker": sym,
                    "text": f"{sym}: Partial alignment ({tech} technical). Check gaps in evidence panel before promoting.",
                }
            )
        if ev in ("Partial", "Failed"):
            insights.append(
                {
                    "type": "ticker",
                    "ticker": sym,
                    "text": f"{sym}: Evidence marked {ev} — missing inputs may cap classification.",
                }
            )

    if not insights:
        insights.append(
            {
                "type": "system",
                "text": "Run scan-universe then export-research-board to populate analytics.",
            }
        )
    return insights[:8]
