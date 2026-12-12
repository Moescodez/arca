"""
Phase I — Learning loop V1: manual outcome logging (no ML, no trade advice).
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
OUTCOMES_DIR = ROOT / "logs" / "outcomes"


def _ensure_dir() -> Path:
    OUTCOMES_DIR.mkdir(parents=True, exist_ok=True)
    return OUTCOMES_DIR


def _latest_watchlist_records() -> List[Dict[str, Any]]:
    from src.opportunity.research_board_export import find_latest_watchlist_path, load_records_from_watchlist

    path = find_latest_watchlist_path()
    if not path:
        return []
    return load_records_from_watchlist(path)


def log_outcome(
    *,
    ticker: str,
    what_happened: str,
    notes: str = "",
    price_change_after: Optional[str] = None,
    did_thesis_improve: Optional[str] = None,
    did_risk_gate_improve: Optional[str] = None,
    lesson: str = "",
    source_record: Optional[Dict[str, Any]] = None,
) -> str:
    """Append one outcome record; returns path to log file."""
    _ensure_dir()
    rec = source_record or {}
    if not rec:
        for row in _latest_watchlist_records():
            if str(row.get("ticker", "")).upper() == ticker.upper():
                rec = row
                break
    entry = {
        "logged_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "ticker": ticker.upper(),
        "original_date": rec.get("generated_at") or rec.get("scan_date"),
        "research_classification": rec.get("research_classification") or rec.get("opportunity_tier"),
        "analyst_consensus": rec.get("analyst_consensus"),
        "what_happened": what_happened,
        "price_change_after": price_change_after,
        "did_thesis_improve": did_thesis_improve,
        "did_risk_gate_improve": did_risk_gate_improve,
        "notes": notes,
        "lesson": lesson,
    }
    path = OUTCOMES_DIR / f"outcome_{ticker.upper()}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(entry, indent=2), encoding="utf-8")
    return str(path)


def create_followup_skeleton() -> List[str]:
    """Create skeleton outcome files from latest watchlist for manual follow-up."""
    paths: List[str] = []
    for rec in _latest_watchlist_records()[:10]:
        ticker = rec.get("ticker")
        if not ticker:
            continue
        p = log_outcome(
            ticker=str(ticker),
            what_happened="PENDING — fill in after manual review",
            notes="Auto-generated skeleton from latest watchlist",
            source_record=rec,
        )
        paths.append(p)
    return paths


def build_outcome_summary() -> Dict[str, Any]:
    _ensure_dir()
    files = sorted(OUTCOMES_DIR.glob("outcome_*.json"))
    entries: List[Dict[str, Any]] = []
    for f in files:
        try:
            entries.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            continue

    classifications = Counter(e.get("research_classification") for e in entries if e.get("research_classification"))
    lessons = [e.get("lesson") for e in entries if e.get("lesson") and "PENDING" not in str(e.get("lesson"))]
    failures = [e.get("notes") for e in entries if e.get("did_thesis_improve") == "no"]
    successes = [e.get("notes") for e in entries if e.get("did_thesis_improve") == "yes"]

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "total_tracked": len(entries),
        "by_classification": dict(classifications),
        "common_failure_reasons": failures[:5],
        "common_success_reasons": successes[:5],
        "lessons": lessons[:8],
        "outcome_files": [str(f) for f in files[-10:]],
    }


def format_outcome_summary_console(summary: Dict[str, Any]) -> str:
    lines = [
        "",
        "OUTCOME SUMMARY (manual research tracking)",
        f"Total tracked: {summary.get('total_tracked', 0)}",
    ]
    if summary.get("by_classification"):
        lines.append("By classification:")
        for k, v in summary["by_classification"].items():
            lines.append(f"  · {k}: {v}")
    if summary.get("lessons"):
        lines.append("Recent lessons:")
        for lesson in summary["lessons"][:5]:
            lines.append(f"  · {lesson}")
    if not summary.get("total_tracked"):
        lines.append("No outcomes logged yet — use: python3 main.py log-outcome TICKER \"what happened\"")
    return "\n".join(lines)
