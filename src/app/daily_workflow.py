"""
Safe daily research workflow — single command, no auto Notion live sync.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


DEFAULT_TICKERS = ["AMD", "NVDA", "PLTR", "UNH", "COIN", "TSLA"]


def _parse_tickers_from_argv(argv: List[str]) -> List[str]:
    for i, arg in enumerate(argv):
        if arg == "--tickers" and i + 1 < len(argv):
            return [t.upper() for t in argv[i + 1].split() if t.strip()]
    return list(DEFAULT_TICKERS)


def run_daily_workflow(argv: Optional[List[str]] = None) -> Dict[str, Any]:
    argv = argv or sys.argv
    tickers = _parse_tickers_from_argv(argv)
    ticker_str = " ".join(tickers)
    no_notion = "--no-notion" in argv
    notion_dry = "--notion-dry-run" in argv and not no_notion

    result: Dict[str, Any] = {
        "tickers": tickers,
        "steps": [],
        "safe_for_manual_research": True,
        "notion_live_sync": False,
    }

    def _step(name: str, fn):
        try:
            fn()
            result["steps"].append({"step": name, "status": "ok"})
        except Exception as exc:
            result["steps"].append({"step": name, "status": "error", "error": str(exc)})
            result["safe_for_manual_research"] = False

    from src.app.doctor import run_doctor as run_doctor_fn

    _step("doctor", lambda: run_doctor_fn())

    from src.app.system_health import run_system_check as run_health

    _step(
        "system-check",
        lambda: run_health(
            live_data_probe=False,
            live_scan_smoke=False,
            run_unit_tests=False,
            quick=True,
        ),
    )

    from src.app.opportunity_scan import scan_opportunity_universe

    _step(
        "scan",
        lambda: scan_opportunity_universe(
            "custom",
            custom_tickers=tickers,
            verbose_console=False,
            skip_news="--no-news" in argv or "--fast" in argv,
            fast_mode="--fast" in argv,
        ),
    )

    from src.opportunity.research_board_export import export_research_board_from_latest_watchlist

    def _export():
        csv_path, source, json_path = export_research_board_from_latest_watchlist()
        result["research_board_csv"] = str(csv_path)
        result["research_board_json"] = str(json_path)
        result["watchlist_source"] = str(source)

    _step("export-research-board", _export)

    from src.app.research_session import write_research_session_report

    def _session():
        md_path, json_path, payload = write_research_session_report()
        result["research_session"] = {"markdown": str(md_path), "json": str(json_path)}
        if payload.get("error"):
            raise RuntimeError(payload["error"])

    _step("research-session", _session)

    if notion_dry:
        from src.integrations.notion_research_board_sync import (
            find_latest_research_board_csv,
            sync_research_board_csv,
        )
        from src.integrations.notion_sync_status import write_notion_sync_log

        csv = find_latest_research_board_csv()
        if csv:
            sync_result = sync_research_board_csv(
                csv, dry_run=True, dedupe_ticker=True, limit=1
            )
            write_notion_sync_log(sync_result.to_dict())
            result["notion_dry_run"] = sync_result.to_dict()
        result["notion_live_sync"] = False

    from src.app.project_status import build_project_status_snapshot

    snap = build_project_status_snapshot()
    result["project_status"] = {
        "v1_ready": snap.get("v1_readiness"),
        "safe_for_daily": snap.get("safe_for_daily_research"),
    }

    return result


def format_daily_console(result: Dict[str, Any]) -> str:
    lines = [
        "",
        "DAILY RESEARCH WORKFLOW",
        "=" * 50,
        f"Tickers: {', '.join(result.get('tickers') or [])}",
        f"Safe for manual research review: {result.get('safe_for_manual_research')}",
        f"Notion live sync: {result.get('notion_live_sync', False)}",
        "",
    ]
    for step in result.get("steps") or []:
        mark = "✅" if step.get("status") == "ok" else "❌"
        lines.append(f"  {mark} {step.get('step')}")
    if result.get("research_board_csv"):
        lines.append(f"\n  Research Board CSV: {result['research_board_csv']}")
    if result.get("research_session"):
        rs = result["research_session"]
        if isinstance(rs, dict) and rs.get("markdown"):
            lines.append(f"  Research session: {rs.get('markdown')}")
    lines.append("\n  Next: review exports manually — no automated trade actions.")
    return "\n".join(lines)
