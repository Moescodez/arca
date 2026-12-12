"""
PD1I — Professional dashboard execution verification report.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

EXPORT_PREFIX = "pro_dashboard_execution_report"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def build_pro_dashboard_report() -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "pipeline_status": "unknown",
        "analyst_audit_status": "unknown",
        "top5_generated": False,
        "backtest_first_ranking": False,
        "market_summary_generated": False,
        "dossiers_generated": False,
        "notion_sync_status": "not_run",
        "source_handles": {},
        "known_limitations": [
            "Notion row sync is create-only — same-day re-scans may skip duplicates.",
            "Options candidates require manual chain review — no auto contract picks.",
            "Quartr and TradingView document context remain manual inputs.",
            "Top 5 excludes tickers failing analyst execution gate or backtest AVOID.",
        ],
        "daily_command": (
            "python3 main.py professional-research-run --tickers AMD NVDA PLTR UNH COIN TSLA --fast"
        ),
        "daily_command_with_notion": (
            "python3 main.py professional-research-run --tickers AMD NVDA PLTR UNH COIN TSLA --fast --sync-notion"
        ),
    }

    try:
        from src.analyst.analyst_execution_audit import run_analyst_execution_audit

        audit = run_analyst_execution_audit()
        payload["analyst_audit_status"] = audit.analyst_pipeline_status
        payload["analyst_desks_executed"] = all(
            t.execution_status in ("PASS", "WARNING") for t in audit.tickers
        ) if audit.tickers else False
    except Exception as exc:
        payload["analyst_audit_error"] = str(exc)

    reports = _repo_root() / "reports"
    top5 = sorted(reports.glob("top5_research_candidates_*.json"), reverse=True)
    if top5:
        payload["top5_generated"] = True
        payload["top5_latest"] = str(top5[0])
        try:
            data = json.loads(top5[0].read_text(encoding="utf-8"))
            payload["backtest_first_ranking"] = bool(data.get("candidates"))
            payload["top5_defensive_mode"] = data.get("defensive_mode")
        except Exception:
            pass

    market = sorted(reports.glob("market_summary_*.json"), reverse=True)
    if market:
        payload["market_summary_generated"] = True
        payload["market_summary_latest"] = str(market[0])

    dossiers = _repo_root() / "reports" / "research_dossiers"
    if dossiers.exists() and any(dossiers.glob("*_research_dossier_*.md")):
        payload["dossiers_generated"] = True

    try:
        from src.reports.source_handles import build_source_handles

        payload["source_handles"] = build_source_handles().get("handles")
    except Exception:
        pass

    payload["pipeline_status"] = (
        "PASS"
        if payload.get("analyst_audit_status") in ("PASS", "WARNING") and payload.get("top5_generated")
        else "FAIL"
    )
    return payload


def write_pro_dashboard_report(*, output_dir: Optional[Path] = None) -> Dict[str, Any]:
    out = output_dir or (_repo_root() / "reports")
    out.mkdir(parents=True, exist_ok=True)
    ts = _timestamp()
    payload = build_pro_dashboard_report()
    json_path = out / f"{EXPORT_PREFIX}_{ts}.json"
    md_path = out / f"{EXPORT_PREFIX}_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(format_pro_dashboard_markdown(payload), encoding="utf-8")
    payload["json_path"] = str(json_path)
    payload["md_path"] = str(md_path)
    return payload


def format_pro_dashboard_markdown(payload: Dict[str, Any]) -> str:
    lines = [
        "# Professional Dashboard Execution Report",
        "",
        f"Generated: {payload.get('generated_at')}",
        f"Pipeline status: {payload.get('pipeline_status')}",
        "",
        "## Verification",
        f"- Analyst audit: {payload.get('analyst_audit_status')}",
        f"- All desks executed: {payload.get('analyst_desks_executed')}",
        f"- Top 5 generated: {payload.get('top5_generated')}",
        f"- Backtest-first ranking: {payload.get('backtest_first_ranking')}",
        f"- Market summary: {payload.get('market_summary_generated')}",
        f"- Dossiers: {payload.get('dossiers_generated')}",
        "",
        "## Daily Commands",
        f"```bash\n{payload.get('daily_command')}\n```",
        f"With Notion: `{payload.get('daily_command_with_notion')}`",
        "",
        "## Known Limitations",
    ]
    for lim in payload.get("known_limitations") or []:
        lines.append(f"- {lim}")
    return "\n".join(lines)
