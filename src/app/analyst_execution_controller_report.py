"""
EXEC1F — Analyst execution controller verification report.
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def _run_cmd(cmd: List[str], *, timeout: int = 300) -> Dict[str, Any]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {
            "command": " ".join(cmd),
            "exit_code": proc.returncode,
            "stdout": proc.stdout[-4000:] if proc.stdout else "",
            "stderr": proc.stderr[-2000:] if proc.stderr else "",
        }
    except Exception as exc:
        return {"command": " ".join(cmd), "exit_code": -1, "error": str(exc)}


def build_controller_report(*, run_commands: bool = True) -> Dict[str, Any]:
    from src.analyst.analyst_execution_audit import run_analyst_execution_audit
    from src.reports.source_handles import build_source_handles, redact_secrets

    payload: Dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "phase": "EXEC1",
        "limitations": [
            "Notion API cannot create database views — add Analyst Audit Warnings manually.",
            "Per-ticker dossier pages require NOTION_API_KEY and dashboard parent access.",
            "Analyst audit reads research_board_full JSON — export after each scan.",
            "No broker execution, TV scraping, or Quartr scraping in this phase.",
        ],
        "daily_commands": [
            "python3 main.py run-research-pipeline --tickers AMD NVDA PLTR UNH COIN TSLA --fast",
            "python3 main.py analyst-audit --latest",
            "python3 main.py source-handles --latest",
            "python3 main.py sync-research-board --latest --dry-run --dedupe-ticker",
            "python3 main.py sync-ticker-research-pages --latest --dry-run --limit 3",
            "python3 main.py run-research-pipeline --tickers AMD NVDA PLTR --fast --sync-notion",
        ],
    }

    audit = run_analyst_execution_audit()
    payload["analyst_audit"] = audit.to_dict()
    payload["source_handles"] = build_source_handles()

    if run_commands:
        payload["verification_runs"] = {
            "pytest": _run_cmd(
                [
                    "python3",
                    "-m",
                    "pytest",
                    "tests/test_notion_sync_schema.py",
                    "tests/test_notion_research_board_sync.py",
                    "tests/test_notion_pipeline_audit.py",
                    "tests/test_notion_ticker_research_pages.py",
                    "tests/test_analyst_execution_audit.py",
                    "tests/test_run_research_pipeline.py",
                    "tests/test_source_handles.py",
                    "tests/test_phase_l2_analyst_reports.py",
                    "tests/test_phase_l3_research_board.py",
                    "tests/test_phase_l4_research_board_export.py",
                    "tests/test_weekly_research_brief.py",
                    "-q",
                ],
                timeout=120,
            ),
            "system_check": _run_cmd(["python3", "main.py", "system-check", "--quick"]),
            "pipeline_dry_run": _run_cmd(
                [
                    "python3",
                    "main.py",
                    "run-research-pipeline",
                    "--tickers",
                    "AMD",
                    "NVDA",
                    "PLTR",
                    "--fast",
                    "--dry-run",
                ],
                timeout=600,
            ),
            "sync_board_dry_run": _run_cmd(
                [
                    "python3",
                    "main.py",
                    "sync-research-board",
                    "--latest",
                    "--dry-run",
                    "--dedupe-ticker",
                    "--limit",
                    "1",
                ],
            ),
            "sync_pages_dry_run": _run_cmd(
                [
                    "python3",
                    "main.py",
                    "sync-ticker-research-pages",
                    "--latest",
                    "--dry-run",
                    "--limit",
                    "1",
                ],
            ),
        }

    payload["pipeline_status"] = audit.analyst_pipeline_status
    payload["notion_sync_status"] = "configured — use sync-research-board with --dry-run first"
    payload["ticker_pages_status"] = "ready — sync-ticker-research-pages --latest --dry-run"

    return json.loads(redact_secrets(json.dumps(payload)))


def write_controller_report(*, run_commands: bool = True) -> tuple[str, str, Dict[str, Any]]:
    payload = build_controller_report(run_commands=run_commands)
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"analyst_execution_controller_report_{ts}.json"
    md_path = REPORTS / f"analyst_execution_controller_report_{ts}.md"

    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    lines = [
        "# Analyst Execution Controller Report (EXEC1)",
        "",
        f"**Generated:** {payload['generated_at']}",
        f"**Pipeline status:** {payload.get('pipeline_status')}",
        f"**Analyst audit:** {payload.get('analyst_audit', {}).get('analyst_pipeline_status')}",
        "",
        "## Daily commands",
        "",
    ]
    for cmd in payload.get("daily_commands") or []:
        lines.append(f"```bash\n{cmd}\n```")
    lines.extend(["", "## Source handles", ""])
    for handle, path in (payload.get("source_handles", {}).get("handles") or {}).items():
        lines.append(f"- {handle}: `{path or 'missing'}`")
    lines.extend(["", "## Limitations", ""])
    for item in payload.get("limitations") or []:
        lines.append(f"- {item}")
    if payload.get("verification_runs"):
        lines.extend(["", "## Verification runs", ""])
        for name, run in payload["verification_runs"].items():
            lines.append(f"- **{name}**: exit {run.get('exit_code')}")

    md_path.write_text("\n".join(lines), encoding="utf-8")
    return str(md_path), str(json_path), payload
