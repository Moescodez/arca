"""
Phase V4C — ML readiness audit only (no training, no default ML enable).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]


def build_ml_readiness_audit() -> Dict[str, Any]:
    from src.config.settings import ENABLE_ML_SCAN
    from src.learning.outcome_tracker import build_outcome_summary

    outcomes = build_outcome_summary()
    out_dir = ROOT / "logs" / "outcomes"
    outcome_count = outcomes.get("total_tracked", 0)

    watchlist_count = 0
    outputs = ROOT / "outputs"
    if outputs.exists():
        watchlist_count = len(list(outputs.glob("opportunity_watchlist_*.json")))

    premature = outcome_count < 50 or watchlist_count < 10

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "ml_scan_enabled": ENABLE_ML_SCAN,
        "ml_training_performed": False,
        "data_available": {
            "outcome_logs": outcome_count,
            "watchlist_sessions": watchlist_count,
            "analyst_desk_fields": True,
            "confidence_scores": True,
            "backtest_context": True,
        },
        "potential_features": [
            "fundamentals_confidence_score",
            "technical_confidence_score",
            "catalyst_confidence_score",
            "historical_dependability_label",
            "risk_status",
            "setup_label",
        ],
        "label_sources": [
            "research_classification",
            "outcome did_thesis_improve",
            "manual outcome lessons",
        ],
        "risks": [
            "Small outcome sample can overfit",
            "Missing Quartr/news data reduces feature quality",
            "ML must not override manual research classification",
            "No broker labels available — outcomes are manual only",
        ],
        "ml_premature": premature,
        "recommendation": (
            "ML is premature — accumulate 50+ outcome logs and stable watchlist history first."
            if premature
            else "Enough data to consider optional ML research audit — still no auto-training."
        ),
    }


def format_ml_readiness_console(report: Dict[str, Any]) -> str:
    lines = [
        "",
        "ML READINESS AUDIT (no training, no auto-enable)",
        "=" * 50,
        f"ENABLE_ML_SCAN: {report.get('ml_scan_enabled')}",
        f"Outcome logs: {report.get('data_available', {}).get('outcome_logs')}",
        f"Watchlist sessions: {report.get('data_available', {}).get('watchlist_sessions')}",
        f"Premature: {report.get('ml_premature')}",
        "",
        f"Recommendation: {report.get('recommendation')}",
        "",
        "Risks:",
    ]
    for r in report.get("risks") or []:
        lines.append(f"  · {r}")
    return "\n".join(lines)


def write_ml_readiness_report() -> Dict[str, str]:
    report = build_ml_readiness_audit()
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    reports = ROOT / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    md = reports / f"ml_readiness_{ts}.md"
    js = reports / f"ml_readiness_{ts}.json"
    md.write_text(format_ml_readiness_console(report), encoding="utf-8")
    js.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    return {"markdown_path": str(md), "json_path": str(js)}
