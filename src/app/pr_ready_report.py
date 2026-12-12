"""
PR-READY1 — Build report for pull request readiness.
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

REPORTS = Path(__file__).resolve().parents[2] / "reports"
ROOT = REPORTS.parent


def _git_files_changed_vs_main() -> List[str]:
    try:
        out = subprocess.check_output(
            ["git", "diff", "--name-only", "main...HEAD"],
            cwd=str(ROOT),
            text=True,
        )
        return [ln.strip() for ln in out.splitlines() if ln.strip()]
    except Exception:
        return []


def run_pr_ready_report(*, test_count: int = 0) -> Dict[str, Any]:
    docs = [
        ROOT / "README.md",
        ROOT / "CHANGELOG.md",
        ROOT / "docs" / "demo_workflow.md",
        ROOT / "docs" / "ai_research_evaluator.md",
    ]
    payload = {
        "title": "PR-READY1 Build Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "branch": "cursor/datafill2-coverage-hardening",
        "base_branch": "main",
        "docs_present": {str(p.relative_to(ROOT)): p.exists() for p in docs},
        "files_changed_vs_main": _git_files_changed_vs_main()[:80],
        "files_changed_count": len(_git_files_changed_vs_main()),
        "primary_commands": [
            "python main.py system-status-report",
            "python main.py full-cycle-run --tickers PLTR AMD NVDA --safe --fast",
            "python main.py company-research-ai-run --ticker PLTR --safe",
            "python main.py journal-add --ticker PLTR --from-ai-evaluation",
            "python main.py server",
        ],
        "dashboard_routes": [
            "/research",
            "/research/journal",
            "/research/{ticker}",
            "/research/company/{ticker}",
        ],
        "tests_passed": test_count,
        "research_only": True,
        "known_limitations": [
            "Top 5 may remain empty when defensive gates block all names.",
            "LLM AI review optional — rules-only default.",
            "Options chain is expiration-list only unless manual contract review.",
        ],
        "next_steps": [
            "Open PR: cursor/datafill2-coverage-hardening → main",
            "Set SEC_EDGAR_USER_AGENT in .env for SEC filings",
            "RISKPLAN1 deep structure levels for watch-bias names",
        ],
    }
    paths = write_pr_ready_report(payload)
    payload["report_paths"] = paths
    return payload


def write_pr_ready_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"pr_ready1_build_report_{ts}.json"
    md_path = REPORTS / f"pr_ready1_build_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [
        f"# PR-READY1 Build Report — {payload.get('generated_at')}",
        "",
        f"**Branch:** `{payload.get('branch')}` → `{payload.get('base_branch')}`",
        f"**Files changed:** {payload.get('files_changed_count')}",
        "",
        "## Docs",
        "",
    ]
    for doc, ok in (payload.get("docs_present") or {}).items():
        lines.append(f"- {'✅' if ok else '❌'} `{doc}`")
    lines.extend(["", "## Demo workflow", ""])
    for cmd in payload.get("primary_commands") or []:
        lines.append(f"```bash\n{cmd}\n```")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
