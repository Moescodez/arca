"""TERMINAL-6 — lightweight scheduler foundation (disabled by default)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List

from src.app.deployment_config import scheduler_enabled

SAFE_JOBS = (
    "source_freshness_check",
    "supervisor_daily_safe",
    "confluence_scan_safe",
)


def get_scheduler_status() -> Dict[str, Any]:
    from src.supervisor.continuous_improvement import improvement_status

    return {
        "title": "ThesisIQ Scheduler Status",
        "enabled": scheduler_enabled(),
        "safe_jobs": list(SAFE_JOBS),
        "heavy_scans_default": False,
        "broker_jobs": False,
        "research_only": True,
        "external_maintenance": improvement_status(),
    }


def run_scheduler_once(*, safe: bool = True) -> Dict[str, Any]:
    if not scheduler_enabled():
        return {
            "status": "SKIPPED",
            "reason": "THESIQ_SCHEDULER_ENABLED is not true",
            "jobs_run": [],
            "heavy_scans_run": False,
        }

    jobs_run: List[Dict[str, Any]] = []

    # 1. Source freshness — lightweight board payload
    try:
        from src.app.research_dashboard import build_research_board_payload

        board = build_research_board_payload()
        jobs_run.append(
            {
                "job": "source_freshness_check",
                "status": "OK",
                "detail": str(board.get("source_health_snapshot") or "checked")[:200],
            }
        )
    except Exception as exc:
        jobs_run.append({"job": "source_freshness_check", "status": "WARNING", "detail": str(exc)[:200]})

    if safe:
        # 2. Supervisor daily safe
        try:
            from src.supervisor.supervisor_daily import run_supervisor_daily

            run_supervisor_daily(safe=True)
            jobs_run.append({"job": "supervisor_daily_safe", "status": "OK"})
        except Exception as exc:
            jobs_run.append({"job": "supervisor_daily_safe", "status": "WARNING", "detail": str(exc)[:200]})

        # 3. Optional lightweight confluence scan
        try:
            from src.research.confluence_report import confluence_scan

            result = confluence_scan(universe="core_watchlist", safe=True, persist=False)
            jobs_run.append(
                {
                    "job": "confluence_scan_safe",
                    "status": "OK",
                    "detail": f"{len(result.get('rows') or [])} tickers",
                }
            )
        except Exception as exc:
            jobs_run.append({"job": "confluence_scan_safe", "status": "WARNING", "detail": str(exc)[:200]})

    return {
        "status": "OK",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "jobs_run": jobs_run,
        "heavy_scans_run": False,
        "safe_mode": safe,
        "research_only": True,
    }


def format_scheduler_status_console(status: Dict[str, Any]) -> str:
    return (
        f"\n⏱️  SCHEDULER — {'ENABLED' if status.get('enabled') else 'DISABLED (default)'}\n"
        f"  Safe jobs: {', '.join(status.get('safe_jobs') or [])}"
        f"\n  External four-hour maintenance: {(status.get('external_maintenance') or {}).get('health', 'unknown')}"
    )
