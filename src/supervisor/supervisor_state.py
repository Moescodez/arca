"""SUPERVISOR1 — aggregate system state for ThesisIQ operations supervisor."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from configs.supervisor import (
    CURRENT_PHASE,
    OWNER_PROFILE_PATH,
    PROJECT_NAME,
    REPORTS_DIR,
    RESEARCH_ONLY_NOTE,
    SUPERVISOR_STATE_PATH,
)
from src.supervisor.project_memory import load_action_queue, load_roadmap


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _latest_report(pattern: str) -> Optional[Path]:
    files = sorted(REPORTS_DIR.glob(pattern), reverse=True)
    return files[0] if files else None


def load_owner_profile() -> Dict[str, Any]:
    if not OWNER_PROFILE_PATH.exists():
        return {}
    try:
        import yaml

        return yaml.safe_load(OWNER_PROFILE_PATH.read_text(encoding="utf-8")) or {}
    except Exception:
        return {"project_name": PROJECT_NAME, "note": "Owner profile YAML unavailable"}


def get_git_info() -> Dict[str, Any]:
    root = REPORTS_DIR.parent
    info: Dict[str, Any] = {"branch": None, "commit": None, "dirty": False}
    try:
        br = subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if br.returncode == 0:
            info["branch"] = br.stdout.strip() or None
        cm = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if cm.returncode == 0:
            info["commit"] = cm.stdout.strip() or None
        st = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if st.returncode == 0:
            info["dirty"] = bool(st.stdout.strip())
            info["dirty_files"] = [ln[3:].strip() for ln in st.stdout.splitlines() if ln.strip()][:20]
    except Exception:
        pass
    return info


def build_supervisor_state(*, refresh_reports: bool = True) -> Dict[str, Any]:
    """Collect supervisor state from latest artifacts — never invents data."""
    from src.app.research_dashboard import load_latest_research_records

    git = get_git_info()
    roadmap = load_roadmap()
    owner = load_owner_profile()
    queue = load_action_queue()

    readiness = _read_json(REPORTS_DIR / "readiness_report_latest.json") or _read_json(
        _latest_report("readiness_report_*.json") or Path()
    )
    blocker = _read_json(REPORTS_DIR / "blocker_report_latest.json") or _read_json(
        _latest_report("blocker_report_*.json") or Path()
    )
    system_status = _read_json(REPORTS_DIR / "system_status_latest.json") or _read_json(
        _latest_report("system_status_*.json") or Path()
    )
    full_cycle = _read_json(REPORTS_DIR / "full_cycle_latest.json") or _read_json(
        _latest_report("full_cycle_run_*.json") or Path()
    )
    chart_watch = _read_json(REPORTS_DIR / "chart_watch_latest.json")
    supervisor_review = _read_json(_latest_report("supervisor_review_*.json") or Path())

    records, board_source, board_at = load_latest_research_records()
    stale_warnings: List[str] = []
    manual_review_tickers: List[str] = []

    for rec in records:
        sym = str(rec.get("ticker") or "").upper()
        if rec.get("manual_review_required"):
            manual_review_tickers.append(sym)
        ds = str(rec.get("data_status") or "")
        if ds in ("BAD_DATA", "STALE"):
            stale_warnings.append(f"{sym}: {ds}")

    top5_status = {
        "qualified_count": 0,
        "blocked_count": 0,
        "status": "unknown",
    }
    try:
        from src.opportunity.backtest_first_ranker import rank_top_candidates_from_latest

        ranked = rank_top_candidates_from_latest(top_n=5)
        top5 = ranked.get("candidates") or []
        blocked = ranked.get("blocked_candidates") or []
        top5_status = {
            "qualified_count": len(top5),
            "blocked_count": len(blocked),
            "status": "qualified" if top5 else "defensive_gates",
            "tickers": [c.get("ticker") for c in top5],
        }
    except Exception as exc:
        top5_status["error"] = str(exc)[:120]

    readiness_score = readiness.get("overall_readiness") if readiness else None
    readiness_label = readiness.get("readiness_label") if readiness else "unknown"
    dashboard_usable = readiness.get("dashboard_usable") if readiness else None

    blockers = []
    if blocker:
        for g in blocker.get("blocker_groups") or blocker.get("top_blockers") or []:
            if isinstance(g, dict):
                blockers.append(g.get("reason") or g.get("group") or str(g))
            else:
                blockers.append(str(g))
    if readiness:
        blockers.extend(readiness.get("remaining_blockers") or [])

    next_action = _pick_next_action(
        readiness=readiness,
        blocker=blocker,
        system_status=system_status,
        full_cycle=full_cycle,
        top5_status=top5_status,
        stale_warnings=stale_warnings,
    )

    technical_debt = [
        "Advanced chart pattern backtests not validated (Later/Prototype)",
        "Daily bar vs live price can diverge during market hours — refresh before ranking",
        "Polygon/Massive free tier rate limits — Yahoo fallback common",
    ]

    state = {
        "project_name": owner.get("project_name") or PROJECT_NAME,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "git": git,
        "current_phase": roadmap.get("current_phase") or CURRENT_PHASE,
        "completed_phases": roadmap.get("completed_phases") or [],
        "paused_phases": roadmap.get("paused_phases") or [],
        "later_phases": roadmap.get("later_phases") or [],
        "blocked_phases": roadmap.get("blocked_phases") or [],
        "dashboard_readiness": {
            "score": readiness_score,
            "label": readiness_label,
            "dashboard_usable": dashboard_usable,
            "board_source": board_source,
            "board_generated_at": board_at,
        },
        "system_health": {
            "overall": system_status.get("overall_system_health") if system_status else None,
            "pipeline_status": full_cycle.get("pipeline_status") if full_cycle else None,
        },
        "last_full_cycle_run": full_cycle.get("generated_at") if full_cycle else None,
        "last_daily_run": supervisor_review.get("generated_at") if supervisor_review else None,
        "latest_blockers": blockers[:12],
        "top5_status": top5_status,
        "watchlist_note": "Watchlist candidates are manual-research tier — not Top 5 promotion",
        "stale_data_warnings": stale_warnings[:10],
        "manual_review_tickers": manual_review_tickers[:10],
        "open_technical_debt": technical_debt,
        "next_recommended_action": next_action,
        "action_queue_count": len(queue.get("items") or []),
        "latest_supervisor_review": str(_latest_report("supervisor_review_*.json") or ""),
        "chart_watch_available": bool(chart_watch),
        "owner_profile_loaded": bool(owner),
        "research_only_note": RESEARCH_ONLY_NOTE,
        "system_usable_today": _system_usable_today(readiness, system_status, full_cycle),
    }
    return state


def _system_usable_today(
    readiness: Optional[Dict[str, Any]],
    system_status: Optional[Dict[str, Any]],
    full_cycle: Optional[Dict[str, Any]],
) -> bool:
    if readiness and readiness.get("dashboard_usable") is True:
        return True
    if system_status and str(system_status.get("overall_system_health") or "").upper() in ("PASS", "WARNING", "OK"):
        return True
    if full_cycle and full_cycle.get("pipeline_status") in ("PASS", "WARNING"):
        return True
    return bool(readiness or system_status or full_cycle)


def _pick_next_action(
    *,
    readiness: Optional[Dict[str, Any]],
    blocker: Optional[Dict[str, Any]],
    system_status: Optional[Dict[str, Any]],
    full_cycle: Optional[Dict[str, Any]],
    top5_status: Dict[str, Any],
    stale_warnings: List[str],
) -> Dict[str, Any]:
    if stale_warnings:
        return {
            "priority": "high",
            "action": "Refresh stale price data before ranking",
            "command": "python main.py datafill-run --tickers PLTR AMD NVDA META TSLA --safe",
            "reason": f"Stale data on {len(stale_warnings)} ticker(s)",
        }
    if not readiness:
        return {
            "priority": "high",
            "action": "Run readiness report",
            "command": "python main.py readiness-report",
            "reason": "No readiness report on file",
        }
    if not blocker:
        return {
            "priority": "medium",
            "action": "Generate blocker report",
            "command": "python main.py blocker-report --latest",
            "reason": "Blocker report missing",
        }
    if top5_status.get("qualified_count", 0) == 0 and top5_status.get("status") == "defensive_gates":
        return {
            "priority": "medium",
            "action": "Review blockers — gates are defensive (expected)",
            "command": "python main.py blocker-report --latest",
            "reason": "Top 5 empty due to evidence gates — review before forcing candidates",
        }
    fixes = (system_status or {}).get("next_highest_impact_fixes") or []
    if fixes:
        return {
            "priority": "medium",
            "action": fixes[0],
            "command": fixes[0] if fixes[0].startswith("python") else "python main.py system-status-report",
            "reason": "Highest-impact fix from system status",
        }
    if full_cycle and full_cycle.get("pipeline_status") not in ("PASS", "WARNING"):
        return {
            "priority": "high",
            "action": "Run safe full-cycle diagnostic",
            "command": "python main.py full-cycle-run --tickers PLTR AMD NVDA --safe --fast",
            "reason": "Pipeline status not PASS/WARNING",
        }
    return {
        "priority": "low",
        "action": "Run supervisor daily check",
        "command": "python main.py supervisor-daily --safe",
        "reason": "System appears stable — maintain with daily supervisor pass",
    }


def save_supervisor_state(state: Dict[str, Any]) -> Path:
    SUPERVISOR_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    SUPERVISOR_STATE_PATH.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
    return SUPERVISOR_STATE_PATH


def run_supervisor_status(*, persist: bool = True) -> Dict[str, Any]:
    state = build_supervisor_state()
    if persist:
        save_supervisor_state(state)
    state["status_label"] = "usable" if state.get("system_usable_today") else "needs_attention"
    return state


def format_supervisor_status_console(state: Dict[str, Any]) -> str:
    git = state.get("git") or {}
    dash = state.get("dashboard_readiness") or {}
    top5 = state.get("top5_status") or {}
    nxt = state.get("next_recommended_action") or {}
    lines = [
        "",
        f"🧭 ThesisIQ Supervisor — {state.get('project_name')}",
        f"Phase: {state.get('current_phase')} · Branch: {git.get('branch')} · Commit: {git.get('commit')}",
        f"System usable today: {'yes' if state.get('system_usable_today') else 'no'} · Status: {state.get('status_label', '—')}",
        f"Readiness: {dash.get('label')} ({dash.get('score')}) · Dashboard usable: {dash.get('dashboard_usable')}",
        f"Top 5 qualified: {top5.get('qualified_count', 0)} · Blocked: {top5.get('blocked_count', 0)}",
    ]
    blockers = state.get("latest_blockers") or []
    if blockers:
        lines.append("Top blockers:")
        for b in blockers[:5]:
            lines.append(f"  · {b}")
    stale = state.get("stale_data_warnings") or []
    if stale:
        lines.append(f"Stale data: {', '.join(stale[:5])}")
    lines.extend(
        [
            "",
            "Next action:",
            f"  → {nxt.get('action')}",
            f"  $ {nxt.get('command')}",
            f"  ({nxt.get('reason')})",
            "",
            state.get("research_only_note", "")[:100],
        ]
    )
    return "\n".join(lines)
