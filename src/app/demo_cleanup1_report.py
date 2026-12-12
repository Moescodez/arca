"""DEMO-CLEANUP1 — demo readiness report before TERMINAL-6 deployment."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

SCREENSHOT_CHECKLIST = [
    {"route": "/research", "label": "Research command center"},
    {"route": "/research/supervisor", "label": "Supervisor dashboard"},
    {"route": "/research/ticker/AMD?tab=overview", "label": "AMD — Overview"},
    {"route": "/research/ticker/AMD?tab=technicals", "label": "AMD — Technicals"},
    {"route": "/research/ticker/AMD?tab=patterns", "label": "AMD — Patterns"},
    {"route": "/research/ticker/AMD?tab=strategy_backtest", "label": "AMD — Strategy"},
    {"route": "/research/ticker/AMD?tab=risk_plan", "label": "AMD — Risk Plan"},
    {"route": "/research/ticker/AMD?tab=options_research", "label": "AMD — Options"},
    {"route": "/research/ticker/AMD?tab=confluence", "label": "AMD — Confluence"},
    {"route": "/research/ticker/AMD?tab=news_catalysts", "label": "AMD — News"},
    {"route": "/research/ticker/AMD?tab=earnings_intel", "label": "AMD — Earnings"},
    {"route": "/research/ticker/AMD?tab=ai_thesis", "label": "AMD — AI Thesis"},
    {"route": "/research/ticker/AMD?tab=journal", "label": "AMD — Journal"},
]


def _git_info() -> Dict[str, str]:
    info: Dict[str, str] = {}
    try:
        for key, cmd in (
            ("branch", ["git", "branch", "--show-current"]),
            ("commit", ["git", "rev-parse", "--short", "HEAD"]),
        ):
            r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=5)
            if r.returncode == 0:
                info[key] = r.stdout.strip()
    except Exception:
        pass
    return info


def write_demo_cleanup1_report(*, test_fix_note: str = "") -> Dict[str, Any]:
    from src.app.demo_mode import run_demo_mode
    from src.app.env_check import run_env_check
    from src.app.server_check import run_launch_check, run_route_audit, run_server_check

    env = run_env_check()
    server = run_server_check()
    routes = run_route_audit()
    launch = run_launch_check()
    demo = run_demo_mode(safe=True)

    ready_for_terminal6 = (
        env.get("overall_status") != "FAIL"
        and server.get("overall_status") != "FAIL"
        and launch.get("launch_ready") is True
        and demo.get("demo_label") in ("READY", "PARTIAL")
    )

    payload: Dict[str, Any] = {
        "title": "DEMO-CLEANUP1 — Demo Readiness Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "git": _git_info(),
        "tests_fixed": [
            "tests/test_verify1_evidence.py::test_run_evidence_report_ticker — patch target corrected to evidence_report.resolve_records",
        ],
        "test_fix_note": test_fix_note or "VERIFY1 evidence report test now patches where resolve_records is used, not where defined.",
        "project_status_updated": True,
        "app_health": {
            "env": env.get("overall_status"),
            "server": server.get("overall_status"),
            "routes": routes.get("overall_status"),
            "launch_ready": launch.get("launch_ready"),
        },
        "demo_mode": {"label": demo.get("demo_label"), "paths": demo.get("report_paths")},
        "screenshot_checklist": SCREENSHOT_CHECKLIST,
        "known_limitations": [
            "News/catalysts tab partial — cache dependent",
            "Earnings intel partial — Finnhub dependent",
            "Analyst data limited without paid sources",
            "Options chain provider-dependent",
            "Hosted deployment not started",
            "No auth yet",
            "No scheduler yet",
            "Research-only — no broker execution",
        ],
        "unrelated_test_failures": [
            "tests/test_phase_m2_fundamentals_evidence.py::test_missing_data_marked_for_quartr_categories (pre-existing, out of DEMO-CLEANUP1 scope)",
        ],
        "ready_for_terminal6": ready_for_terminal6,
        "next_phase": "TERMINAL-6 — private deployment (after this PR merges)",
        "research_only": True,
    }

    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"demo_cleanup1_report_{ts}.json"
    md_path = REPORTS / f"demo_cleanup1_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        f"# {payload['title']}",
        "",
        f"**Generated:** {payload['generated_at']}",
        f"**Ready for TERMINAL-6:** {payload['ready_for_terminal6']}",
        "",
        "## Tests fixed",
        "",
    ]
    for t in payload["tests_fixed"]:
        lines.append(f"- {t}")
    lines.extend(
        [
            "",
            "## App health",
            "",
            f"- Env: {env.get('overall_status')}",
            f"- Server: {server.get('overall_status')}",
            f"- Routes: {routes.get('overall_status')}",
            f"- Launch ready: {launch.get('launch_ready')}",
            f"- Demo mode: {demo.get('demo_label')}",
            "",
            "## Screenshot checklist",
            "",
        ]
    )
    for item in SCREENSHOT_CHECKLIST:
        lines.append(f"- `{item['route']}` — {item['label']}")
    lines.extend(["", "## Known limitations", ""])
    for lim in payload["known_limitations"]:
        lines.append(f"- {lim}")
    if payload.get("unrelated_test_failures"):
        lines.extend(["", "## Unrelated test failures (documented)", ""])
        for f in payload["unrelated_test_failures"]:
            lines.append(f"- {f}")
    lines.extend(["", f"**Next phase:** {payload['next_phase']}", ""])
    md_path.write_text("\n".join(lines), encoding="utf-8")
    payload["report_paths"] = {"json": str(json_path), "markdown": str(md_path)}
    return payload
