"""
Manual decision review journal — tracks user research decisions (not execution).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
LOG_DIR = ROOT / "logs" / "decision_reviews"
REPORTS = ROOT / "reports"

VALID_STATUSES = (
    "watched",
    "ignored",
    "researched",
    "paper-tested",
    "rejected",
    "needs-follow-up",
    "archived",
)


def log_decision_review(
    ticker: str,
    status: str,
    note: str,
    *,
    original_classification: Optional[str] = None,
    follow_up_date: Optional[str] = None,
) -> str:
    if status not in VALID_STATUSES:
        status = "researched"
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    sym = ticker.upper().strip()
    ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    entry = {
        "ticker": sym,
        "date": ts[:10],
        "logged_at": ts,
        "original_classification": original_classification,
        "user_status": status,
        "user_reason": note,
        "manual_notes": note,
        "follow_up_date": follow_up_date,
        "outcome_link": None,
        "lesson": None,
    }
    path = LOG_DIR / f"{sym}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(entry, indent=2), encoding="utf-8")
    return str(path)


def build_decision_summary() -> Dict[str, Any]:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    entries: List[Dict[str, Any]] = []
    for p in sorted(LOG_DIR.glob("*.json")):
        try:
            entries.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            continue
    by_status: Dict[str, int] = {}
    for e in entries:
        st = e.get("user_status") or "unknown"
        by_status[st] = by_status.get(st, 0) + 1
    return {
        "total": len(entries),
        "by_status": by_status,
        "recent": entries[-20:],
        "disclaimer": "Manual research decisions only — not trade execution log.",
    }


def write_decision_summary_report() -> Dict[str, str]:
    payload = build_decision_summary()
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"decision_summary_{ts}.json"
    md_path = REPORTS / f"decision_summary_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = ["# Decision Summary", f"Total: {payload.get('total')}", ""]
    for st, n in (payload.get("by_status") or {}).items():
        lines.append(f"- {st}: {n}")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def format_decision_summary_console(payload: Dict[str, Any]) -> str:
    lines = ["", "DECISION SUMMARY", f"Total reviews: {payload.get('total')}"]
    for st, n in (payload.get("by_status") or {}).items():
        lines.append(f"  · {st}: {n}")
    return "\n".join(lines)
