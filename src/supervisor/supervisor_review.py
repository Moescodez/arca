"""SUPERVISOR1 — read latest reports and produce supervisor review."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from configs.supervisor import REPORTS_DIR, RESEARCH_ONLY_NOTE
from src.supervisor.supervisor_state import build_supervisor_state, get_git_info, load_owner_profile


def _read_json(path: Optional[Path]) -> Optional[Dict[str, Any]]:
    if not path or not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _latest(pattern: str) -> Optional[Path]:
    files = sorted(REPORTS_DIR.glob(pattern), reverse=True)
    return files[0] if files else None


def _collect_report_snapshots() -> Dict[str, Any]:
    keys = {
        "system_status": ["system_status_latest.json", "system_status_*.json"],
        "readiness": ["readiness_report_latest.json", "readiness_report_*.json"],
        "blocker": ["blocker_report_latest.json", "blocker_report_*.json"],
        "dashboard_audit": ["dashboard_audit_*.json"],
        "full_cycle": ["full_cycle_latest.json", "full_cycle_run_*.json"],
        "chart_watch": ["chart_watch_latest.json", "chart_watch_batch_*.json"],
        "ai_upgrade_scout": ["ai_upgrade_scout_*.json"],
    }
    out: Dict[str, Any] = {}
    for name, patterns in keys.items():
        payload = None
        path = None
        for pat in patterns:
            p = REPORTS_DIR / pat if "*" not in pat else _latest(pat)
            if isinstance(p, Path) and p.name == pat:
                path = p
            elif isinstance(p, Path):
                path = p
            else:
                path = _latest(pat)
            payload = _read_json(path)
            if payload:
                break
        out[name] = {
            "available": payload is not None,
            "path": str(path) if path else None,
            "summary": _summarize_report(name, payload),
        }
    return out


def _summarize_report(name: str, payload: Optional[Dict[str, Any]]) -> str:
    if not payload:
        return "missing — run the corresponding command"
    if name == "readiness":
        return f"{payload.get('readiness_label')} ({payload.get('overall_readiness')})"
    if name == "blocker":
        groups = payload.get("blocker_groups") or []
        top = groups[0].get("group") if groups and isinstance(groups[0], dict) else payload.get("summary")
        return str(top or "blockers on file")
    if name == "system_status":
        return str(payload.get("overall_system_health") or payload.get("summary") or "status on file")
    if name == "dashboard_audit":
        return f"pipeline={payload.get('pipeline_status')} routes_ok={payload.get('routes_ok')}"
    if name == "full_cycle":
        return f"pipeline={payload.get('pipeline_status')} promoted={payload.get('top5_promoted_count', '—')}"
    if name == "chart_watch":
        return str(payload.get("summary") or "chart watch on file")
    if name == "ai_upgrade_scout":
        items = payload.get("recommendations") or []
        return f"{len(items)} upgrade notes"
    return "available"


def run_supervisor_review(*, latest: bool = True) -> Dict[str, Any]:
    """Aggregate latest operational reports — research-only supervisor review."""
    state = build_supervisor_state()
    owner = load_owner_profile()
    reports = _collect_report_snapshots()
    git = get_git_info()

    drift_warnings: List[str] = []
    if state.get("top5_status", {}).get("qualified_count", 0) == 0:
        drift_warnings.append("Top 5 empty — verify this is gate-driven, not data failure")
    if not reports.get("readiness", {}).get("available"):
        drift_warnings.append("Missing readiness report — dashboard usefulness unclear")
    if git.get("dirty"):
        drift_warnings.append(f"Dirty git tree ({len(git.get('dirty_files') or [])} files) — stabilize before big changes")

    review = {
        "title": "ThesisIQ Supervisor Review",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "project_name": state.get("project_name"),
        "git": git,
        "supervisor_state": state,
        "owner_priorities": owner.get("decision_preferences") or {},
        "reports": reports,
        "drift_warnings": drift_warnings,
        "chart_watcher_note": "CHART-WATCHER1 MVP complete — advanced pattern backtests marked Later/Prototype",
        "supervisor_verdict": _verdict(state, reports, drift_warnings),
        "recommended_commands": _recommended_commands(state, reports),
        "research_only_note": RESEARCH_ONLY_NOTE,
    }
    paths = write_supervisor_review_report(review)
    review["report_paths"] = paths
    return review


def _verdict(state: Dict[str, Any], reports: Dict[str, Any], drift: List[str]) -> str:
    if not state.get("system_usable_today"):
        return "needs_attention"
    if drift:
        return "stable_with_warnings"
    if state.get("top5_status", {}).get("qualified_count", 0) == 0:
        return "stable_defensive_gates"
    return "stable"


def _recommended_commands(state: Dict[str, Any], reports: Dict[str, Any]) -> List[str]:
    cmds = []
    nxt = state.get("next_recommended_action") or {}
    if nxt.get("command"):
        cmds.append(nxt["command"])
    if not reports.get("blocker", {}).get("available"):
        cmds.append("python main.py blocker-report --latest")
    if not reports.get("readiness", {}).get("available"):
        cmds.append("python main.py readiness-report")
    cmds.append("python main.py supervisor-plan")
    return list(dict.fromkeys(cmds))[:6]


def write_supervisor_review_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS_DIR / f"supervisor_review_{ts}.json"
    md_path = REPORTS_DIR / f"supervisor_review_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    latest = REPORTS_DIR / "supervisor_review_latest.json"
    latest.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        f"# {payload.get('title')}",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**Verdict:** {payload.get('supervisor_verdict')}",
        "",
        payload.get("research_only_note", ""),
        "",
        "## System snapshot",
        "",
        f"- Phase: {payload.get('supervisor_state', {}).get('current_phase')}",
        f"- Usable today: {payload.get('supervisor_state', {}).get('system_usable_today')}",
        f"- Readiness: {(payload.get('supervisor_state', {}).get('dashboard_readiness') or {}).get('label')}",
        "",
        "## Reports read",
        "",
    ]
    for name, block in (payload.get("reports") or {}).items():
        lines.append(f"- **{name}**: {block.get('summary')} ({'ok' if block.get('available') else 'missing'})")
    if payload.get("drift_warnings"):
        lines.extend(["", "## Drift warnings", ""])
        for w in payload["drift_warnings"]:
            lines.append(f"- {w}")
    lines.extend(["", "## Recommended commands", ""])
    for cmd in payload.get("recommended_commands") or []:
        lines.append(f"```bash\n{cmd}\n```")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "latest": str(latest)}


def format_supervisor_review_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        f"📋 Supervisor Review — verdict: {payload.get('supervisor_verdict')}",
    ]
    for name, block in (payload.get("reports") or {}).items():
        flag = "✅" if block.get("available") else "⚠️"
        lines.append(f"   {flag} {name}: {block.get('summary')}")
    for w in payload.get("drift_warnings") or []:
        lines.append(f"   ⚠️  {w}")
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"   📄 {paths['markdown']}")
    return "\n".join(lines)
