"""SUPERVISOR1 — ship mode status (timely completion lens)."""

from __future__ import annotations

import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from configs.supervisor import REPORTS_DIR, RESEARCH_ONLY_NOTE

ROOT = REPORTS_DIR.parent


def run_ship_mode_status(*, run_tests: bool = False) -> Dict[str, Any]:
    """Answer: runnable? dashboard usable? tests? PR blockers? what to cut?"""
    from src.supervisor.supervisor_state import build_supervisor_state

    state = build_supervisor_state()
    tests_passed = None
    test_summary = "skipped"
    if run_tests:
        try:
            r = subprocess.run(
                ["python3", "-m", "pytest", "tests/", "-q", "--tb=no"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=180,
            )
            tests_passed = r.returncode == 0
            test_summary = (r.stdout or r.stderr or "").strip().splitlines()[-1] if r.stdout or r.stderr else str(r.returncode)
        except Exception as exc:
            tests_passed = False
            test_summary = str(exc)[:120]

    blockers: List[str] = []
    postpone: List[str] = []

    if not state.get("system_usable_today"):
        blockers.append("System not marked usable — run supervisor-daily --safe")
    if state.get("git", {}).get("dirty"):
        blockers.append("Dirty git tree — stabilize before PR")
    if tests_passed is False:
        blockers.append("Tests failing — fix before PR")

    dash = state.get("dashboard_readiness") or {}
    if not dash.get("dashboard_usable"):
        blockers.append("Dashboard not usable per readiness report")

    postpone.extend(
        [
            "Advanced chart pattern backtests (Later/Prototype)",
            "Anchored VWAP",
            "Auto-implement AI upgrades",
            "Broker execution (blocked permanently)",
        ]
    )

    label = _ship_label(state, blockers, tests_passed)

    payload = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "ship_label": label,
        "app_runnable": state.get("system_usable_today", False),
        "dashboard_usable": dash.get("dashboard_usable"),
        "tests_passed": tests_passed,
        "test_summary": test_summary,
        "pr_blockers": blockers,
        "daily_use_blockers": [b for b in (state.get("latest_blockers") or [])[:5]],
        "postpone": postpone,
        "supervisor_preference": "Stabilize Now",
        "research_only_note": RESEARCH_ONLY_NOTE,
    }
    paths = write_ship_mode_report(payload)
    payload["report_paths"] = paths
    return payload


def _ship_label(state: Dict[str, Any], blockers: List[str], tests_passed: Any) -> str:
    if blockers or tests_passed is False:
        if state.get("system_usable_today"):
            return "Stabilize Now"
        return "Keep Building"
    if state.get("top5_status", {}).get("qualified_count", 0) > 0:
        return "Demo Ready"
    if not blockers and tests_passed is not False:
        return "PR Ready"
    return "Portfolio Ready"


def write_ship_mode_report(payload: Dict[str, Any]) -> Dict[str, str]:
    import json

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS_DIR / f"ship_mode_status_{ts}.json"
    md_path = REPORTS_DIR / f"ship_mode_status_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md = (
        f"# Ship Mode Status — {payload.get('ship_label')}\n\n"
        f"- Runnable: {payload.get('app_runnable')}\n"
        f"- Dashboard usable: {payload.get('dashboard_usable')}\n"
        f"- Tests: {payload.get('test_summary')}\n\n"
        "## Postpone\n"
        + "\n".join(f"- {x}" for x in payload.get("postpone") or [])
    )
    md_path.write_text(md, encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def format_ship_mode_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        f"🚢 Ship Mode — **{payload.get('ship_label')}**",
        f"   Runnable: {'yes' if payload.get('app_runnable') else 'no'}",
        f"   Dashboard usable: {payload.get('dashboard_usable')}",
        f"   Tests: {payload.get('test_summary')}",
    ]
    if payload.get("pr_blockers"):
        lines.append("   PR blockers:")
        for b in payload["pr_blockers"]:
            lines.append(f"     · {b}")
    if payload.get("postpone"):
        lines.append("   Postpone:")
        for p in payload["postpone"][:4]:
            lines.append(f"     · {p}")
    return "\n".join(lines)
