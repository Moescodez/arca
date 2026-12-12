"""
final-release-report — Professional Research Lab Release freeze document.
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
RELEASE_NAME = "Professional Research Lab Release"


def _latest(pattern: str) -> str | None:
    if not REPORTS.exists():
        return None
    files = sorted(REPORTS.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    return str(files[0]) if files else None


def _pytest_result() -> str:
    try:
        proc = subprocess.run(
            ["python3", "-m", "pytest", "tests/", "-q", "--tb=no"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=300,
        )
        line = (proc.stdout or "").strip().split("\n")[-1]
        return line if proc.returncode == 0 else f"FAIL: {line}"
    except Exception as exc:
        return f"UNKNOWN: {exc}"


def build_final_release_report() -> Dict[str, Any]:
    from src.app.cli_help import CATEGORIES
    from src.app.project_status import build_project_status_snapshot
    from src.app.doctor import run_doctor
    from src.integrations.notion_sync_status import build_notion_status
    from src.data_fetchers.ohlcv_cache import list_cache_status
    from src.backtest.validation_lab.validation_summary import build_validation_summary

    snap = build_project_status_snapshot()
    doctor = run_doctor()
    validation = build_validation_summary()
    notion = build_notion_status()
    cache = list_cache_status()

    commands = [cmd[0] for _, cmds in CATEGORIES for cmd in cmds]

    return {
        "release_name": RELEASE_NAME,
        "generated_at": datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "system_status": snap,
        "doctor_status": doctor.get("overall_status"),
        "tests_result": _pytest_result(),
        "commands_available": commands,
        "daily_workflow": [
            "python3 main.py daily --tickers AMD NVDA PLTR UNH COIN TSLA",
            "python3 main.py export-research-board --latest",
            "python3 main.py research-session --latest",
        ],
        "research_workflow": [
            "python3 main.py deep-dive TICKER",
            "python3 main.py pltr-context",
            "python3 main.py what-changed",
        ],
        "validation_workflow": [
            "python3 main.py cache-ohlcv --tickers ... --period 2y",
            "python3 main.py backtest-research-board --tickers ... --period 1y --fast --no-news",
            "python3 main.py walk-forward-validate --tickers ... --period 1y --fast",
            "python3 main.py validation-summary",
            "python3 main.py validation-lab-report",
        ],
        "notion_workflow": [
            "python3 main.py notion-status",
            "python3 main.py sync-research-board --latest --dry-run --dedupe-ticker --limit 1",
        ],
        "outcome_workflow": [
            "python3 main.py log-outcome TICKER \"note\"",
            "python3 main.py calibration-report",
            "python3 main.py learning-review",
        ],
        "latest_paths": {
            "research_board_csv": snap.get("latest_research_board_csv"),
            "watchlist": snap.get("latest_watchlist"),
            "validation_lab_report": _latest("professional_validation_lab_report_*.md"),
            "research_board_backtest": _latest("research_board_backtest_*.json"),
        },
        "notion_status": notion,
        "cache_status": cache,
        "validation_summary": validation,
        "known_limitations": [
            "Yahoo OHLCV may fail intermittently — use cache-ohlcv first",
            "Notion sync is manual only — never auto-sync after scan",
            "Validation requires ≥30 samples before robust labels",
            "Rule changes require human approval — no auto-apply",
        ],
        "intentionally_not_built": [
            "Live trading / broker automation",
            "Robinhood connection",
            "TradingView scraping",
            "Quartr API",
            "ML training by default",
        ],
        "requires_manual_review": [
            "All Research Board classifications",
            "Options chain checklist",
            "Risk gate outcomes",
            "Edge discovery candidates",
        ],
        "requires_human_approval": [
            "improve-research-rules suggestions",
            "apply-approved-rule-suggestions (dry-run first)",
            "Any scoring weight changes",
        ],
        "safe_operating_procedure": [
            "python3 main.py doctor",
            "python3 main.py daily --no-notion",
            "Review CSV/JSON exports manually",
            "Log outcomes after manual decisions",
        ],
        "emergency_recovery": [
            "python3 main.py system-check --quick",
            "python3 main.py doctor",
            "python3 main.py project-status",
            "python3 main.py fix-plan",
        ],
        "next_30_day_plan": [
            "Use daily workflow for 30 days without rule changes",
            "Log outcomes for every manual research decision",
            "Run weekly: validation-summary + walk-forward-validate",
            "Approve rule suggestions only after n≥30 evidence",
        ],
        "disclaimer": "Research-only system — not profitability claims.",
    }


def write_final_release_report() -> Dict[str, str]:
    payload = build_final_release_report()
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"final_release_report_{ts}.json"
    md_path = REPORTS / f"final_release_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        f"# {RELEASE_NAME}",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**Doctor:** {payload.get('doctor_status')}",
        f"**Tests:** {payload.get('tests_result')}",
        "",
        "## Daily workflow",
        "",
    ]
    for cmd in payload.get("daily_workflow") or []:
        lines.append(f"- `{cmd}`")
    lines.extend(["", "## Known limitations", ""])
    for item in payload.get("known_limitations") or []:
        lines.append(f"- {item}")
    lines.extend(["", "## Requires human approval", ""])
    for item in payload.get("requires_human_approval") or []:
        lines.append(f"- {item}")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
