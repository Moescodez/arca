"""
Phase V4D — Non-ML learning review (outcomes + calibration + suggestions).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]


def build_learning_review() -> Dict[str, Any]:
    from src.app.change_detection import detect_changes
    from src.learning.calibration_report import build_calibration_report
    from src.learning.outcome_tracker import build_outcome_summary
    from src.learning.rule_suggestions import build_rule_suggestions

    outcomes = build_outcome_summary()
    calibration = build_calibration_report()
    suggestions = build_rule_suggestions()
    changes = detect_changes()

    lessons: List[str] = list(outcomes.get("lessons") or [])
    for lesson, _ in calibration.get("common_lessons") or []:
        if lesson and lesson not in lessons:
            lessons.append(str(lesson))

    watch_next = []
    for ch in (changes.get("changes") or [])[:5]:
        if ch.get("direction") == "improved":
            watch_next.append(f"Monitor {ch.get('ticker')} — recent improvement")
        elif ch.get("direction") == "worsened":
            watch_next.append(f"Review {ch.get('ticker')} — evidence worsened")

    avoid_setups = []
    for fp in calibration.get("false_positives") or []:
        avoid_setups.append(f"Review classification history for {fp} — thesis did not hold")

    manual_checks = [
        "Refresh Quartr notes for catalyst-heavy watchlist names",
        "Re-run pattern-accuracy when backtest context is stale",
        "Use --fast for daily scans; full news only when catalyst matters",
    ]

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "outcomes_tracked": outcomes.get("total_tracked", 0),
        "lessons_learned": lessons[:10],
        "what_to_watch_next_week": watch_next or ["Run weekly scan and log outcomes for top watchlist names"],
        "setups_to_review_carefully": avoid_setups or ["None flagged from outcomes yet"],
        "manual_checks_that_mattered": manual_checks,
        "process_improvements": [s.get("suggestion") for s in suggestions.get("suggestions") or []][:6],
    }


def format_learning_review_console(review: Dict[str, Any]) -> str:
    lines = ["", "LEARNING REVIEW (manual research — no trade advice)", "=" * 50]
    lines.append(f"Outcomes tracked: {review.get('outcomes_tracked')}")
    lines.append("\nLessons:")
    for lesson in review.get("lessons_learned") or ["Log outcomes to build lessons."]:
        lines.append(f"  · {lesson}")
    lines.append("\nWatch next week:")
    for w in review.get("what_to_watch_next_week") or []:
        lines.append(f"  · {w}")
    lines.append("\nProcess improvements:")
    for p in review.get("process_improvements") or []:
        lines.append(f"  · {p}")
    return "\n".join(lines)


def write_learning_review_report() -> Dict[str, str]:
    review = build_learning_review()
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    reports = ROOT / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    md = reports / f"learning_review_{ts}.md"
    js = reports / f"learning_review_{ts}.json"
    md.write_text(format_learning_review_console(review), encoding="utf-8")
    js.write_text(json.dumps(review, indent=2, default=str), encoding="utf-8")
    return {"markdown_path": str(md), "json_path": str(js)}
