"""
DASHBOARD-POLISH1 — Command center polish helpers and build report.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

REPORTS = Path(__file__).resolve().parents[2] / "reports"


def run_dashboard_polish_check() -> Dict[str, Any]:
    from src.app.research_dashboard import build_research_board_payload

    payload = build_research_board_payload()
    checks: List[Dict[str, Any]] = []

    def _check(name: str, ok: bool, fix: str = "") -> None:
        checks.append({"panel": name, "ok": ok, "fix_command": fix})

    _check("top5_candidates", bool(payload.get("top5_candidates") is not None), "python main.py full-cycle-run --safe --fast")
    _check("manual_review_queue", "manual_review_queue" in payload, "python main.py scan-universe custom")
    _check("ai_evaluation_board", bool(payload.get("ai_evaluation_board")), "python main.py ai-research-batch --rules-only")
    _check("blocked_candidates", "blocked_candidates" in payload, "python main.py blocker-report --latest")
    _check("research_journal", bool(payload.get("research_journal")), "python main.py journal-add --ticker PLTR --from-latest")
    _check("system_status_brief", bool(payload.get("system_status_brief")), "python main.py system-status-report")

    failed = [c for c in checks if not c["ok"]]
    status = "PASS" if not failed else "WARNING"

    result = {
        "title": "Dashboard Polish Check",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "pipeline_status": status,
        "checks": checks,
        "top5_count": len(payload.get("top5_candidates") or []),
        "manual_review_count": len(payload.get("manual_review_queue") or []),
        "ai_evaluated_count": (payload.get("ai_evaluation_board") or {}).get("evaluated_count", 0),
    }
    result["report_paths"] = write_dashboard_polish_build_report(result, payload)
    return result


def write_dashboard_polish_build_report(
    check_result: Optional[Dict[str, Any]] = None,
    board_payload: Optional[Dict[str, Any]] = None,
    *,
    test_summary: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    payload = {
        "phase": "DASHBOARD-POLISH1",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "check_result": check_result,
        "top5_count": len((board_payload or {}).get("top5_candidates") or []),
        "tests": test_summary or {},
        "files_changed": ["src/app/research_dashboard.py", "src/app/dashboard_polish.py", "tests/test_dashboard_polish.py"],
        "known_limitations": [
            "Top 5 list empty when defensive gates block all candidates — by design.",
            "Report artifact paths are local filesystem references, not downloadable URLs.",
        ],
        "next_recommended_phase": "PR-READY1",
    }
    json_path = REPORTS / f"dashboard_polish1_build_report_{ts}.json"
    md_path = REPORTS / f"dashboard_polish1_build_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(
        f"# DASHBOARD-POLISH1 Build Report\n\nGenerated: {payload['generated_at']}\n\n"
        f"Top 5 on board: {payload['top5_count']}\n",
        encoding="utf-8",
    )
    return {"json": str(json_path), "markdown": str(md_path)}
