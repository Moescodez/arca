"""
Phase S2 + V1E — Project status and V1 readiness snapshot.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.app.v1_readiness import ROOT, assess_v1_readiness


def _latest_file(directory: Path, pattern: str) -> Optional[Path]:
    if not directory.exists():
        return None
    files = sorted(directory.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def _parse_completed_phases(status_text: str) -> List[str]:
    phases: List[str] = []
    for match in re.finditer(r"\*\*([^*]+)\*\*", status_text):
        chunk = match.group(1).strip()
        for part in re.split(r"[/\s·]+", chunk):
            token = part.strip()
            if re.match(r"^[A-Z]\d", token) and token not in phases:
                phases.append(token)
    return phases


def build_project_status_snapshot(*, run_tests: bool = False) -> Dict[str, Any]:
    readiness = assess_v1_readiness(run_tests=run_tests)
    status_md = ROOT / "PROJECT_STATUS.md"
    completed: List[str] = []
    if status_md.exists():
        completed = _parse_completed_phases(status_md.read_text(encoding="utf-8")[:5000])

    outputs = ROOT / "outputs"
    reports = ROOT / "reports"
    watchlist = _latest_file(outputs, "opportunity_watchlist_*.json")
    rb_csv = _latest_file(reports, "research_board_export_*.csv")
    rb_json = _latest_file(reports, "research_board_full_*.json")
    excel = _latest_file(reports, "Opportunity_Categories_*.xlsx")
    v1_report = _latest_file(reports, "v1_research_ready_report_*.md")
    v2_report = _latest_file(reports, "v2_upgrade_report_*.md")
    research_session = _latest_file(reports, "research_session_*.md")
    data_intel = _latest_file(reports, "data_intelligence_report_*.json")

    cache_summary = {"cached_tickers": 0, "stale_warning": False}
    try:
        from src.data_fetchers.ohlcv_cache import list_cache_status

        cache_summary = list_cache_status()
    except Exception:
        pass

    return {
        **readiness,
        "v1_readiness": "YES" if readiness.get("v1_ready") else "NO",
        "v2_modules": [
            "doctor", "--no-news / --fast", "Notion sync hardening",
            "research-session", "watchlist reason tracker", "confidence scoring",
            "options chain checklist", "backtest validation", "outcome logging", "v2-report",
        ],
        "v3_modules": [
            "compare-universes", "deep-dive", "pltr-context", "what-changed",
            "notion-status", "dashboard-data", "v3-report",
        ],
        "v4_modules": [
            "calibration-report", "rule-suggestions", "ml-readiness",
            "learning-review", "final-roadmap",
        ],
        "professional_completion_gaps": [
            "cost-model-report", "pit-fundamentals-status", "options-realism",
            "portfolio-sim", "regime-diagnostics", "review-decision", "decision-summary",
            "security-audit", "release-status", "professional-release-report",
        ],
        "operations_manual": str(ROOT / "docs" / "professional_operations_manual.md"),
        "completed_phases_recent": completed[-16:],
        "latest_watchlist": str(watchlist) if watchlist else None,
        "latest_research_board_export": str(rb_csv) if rb_csv else None,
        "latest_research_board_json": str(rb_json) if rb_json else None,
        "latest_excel_report": str(excel) if excel else None,
        "latest_v1_report": str(v1_report) if v1_report else None,
        "latest_v2_report": str(v2_report) if v2_report else None,
        "latest_research_session": str(research_session) if research_session else None,
        "data_intelligence_status": "active",
        "latest_data_intelligence_report": str(data_intel) if data_intel else None,
        "cache_status": cache_summary,
        "source_confidence_summary": "See latest scan records — source_confidence_label on Research Board export",
        "what_to_do_next": [
            "python3 main.py workflow",
            "python3 main.py doctor",
            "python3 main.py system-check --quick",
            "python3 main.py scan-universe custom --tickers AMD NVDA PLTR --fast",
            "python3 main.py export-research-board --latest",
            "python3 main.py research-session --latest",
        ],
    }


def format_project_status_console(snapshot: Dict[str, Any]) -> str:
    lines = [
        "",
        "=" * 60,
        "PROJECT STATUS SNAPSHOT",
        "=" * 60,
        f"V1 readiness: {snapshot.get('v1_readiness', 'NO')} "
        f"(score {snapshot.get('readiness_score', 0)}/100)",
        f"System health: {snapshot.get('system_health_status', 'unknown')}",
    ]
    if snapshot.get("tests_passed") is not None:
        lines.append(
            f"Tests: {snapshot.get('tests_passed')} passed"
            + (f" / {snapshot.get('tests_total')}" if snapshot.get("tests_total") else "")
        )
    lines.append(f"Latest watchlist: {snapshot.get('latest_watchlist') or 'none'}")
    lines.append(f"Latest Research Board CSV: {snapshot.get('latest_research_board_export') or 'none'}")
    lines.append(f"Latest Research Board JSON: {snapshot.get('latest_research_board_json') or 'none'}")
    lines.append(f"Latest Excel workbook: {snapshot.get('latest_excel_report') or 'none'}")
    lines.append(f"Latest V1 report: {snapshot.get('latest_v1_report') or 'none'}")
    lines.append(f"Latest V2 report: {snapshot.get('latest_v2_report') or 'none'}")
    lines.append(f"Latest research session: {snapshot.get('latest_research_session') or 'none'}")
    cache = snapshot.get("cache_status") or {}
    lines.append(f"OHLCV cache: {cache.get('cached_tickers', 0)} tickers | stale_warning={cache.get('stale_warning')}")
    lines.append(f"Data intelligence report: {snapshot.get('latest_data_intelligence_report') or 'run data-intelligence-report'}")
    lines.append("")
    lines.append("V2 modules:")
    for mod in snapshot.get("v2_modules") or []:
        lines.append(f"  · {mod}")
    lines.append("")
    lines.append("V3 modules:")
    for mod in snapshot.get("v3_modules") or []:
        lines.append(f"  · {mod}")
    lines.append("")
    lines.append("V4 modules:")
    for mod in snapshot.get("v4_modules") or []:
        lines.append(f"  · {mod}")
    lines.append("")
    lines.append("Core engines:")
    for eng in snapshot.get("completed_core_engines") or []:
        lines.append(f"  · {eng}")
    missing = snapshot.get("missing_required") or []
    if missing:
        lines.append("")
        lines.append("Missing required:")
        for m in missing:
            lines.append(f"  · {m}")
    lines.append("")
    lines.append(
        f"Safe to continue building: {'yes' if snapshot.get('safe_to_continue_building') else 'no'}"
    )
    lines.append(
        f"Safe for daily research: {'yes' if snapshot.get('daily_research_safe') else 'no'}"
    )
    lines.append(f"Next recommended: {snapshot.get('next_recommended_phase')}")
    lines.append("")
    lines.append("What to do next:")
    for cmd in snapshot.get("what_to_do_next") or []:
        lines.append(f"  {cmd}")
    lines.append("=" * 60)
    return "\n".join(lines)


def run_project_status(*, run_tests: bool = False) -> Dict[str, Any]:
    snapshot = build_project_status_snapshot(run_tests=run_tests)
    print(format_project_status_console(snapshot))
    return snapshot
