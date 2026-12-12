"""
Phase V4B — Rule adjustment recommendations (suggestions only, no auto-mutation).
"""

from __future__ import annotations

from typing import Any, Dict, List

from src.learning.calibration_report import build_calibration_report


def build_rule_suggestions() -> Dict[str, Any]:
    cal = build_calibration_report()
    suggestions: List[Dict[str, str]] = []

    if cal.get("total_outcomes", 0) == 0:
        return {
            "message": "Log outcomes first with log-outcome to generate suggestions.",
            "suggestions": [
                {
                    "area": "outcomes",
                    "suggestion": "Track 10+ manual outcomes before calibrating labels.",
                }
            ],
        }

    for item in cal.get("too_strict_labels") or []:
        suggestions.append(
            {
                "area": "classification",
                "suggestion": f"Review whether '{item.get('classification')}' is too strict — consider watchlist wording.",
            }
        )
    for item in cal.get("too_loose_labels") or []:
        suggestions.append(
            {
                "area": "classification",
                "suggestion": f"Review whether '{item.get('classification')}' is too loose — strengthen avoid criteria.",
            }
        )
    if cal.get("false_positives"):
        suggestions.append(
            {
                "area": "risk_gate",
                "suggestion": "Trade-ready false positives detected — review risk gate and R/R thresholds manually.",
            }
        )

    suggestions.append(
        {
            "area": "data_gaps",
            "suggestion": "Ensure Quartr notes and backtest context are fresh before trusting catalyst confidence.",
        }
    )
    suggestions.append(
        {
            "area": "backtest",
            "suggestion": "Run pattern-accuracy when backtest_stale_warning appears on watchlist records.",
        }
    )
    suggestions.append(
        {
            "area": "manual_review",
            "suggestion": "No automatic rule changes — all suggestions require human review.",
        }
    )

    return {
        "generated_at": cal.get("generated_at"),
        "suggestions": suggestions,
        "calibration_summary": {
            "total_outcomes": cal.get("total_outcomes"),
            "useful_count": len(cal.get("useful_classifications") or []),
        },
    }


def format_rule_suggestions_console(payload: Dict[str, Any]) -> str:
    lines = ["", "RULE SUGGESTIONS (manual review only — no auto-changes)", "=" * 50]
    if payload.get("message"):
        lines.append(payload["message"])
    for s in payload.get("suggestions") or []:
        lines.append(f"  · [{s.get('area')}] {s.get('suggestion')}")
    return "\n".join(lines)
