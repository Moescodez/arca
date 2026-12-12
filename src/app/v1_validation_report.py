"""
Phase V1G — V1 Research-Ready validation report artifacts.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.app.v1_readiness import ROOT, assess_v1_readiness


def _latest_file(directory: Path, pattern: str) -> Optional[Path]:
    if not directory.exists():
        return None
    files = sorted(directory.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def build_v1_report_payload(*, run_tests: bool = False) -> Dict[str, Any]:
    readiness = assess_v1_readiness(run_tests=run_tests)
    reports = ROOT / "reports"
    outputs = ROOT / "outputs"

    generated_files: List[str] = []
    for pattern in (
        "research_board_export_*.csv",
        "research_board_full_*.json",
        "Opportunity_Categories_*.xlsx",
        "v1_research_ready_report_*.md",
    ):
        p = _latest_file(reports, pattern) or _latest_file(outputs, pattern)
        if p:
            generated_files.append(str(p))

    wl = _latest_file(outputs, "opportunity_watchlist_*.json")
    if wl:
        generated_files.append(str(wl))

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "v1_ready": readiness.get("v1_ready"),
        "readiness_score": readiness.get("readiness_score"),
        "tests_result": "pass" if readiness.get("tests_passed") else "fail_or_unknown",
        "system_check_result": readiness.get("system_health_status"),
        "project_status_summary": readiness,
        "completed_phases": readiness.get("completed_core_engines"),
        "generated_files": generated_files,
        "known_warnings": [
            "Live OHLCV may fail in sandbox/restricted network — scans can produce zero records.",
            "Quartr requires manual CSV import — no API.",
            "Options chain review is always manual.",
        ],
        "remaining_limitations": [
            "No broker execution or live trading.",
            "No TradingView or Quartr API integration.",
            "No ML scoring in default scans.",
            "No dashboard UI or Notion sync.",
        ],
        "future_roadmap": readiness.get("optional_future"),
        "next_recommended_phase": readiness.get("next_recommended_phase"),
        "safe_to_use_for_daily_research": readiness.get("daily_research_safe"),
    }


def format_v1_report_markdown(payload: Dict[str, Any]) -> str:
    ready = "YES" if payload.get("v1_ready") else "NO"
    safe = "true" if payload.get("safe_to_use_for_daily_research") else "false"
    lines = [
        "# V1 Research-Ready Report",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**V1 readiness:** {ready}",
        f"**Readiness score:** {payload.get('readiness_score')}/100",
        f"**Safe for daily research:** {safe}",
        "",
        "## Validation",
        "",
        f"- Tests: {payload.get('tests_result')}",
        f"- System-check: {payload.get('system_check_result')}",
        "",
        "## Known warnings",
        "",
    ]
    for w in payload.get("known_warnings") or []:
        lines.append(f"- {w}")
    lines.extend(["", "## Remaining limitations", ""])
    for lim in payload.get("remaining_limitations") or []:
        lines.append(f"- {lim}")
    lines.extend(["", "## Future roadmap (not built in V1)", ""])
    for item in payload.get("future_roadmap") or []:
        lines.append(f"- {item}")
    lines.extend(["", "## Generated artifacts", ""])
    for f in payload.get("generated_files") or []:
        lines.append(f"- {f}")
    lines.extend(
        [
            "",
            "## Next step",
            "",
            f"{payload.get('next_recommended_phase')}",
            "",
            "```bash",
            "python3 main.py workflow",
            "python3 main.py system-check",
            "python3 main.py scan-universe custom --tickers AMD NVDA PLTR",
            "python3 main.py export-research-board --latest",
            "```",
        ]
    )
    return "\n".join(lines)


def write_v1_research_ready_report(*, run_tests: bool = False) -> Dict[str, str]:
    payload = build_v1_report_payload(run_tests=run_tests)
    reports = ROOT / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    md_path = reports / f"v1_research_ready_report_{ts}.md"
    json_path = reports / f"v1_research_ready_report_{ts}.json"
    md_path.write_text(format_v1_report_markdown(payload), encoding="utf-8")
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {"markdown_path": str(md_path), "json_path": str(json_path)}
