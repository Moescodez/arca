"""
FULL-CYCLE1 — One-page system status (run this first).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _latest_glob(pattern: str) -> Optional[Path]:
    files = sorted(REPORTS.glob(pattern), reverse=True)
    return files[0] if files else None


def run_system_status_report() -> Dict[str, Any]:
    from src.app.dashboard_audit import run_dashboard_audit
    from src.app.research_dashboard import load_latest_research_records

    health = _read_json(_latest_glob("system_health_*.json") or Path()) or {}
    full_cycle = _read_json(REPORTS / "full_cycle_latest.json") or _read_json(_latest_glob("full_cycle_run_*.json") or Path()) or {}
    source_health = _read_json(REPORTS / "source_health_latest.json") or _read_json(_latest_glob("source_health_*.json") or Path()) or {}
    blocker = _read_json(REPORTS / "blocker_report_latest.json") or _read_json(_latest_glob("blocker_report_*.json") or Path()) or {}

    records, board_source, board_at = load_latest_research_records()
    tickers = [str(r.get("ticker") or "").upper() for r in records if r.get("ticker")]

    risk_ok = sum(1 for r in records if (r.get("risk_plan") or {}).get("target_price"))
    ai_count = 0
    for sym in tickers:
        p = ROOT / "data" / "research" / "companies" / sym / "ai_evaluation.json"
        if p.exists():
            ai_count += 1

    dash = run_dashboard_audit(ticker=tickers[0] if tickers else "PLTR")

    next_fixes: List[str] = []
    if full_cycle.get("pipeline_status") not in ("PASS", "WARNING"):
        next_fixes.append("Run: python main.py full-cycle-run --safe --fast")
    if not source_health:
        next_fixes.append("Run: python main.py source-health-check")
    if dash.get("pipeline_status") != "PASS":
        next_fixes.append("Run: python main.py dashboard-audit")
    if not blocker:
        next_fixes.append("Run: python main.py blocker-report --latest")
    top_groups = blocker.get("blocker_groups") or []
    if top_groups:
        g = top_groups[0].get("group")
        next_fixes.append(f"Address top blocker group: {g}")

    overall = "PASS"
    if health.get("overall_status") == "FAIL" or dash.get("pipeline_status") == "FAIL":
        overall = "FAIL"
    elif health.get("overall_status") == "WARNING" or dash.get("pipeline_status") == "WARNING":
        overall = "WARNING"

    payload = {
        "title": "System Status Report (FULL-CYCLE1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "overall_system_health": overall,
        "last_full_cycle": {
            "cycle_id": full_cycle.get("full_cycle_id"),
            "status": full_cycle.get("pipeline_status"),
            "generated_at": full_cycle.get("generated_at"),
            "report": (full_cycle.get("report_paths") or {}).get("json"),
        },
        "system_check": health.get("overall_status"),
        "source_health": source_health.get("overall_status") or source_health.get("status"),
        "research_board": {
            "source": board_source,
            "generated_at": board_at,
            "ticker_count": len(tickers),
        },
        "risk_plan_coverage": f"{risk_ok}/{len(tickers)} with target_price",
        "ai_evaluation_coverage": f"{ai_count}/{len(tickers)}",
        "top5_status": {
            "qualified": blocker.get("top5_qualified"),
            "blocked": blocker.get("top5_blocked"),
            "defensive_mode": blocker.get("defensive_mode"),
        },
        "dashboard_readiness": dash.get("pipeline_status"),
        "top_blocker_groups": top_groups[:8],
        "next_highest_impact_fixes": next_fixes[:6],
        "research_only": True,
    }
    paths = write_system_status_report(payload)
    payload["report_paths"] = paths
    return payload


def write_system_status_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"system_status_{ts}.json"
    md_path = REPORTS / f"system_status_{ts}.md"
    latest_path = REPORTS / "system_status_latest.json"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    latest_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        f"# System Status — {payload.get('generated_at')}",
        "",
        f"**Overall:** {payload.get('overall_system_health')}",
        "",
        "## Last full cycle",
        "",
        f"- Status: {(payload.get('last_full_cycle') or {}).get('status')}",
        f"- Cycle: {(payload.get('last_full_cycle') or {}).get('cycle_id')}",
        "",
        "## Coverage",
        "",
        f"- Risk plans: {payload.get('risk_plan_coverage')}",
        f"- AI evaluations: {payload.get('ai_evaluation_coverage')}",
        f"- Dashboard: {payload.get('dashboard_readiness')}",
        "",
        "## Top 5",
        "",
        f"- Qualified: {(payload.get('top5_status') or {}).get('qualified')}",
        f"- Blocked: {(payload.get('top5_status') or {}).get('blocked')}",
        "",
        "## Next fixes",
        "",
    ]
    for fix in payload.get("next_highest_impact_fixes") or []:
        lines.append(f"- {fix}")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "latest": str(latest_path)}


def format_system_status_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        "SYSTEM STATUS REPORT",
        "=" * 50,
        f"Overall: {payload.get('overall_system_health')}",
        f"Last full cycle: {(payload.get('last_full_cycle') or {}).get('status')}",
        f"Risk plan coverage: {payload.get('risk_plan_coverage')}",
        f"AI evaluation coverage: {payload.get('ai_evaluation_coverage')}",
        f"Dashboard readiness: {payload.get('dashboard_readiness')}",
        "",
        "Next fixes:",
    ]
    for fix in payload.get("next_highest_impact_fixes") or []:
        lines.append(f"  · {fix}")
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"\nReport: {paths['markdown']}")
    return "\n".join(lines)
