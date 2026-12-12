"""
Phase V4A — Calibration report from outcome logs (no scoring changes).
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]


def _load_outcomes() -> List[Dict[str, Any]]:
    out_dir = ROOT / "logs" / "outcomes"
    if not out_dir.exists():
        return []
    entries = []
    for f in sorted(out_dir.glob("outcome_*.json")):
        try:
            entries.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            continue
    return entries


def build_calibration_report() -> Dict[str, Any]:
    outcomes = _load_outcomes()
    if not outcomes:
        return {
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "total_outcomes": 0,
            "message": "No outcome logs yet — use log-outcome after manual review.",
            "useful_classifications": [],
            "too_strict_labels": [],
            "too_loose_labels": [],
            "false_positives": [],
            "false_negatives": [],
            "desk_helpfulness": {},
        }

    by_class: Dict[str, List[Dict]] = defaultdict(list)
    for o in outcomes:
        rc = o.get("research_classification") or "unknown"
        by_class[rc].append(o)

    useful = []
    too_strict = []
    too_loose = []
    false_pos = []
    false_neg = []

    for rc, rows in by_class.items():
        improved = sum(1 for r in rows if r.get("did_thesis_improve") == "yes")
        worsened = sum(1 for r in rows if r.get("did_thesis_improve") == "no")
        if improved > worsened and improved >= 2:
            useful.append({"classification": rc, "improved": improved, "worsened": worsened})
        if worsened > improved and "Watchlist" in str(rc):
            too_strict.append({"classification": rc, "notes": "Watchlist labels with poor follow-through"})
        if improved > worsened and "Avoid" in str(rc):
            too_loose.append({"classification": rc, "notes": "Avoid labels where thesis still improved"})
        for r in rows:
            if r.get("did_thesis_improve") == "no" and "Trade-Ready" in str(rc):
                false_pos.append(r.get("ticker"))
            if r.get("did_thesis_improve") == "yes" and "Avoid" in str(rc):
                false_neg.append(r.get("ticker"))

    lessons = Counter(o.get("lesson") for o in outcomes if o.get("lesson") and "PENDING" not in str(o.get("lesson")))

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "total_outcomes": len(outcomes),
        "by_classification": {k: len(v) for k, v in by_class.items()},
        "useful_classifications": useful,
        "too_strict_labels": too_strict,
        "too_loose_labels": too_loose,
        "false_positives": false_pos[:10],
        "false_negatives": false_neg[:10],
        "common_lessons": lessons.most_common(5),
        "desk_helpfulness": {
            "note": "Desk helpfulness inferred from outcome lessons — manual review recommended.",
            "fundamentals_mentioned": sum(1 for o in outcomes if "fundamental" in str(o.get("lesson", "")).lower()),
            "catalyst_mentioned": sum(1 for o in outcomes if "catalyst" in str(o.get("lesson", "")).lower()),
            "risk_mentioned": sum(1 for o in outcomes if "risk" in str(o.get("lesson", "")).lower()),
        },
    }


def format_calibration_console(report: Dict[str, Any]) -> str:
    lines = ["", "CALIBRATION REPORT (research only)", "=" * 50]
    if report.get("message"):
        lines.append(report["message"])
        return "\n".join(lines)
    lines.append(f"Outcomes tracked: {report.get('total_outcomes')}")
    if report.get("useful_classifications"):
        lines.append("Useful classifications:")
        for u in report["useful_classifications"]:
            lines.append(f"  · {u.get('classification')}: +{u.get('improved')} / -{u.get('worsened')}")
    if report.get("too_strict_labels"):
        lines.append("Possibly too strict:")
        for t in report["too_strict_labels"]:
            lines.append(f"  · {t.get('classification')}")
    if report.get("common_lessons"):
        lines.append("Common lessons:")
        for lesson, count in report["common_lessons"]:
            lines.append(f"  · ({count}) {lesson}")
    return "\n".join(lines)


def write_calibration_report() -> Dict[str, str]:
    report = build_calibration_report()
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    reports = ROOT / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    md = reports / f"calibration_report_{ts}.md"
    js = reports / f"calibration_report_{ts}.json"
    md.write_text(format_calibration_console(report) + "\n", encoding="utf-8")
    js.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    return {"markdown_path": str(md), "json_path": str(js)}
