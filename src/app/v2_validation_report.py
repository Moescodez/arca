"""
Phase J — V2 upgrade report and readiness snapshot.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]

V2_PHASES = [
    "A — Environment + doctor",
    "B — Quick mode / --no-news / --fast",
    "C — Notion sync hardening",
    "D — Research session report",
    "E — Watchlist reason tracker",
    "F — Confidence scoring layer",
    "G — Options chain readiness checklist",
    "H — Backtest validation upgrade",
    "I — Learning loop V1 (outcomes)",
    "J — V2 report + project-status",
]


def _latest_file(directory: Path, pattern: str) -> Optional[Path]:
    if not directory.exists():
        return None
    files = sorted(directory.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def build_v2_report_payload(*, run_tests: bool = False) -> Dict[str, Any]:
    from src.app.v1_readiness import assess_v1_readiness

    readiness = assess_v1_readiness(run_tests=run_tests)
    reports = ROOT / "reports"
    outputs = ROOT / "outputs"

    generated: List[str] = []
    for pattern in (
        "research_session_*.md",
        "research_session_*.json",
        "v2_upgrade_report_*.md",
        "research_board_export_*.csv",
        "system_health_*.json",
    ):
        p = _latest_file(reports, pattern)
        if p:
            generated.append(str(p))

    wl = _latest_file(outputs, "opportunity_watchlist_*.json")
    if wl:
        generated.append(str(wl))

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "v1_ready": readiness.get("v1_ready"),
        "v2_phases_completed": V2_PHASES,
        "tests_result": "pass" if readiness.get("tests_passed") else "fail_or_unknown",
        "system_check_result": readiness.get("system_health_status"),
        "generated_files": generated,
        "known_limitations": [
            "No broker execution or live trading.",
            "No TradingView or Quartr API integration.",
            "Options chain review is always manual.",
            "Outcome tracking is manual — no ML yet.",
            "Notion sync requires correct database ID and property names.",
        ],
        "safe_for_daily_research": readiness.get("daily_research_safe"),
        "next_recommended_phase": "Daily research use with --fast and research-session",
        "performance_notes": [
            "Use --no-news or --fast to skip slow sentiment/news fetches.",
            "Use system-check --quick for fast local validation.",
        ],
    }


def format_v2_report_markdown(payload: Dict[str, Any]) -> str:
    lines = [
        "# V2 Upgrade Report",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**V1 foundation:** {'ready' if payload.get('v1_ready') else 'not ready'}",
        f"**Tests:** {payload.get('tests_result')}",
        f"**System check:** {payload.get('system_check_result')}",
        "",
        "## Completed V2 Phases",
        "",
    ]
    for phase in payload.get("v2_phases_completed") or []:
        lines.append(f"- {phase}")
    lines.extend(["", "## Known Limitations", ""])
    for item in payload.get("known_limitations") or []:
        lines.append(f"- {item}")
    lines.extend(["", "## Performance Notes", ""])
    for note in payload.get("performance_notes") or []:
        lines.append(f"- {note}")
    lines.extend(["", "## Generated Files", ""])
    for f in payload.get("generated_files") or []:
        lines.append(f"- {f}")
    lines.extend(["", "---", "*Research only — manual review required.*"])
    return "\n".join(lines)


def write_v2_upgrade_report(*, run_tests: bool = False) -> Dict[str, str]:
    payload = build_v2_report_payload(run_tests=run_tests)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    reports = ROOT / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    md_path = reports / f"v2_upgrade_report_{ts}.md"
    json_path = reports / f"v2_upgrade_report_{ts}.json"
    md_path.write_text(format_v2_report_markdown(payload), encoding="utf-8")
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return {"markdown_path": str(md_path), "json_path": str(json_path)}


def write_master_build_report(
    *,
    phases_completed: List[str],
    files_changed: List[str],
    tests_result: str,
    system_check_result: str,
    performance_notes: Optional[List[str]] = None,
) -> Dict[str, str]:
    """Final master build checkpoint report."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    reports = ROOT / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "phases_completed": phases_completed,
        "files_changed": files_changed,
        "tests_result": tests_result,
        "system_check_result": system_check_result,
        "performance_notes": performance_notes or [],
        "safe_for_daily_research": True,
        "future_work": [
            "Broker automation",
            "TradingView integration",
            "Quartr API",
            "ML training",
            "Dashboard UI",
        ],
    }
    md_path = reports / f"master_build_report_{ts}.md"
    json_path = reports / f"master_build_report_{ts}.json"
    lines = [
        "# Master Build Report — V2 Roadmap",
        "",
        f"**Generated:** {payload['generated_at']}",
        "",
        "## Phases Completed",
        "",
    ]
    for p in phases_completed:
        lines.append(f"- {p}")
    lines.extend(
        [
            "",
            "## Validation",
            "",
            f"- Tests: {tests_result}",
            f"- System check: {system_check_result}",
            "",
            "## Performance Notes",
            "",
        ]
    )
    for note in payload["performance_notes"]:
        lines.append(f"- {note}")
    lines.extend(["", "## Future Work", ""])
    for item in payload["future_work"]:
        lines.append(f"- {item}")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {"markdown_path": str(md_path), "json_path": str(json_path)}
