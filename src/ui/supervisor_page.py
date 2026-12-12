"""Phase 11.1 — polished supervisor presentation layer."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from src.ui.thesisiq_theme import badge, cmd_chip, esc, metric_card_html, page_shell

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def _read_report(name: str) -> Dict[str, Any]:
    path = REPORTS / name
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _safe_app_status() -> Dict[str, Any]:
    """Read cached deployment artifacts — avoid nested live checks during page render."""
    app_ready = _read_report("app_readiness_report_latest.json")
    system = _read_report("system_status_latest.json")
    if app_ready or system:
        blockers = app_ready.get("blockers") or app_ready.get("deployment_blockers") or []
        label = app_ready.get("deployment_label") or app_ready.get("readiness_label")
        if not label:
            label = "LAUNCH_READY" if not blockers else "DEGRADED"
        return {
            "deployment_label": label,
            "launch_readiness": app_ready.get("launch_ready") or app_ready.get("launch_readiness"),
            "env_check_status": app_ready.get("env_check_status") or system.get("env_status") or "—",
            "server_check_status": app_ready.get("server_check_status") or "—",
            "route_audit_status": app_ready.get("route_audit_status") or "—",
            "deployment_blockers": blockers,
            "pr_readiness_note": app_ready.get("pr_readiness_note")
            or "Run app-readiness-report and ship-mode-status for PR gate",
        }
    return {
        "deployment_label": "Report pending",
        "env_check_status": "—",
        "server_check_status": "—",
        "route_audit_status": "—",
        "pr_readiness_note": "Run python main.py app-readiness-report",
    }


def _safe_screenshot_readiness() -> Dict[str, Any]:
    """Prefer latest screenshot audit artifact over live nested route checks."""
    latest = sorted(REPORTS.glob("screenshot_readiness_*.json"), reverse=True)
    if latest:
        try:
            data = json.loads(latest[0].read_text(encoding="utf-8"))
            if data.get("readiness_label") or data.get("label"):
                return data
        except Exception:
            pass
    demo = _read_report("validation_dashboard_latest.json")
    label = demo.get("screenshot_readiness_label") or demo.get("demo_label")
    if label:
        return {"readiness_label": label}
    return {"readiness_label": "Run screenshot-readiness-check"}


def _safe_llm_status() -> str:
    try:
        from src.ai.llm_health import run_provider_health

        report = run_provider_health()
        if report.get("llm_enabled"):
            return "LLM enabled"
        return "Rules-only"
    except Exception:
        return "Rules-only"


def _li(items: List[Dict[str, Any]], key: str = "action") -> str:
    if not items:
        return "<li class='muted'>None</li>"
    return "".join(f"<li>{esc(i.get(key))}</li>" for i in items[:8])


def _warning_items(state: Dict[str, Any]) -> str:
    warnings: List[str] = []
    for b in state.get("latest_blockers") or []:
        warnings.append(str(b))
    for s in state.get("stale_data_warnings") or []:
        warnings.append(str(s))
    if state.get("manual_review_tickers"):
        warnings.append(f"Manual review: {', '.join(state['manual_review_tickers'][:5])}")
    if not warnings:
        return "<p class='muted'>No active warnings — system appears stable.</p>"
    return "<ul class='supervisor-list'>" + "".join(f"<li>{esc(w)}</li>" for w in warnings[:10]) + "</ul>"


def _queue_summary(items: List[Dict[str, Any]]) -> str:
    if not items:
        return "<p class='muted'>Queue empty.</p>"
    rows = []
    for item in items[:6]:
        rows.append(
            f"<li><strong>{esc(item.get('id') or item.get('action_id') or 'item')}</strong> — "
            f"{esc(item.get('title') or item.get('action') or item.get('summary') or '')}</li>"
        )
    return f"<ul class='supervisor-list'>{''.join(rows)}</ul>"


def _decision_summary(items: List[Dict[str, Any]]) -> str:
    if not items:
        return "<p class='muted'>No recent decisions logged.</p>"
    rows = []
    for d in items[:6]:
        rows.append(
            f"<li>{esc(d.get('type') or 'note')} — "
            f"{esc(str(d.get('summary') or d.get('title') or d.get('timestamp') or ''))}</li>"
        )
    return f"<ul class='supervisor-list'>{''.join(rows)}</ul>"


def _ops_status_icon(status: str) -> str:
    if status == "ok":
        return "✅"
    if status == "unconfigured":
        return "⚠️"
    return "❌"


def _render_system_operations_section(system_ops: Dict[str, Any]) -> str:
    checks = system_ops.get("checks") or []
    if not checks:
        return ""

    rows = []
    for check in checks:
        status = str(check.get("status") or "fail")
        icon = _ops_status_icon(status)
        name = esc(check.get("name"))
        detail = esc(check.get("detail"))
        row = (
            f'<div class="system-ops-row system-ops-{status}">'
            f'<div class="system-ops-head"><span class="system-ops-icon">{icon}</span>'
            f"<strong>{name}</strong></div>"
            f'<p class="muted system-ops-detail">{detail}</p>'
        )
        if status in ("fail", "unconfigured"):
            why = check.get("why")
            fix = check.get("fix")
            if why or fix:
                row += '<div class="system-ops-fix-block">'
                if why:
                    row += f"<p><strong>Why:</strong> {esc(why)}</p>"
                if fix:
                    row += f"<p><strong>How to fix:</strong> {esc(fix)}</p>"
                row += "</div>"
        row += "</div>"
        rows.append(row)

    overall = system_ops.get("overall") or "ok"
    return f"""
<section class="supervisor-section">
  <h2 class="section-title">System Operations Status</h2>
  <div class="card profile-card system-ops-card">
    <div class="chip-row" style="margin-bottom:12px">
      {badge(f"Overall: {esc(overall)}", "ok" if overall == "ok" else "warn" if overall == "warn" else "block")}
    </div>
    {''.join(rows)}
  </div>
</section>"""


def _render_supervision_hierarchy_section(hierarchy: Dict[str, Any], bob_audit: List[Dict[str, Any]]) -> str:
    if not hierarchy:
        return '<section class="supervisor-section"><h2>Supervision hierarchy</h2><p>No saved audit. Use Review saved evidence to inspect the analyst desks.</p></section>'
    bob = hierarchy.get("bob") or {}
    managers = hierarchy.get("managers") or []
    analysts = hierarchy.get("analysts") or []

    bob_status = bob.get("status") or "ok"
    bob_node = f"""
<div class="supervision-node supervision-node-bob supervision-status-{bob_status}">
  <div class="supervision-node-level">Level 3</div>
  <div class="supervision-node-title">{esc(bob.get('title') or 'Bob')}</div>
  <div class="supervision-node-sub">{esc(bob.get('subtitle') or 'Principal Supervisor')}</div>
  <p class="supervision-node-note">{esc(bob.get('headline') or '')}</p>
</div>"""

    manager_nodes = []
    for mgr in managers:
        mgr_status = mgr.get("status") or "ok"
        ticker_lines = []
        for row in mgr.get("tickers") or []:
            sym = esc(row.get("ticker"))
            if row.get("status") == "warn":
                ticker_lines.append(
                    f'<li class="supervision-ticker-warn">⚠ {esc(row.get("message") or sym)}</li>'
                )
            else:
                ticker_lines.append(f'<li class="supervision-ticker-ok">✓ {sym}</li>')
        warnings = mgr.get("warnings") or []
        warn_badge = badge(f"{len(warnings)} gap(s)", "warn") if warnings else badge("Clear", "ok")
        manager_nodes.append(
            f"""<div class="supervision-node supervision-node-manager supervision-status-{mgr_status}">
  <div class="supervision-node-level">Level 2</div>
  <div class="supervision-node-title">{esc(mgr.get('title'))}</div>
  <div class="chip-row">{warn_badge}</div>
  <ul class="supervision-ticker-list">{''.join(ticker_lines)}</ul>
</div>"""
        )

    analyst_nodes = []
    for desk in analysts:
        desk_status = desk.get("status") or "ok"
        analyst_nodes.append(
            f"""<div class="supervision-node supervision-node-analyst supervision-status-{desk_status}">
  <div class="supervision-node-level">Level 1</div>
  <div class="supervision-node-title">{esc(desk.get('title'))}</div>
  <p class="supervision-node-note">{esc(desk.get('note') or '')}</p>
</div>"""
        )

    bob_cards = []
    for item in bob_audit[:12]:
        fields = item.get("missing_fields") or []
        field_chips = "".join(f'<span class="badge badge-warn">{esc(f)}</span>' for f in fields[:6])
        bob_cards.append(
            f"""<article class="card profile-card bob-gap-card">
      <div class="chip-row" style="margin-bottom:10px">
        <strong class="bob-ticker-label">{esc(item.get('ticker'))}</strong>
      </div>
      <div class="chip-row bob-field-chips">{field_chips}</div>
      <h3 class="card-subtitle">Why</h3>
      <p class="bob-diagnostic">{esc(item.get('diagnostic'))}</p>
      <h3 class="card-subtitle">How to fix</h3>
      <p class="bob-prescription">{esc(item.get('prescription'))}</p>
    </article>"""
        )

    diagnostics_html = (
        f'<div class="grid-2 bob-gap-grid">{"".join(bob_cards)}</div>'
        if bob_cards
        else '<p class="muted">No ticker gaps — Bob audit clear.</p>'
    )

    return f"""
<section class="supervisor-section supervision-hierarchy-section">
  <h2 class="section-title">Supervision Hierarchy</h2>
  <div class="card profile-card supervision-org-card">
    <div class="supervision-org-chart">
      {bob_node}
      <div class="supervision-connector" aria-hidden="true">↓</div>
      <div class="supervision-level supervision-level-2">{''.join(manager_nodes)}</div>
      <div class="supervision-connector" aria-hidden="true">↓</div>
      <div class="supervision-level supervision-level-1">{''.join(analyst_nodes)}</div>
    </div>
  </div>
  <h3 class="section-title" style="margin-top:18px;font-size:16px">Bob — unified diagnostics</h3>
  {diagnostics_html}
</section>"""


def _render_auto_improve_section() -> str:
    from src.supervisor.auto_improver import load_improvement_cycle_cached
    from src.ui.thesisiq_theme import badge, cmd_chip, esc

    cycle = load_improvement_cycle_cached()
    from src.supervisor.continuous_improvement import improvement_status
    from src.supervisor.capability_watch import WATCH_PATH
    from src.supervisor.improvement_store import read_state

    maintenance = improvement_status()
    try:
        watch = read_state(WATCH_PATH)
    except (ValueError, OSError):
        watch = {"status": "state_error"}
    job_html = "".join(f"<li>{esc(j.get('job'))}: {esc(j.get('status'))}</li>" for j in maintenance.get("jobs", []))
    maintenance_html = f"""<h3 class="card-subtitle">Continuous improvement</h3>
    <p>Maintenance: <strong>{esc(maintenance.get('health'))}</strong> · Last completed: {esc(maintenance.get('last_completed_at') or 'not yet')}</p>
    <ul class="supervisor-list">{job_html}</ul>
    <p class="muted">AI release watch: {esc(watch.get('status') or 'not checked')} · Changes awaiting evaluation: {len(watch.get('pending_changes') or [])}</p>
    <p class="muted">The existing macOS job runs every four hours. Research repairs are measured; AI release changes require evaluation.</p>"""
    if not cycle:
        return f"""
<section class="supervisor-section">
  <h2 class="section-title">Auto-Improve</h2>
  <div class="card profile-card">
    {maintenance_html}
    <p class="muted">No auto-improve cycle on file — runs safe gap-fill for watchlist desks.</p>
    <div class="empty-actions">{cmd_chip("python main.py auto-improve --once --safe")}</div>
  </div>
</section>"""

    still = int(cycle.get("still_missing_count") or 0)
    improved = len(cycle.get("improved") or [])
    status_kind = "ok" if still == 0 else "warn"
    gaps_before = cycle.get("pre_scan_gap_total")
    gaps_after = cycle.get("post_scan_gap_total")
    dry = "yes" if cycle.get("dry_run") else "no"
    generated = esc(str(cycle.get("generated_at") or "—")[:19])

    next_steps = cycle.get("next_manual_steps") or []
    next_html = "".join(f"<li>{esc(s)}</li>" for s in next_steps[:4]) or "<li class='muted'>None</li>"

    return f"""
<section class="supervisor-section">
  <h2 class="section-title">Auto-Improve</h2>
  <div class="card profile-card">
    <div class="chip-row">
      {badge(f"Improved: {improved}", "ok" if improved else "neutral")}
      {badge(f"Still gapped: {still}", status_kind)}
      {badge(f"Safe: {'yes' if cycle.get('safe_mode') else 'no'}", "ok")}
      {badge(f"Dry-run: {dry}", "neutral")}
    </div>
    <p class="muted" style="margin-top:10px">Last cycle: {generated} · Gaps {gaps_before} → {gaps_after}</p>
    <p class="muted">Tickers scanned: {esc(cycle.get('ticker_count'))} · Universe: {esc(cycle.get('universe') or '—')}</p>
    {maintenance_html}
    <h3 class="card-subtitle">Next manual steps</h3>
    <ul class="supervisor-list">{next_html}</ul>
    <div class="empty-actions">{cmd_chip("python main.py auto-improve --once --safe")}</div>
  </div>
</section>"""


def _review_controls(payload):
    runtime = payload.get("runtime") or {}
    review = payload.get("review") or {}
    outcome = payload.get("cycle_outcome") or {}
    state = payload.get("state") or {}
    return f"""<section class="supervisor-section"><div class="card profile-card">
<h2>Supervisor control center</h2>
<p>Review engine: <strong>Rules only</strong> · Research scheduler: <strong>{esc(runtime.get('automation', 'unknown'))}</strong>
· Four-hour maintenance: <strong>{esc((runtime.get('maintenance') or {}).get('health', 'unknown'))}</strong>
· Review: <strong>{'running' if runtime.get('review_running') else 'idle'}</strong></p>
<p>LLM configured: {'yes' if runtime.get('llm_configured') else 'no'}. This review checks saved evidence; it does not call an LLM or run repairs.</p>
<p>Saved system state: {esc(state.get('generated_at') or 'not available')} · {esc(payload.get('state_freshness', 'unknown'))}</p>
<p>Evidence review: {esc(review.get('generated_at') or 'not run')} · {esc(payload.get('review_freshness', 'unknown'))}
· {esc(review.get('status') or 'not run')}</p>
<button id="supervisor-review-button" type="button">Review saved evidence</button>
<p id="supervisor-review-message" role="status" aria-live="polite"></p>
<h3>Last repair cycle — verified outcome</h3>
<p>{esc(outcome.get('status', 'not_run').replace('_', ' '))} · Actions attempted: {esc(outcome.get('actions_attempted', 0))}
· Net gaps resolved: {esc(outcome.get('net_gaps_resolved') if outcome.get('net_gaps_resolved') is not None else 'unknown')}
· Errors: {esc(outcome.get('errors', 0))}</p>
<p>Gaps: {esc(outcome.get('gaps_before'))} → {esc(outcome.get('gaps_after'))}. A completed action is not proof that a gap was fixed.</p>
</div></section><script src="/static/supervisor.js" defer></script>"""


def render_supervisor_panel_body(payload: Dict[str, Any]) -> str:
    """Render supervisor HTML fragment from build_supervisor_page_payload() output."""
    if not payload.get("available"):
        cmd = payload.get("suggested_command") or "python main.py supervisor-daily --safe"
        return f"""
<section class="hero-compact supervisor-hero">
  <h1 class="page-title">ARCA Supervisor</h1>
  <p class="page-subtitle">System health, AI mode, board sync, deployment readiness, and next actions.</p>
</section>
<div class="empty-state">
  <div class="empty-icon" aria-hidden="true">◇</div>
  <p class="empty-title">No supervisor review on file</p>
  <p class="empty-text">Run supervisor-daily to generate the action plan.</p>
  <div class="empty-actions">{cmd_chip(cmd)}</div>
</div>"""

    state = payload.get("state") or {}
    plan = payload.get("action_plan") or {}
    roadmap = payload.get("roadmap") or {}
    dash = state.get("dashboard_readiness") or {}
    nxt = state.get("next_recommended_action") or {}
    app_status = _safe_app_status()
    screenshot = _safe_screenshot_readiness()
    ai_mode = _safe_llm_status()

    health = state.get("system_health") or {}
    sys_ok = state.get("system_usable_today")
    health_label = str(health.get("overall") or ("OK" if sys_ok else "Needs attention"))
    research_mode = "Research-only"
    board_src = dash.get("board_source") or "—"
    board_at = dash.get("board_generated_at") or "—"
    screenshot_label = screenshot.get("readiness_label") or screenshot.get("label") or "Unknown"
    deploy_label = app_status.get("deployment_label") or "Unknown"

    def _status_kind(label: str) -> str:
        low = label.lower()
        if any(x in low for x in ("ready", "pass", "ok", "launch", "qualified")):
            return "ok"
        if any(x in low for x in ("warn", "degrad", "manual", "attention")):
            return "warn"
        if any(x in low for x in ("block", "fail", "missing")):
            return "block"
        return "neutral"

    status_row = f"""<div class="status-cards-row">
      {metric_card_html("System Health", health_label, "Pipeline & readiness", status=_status_kind(health_label))}
      {metric_card_html("Research Mode", research_mode, "No auto-execution", status="ok")}
      {metric_card_html("AI Mode", ai_mode, "Source-grounded evaluation", status="info" if "Rules" in ai_mode else "warn")}
      {metric_card_html("Board Sync", str(board_src), str(board_at)[:19], status="neutral")}
      {metric_card_html("Screenshot Readiness", screenshot_label.replace("_", " "), "Demo capture gate", status=_status_kind(screenshot_label))}
      {metric_card_html("Deployment", deploy_label.replace("_", " "), "Launch & env checks", status=_status_kind(deploy_label))}
    </div>"""

    prop_lines = "".join(
        f"<li>{esc(p.get('proposal_id'))} [{esc(p.get('status'))}] {esc(p.get('title'))}</li>"
        for p in (payload.get("upgrade_proposals") or [])
    ) or "<li class='muted'>None — run ai-upgrade-scout</li>"

    review_path = state.get("latest_supervisor_review") or ""
    review_note = esc(review_path.split("/")[-1]) if review_path else "No review file"

    from src.ui.desk_inspection_panel import render_supervisor_desk_summary

    desk_section = render_supervisor_desk_summary(payload.get("desk_inspection_summary") or {})
    system_ops_section = _render_system_operations_section(payload.get("system_operations") or {})
    hierarchy_section = _render_supervision_hierarchy_section(
        payload.get("supervision_hierarchy") or {},
        payload.get("bob_audit") or [],
    )

    body = f"""
<section class="hero-compact supervisor-hero">
  <h1 class="page-title">ARCA Supervisor</h1>
  <p class="page-subtitle">System health, AI mode, board sync, deployment readiness, and next actions.</p>
  <div class="chip-row">
    {badge(f"Phase {esc(roadmap.get('current_phase') or state.get('current_phase') or '—')}", "info")}
    {badge(f"Usable today: {'yes' if sys_ok else 'no'}", "ok" if sys_ok else "warn")}
    {badge(str(dash.get('label') or 'Readiness —'), _status_kind(str(dash.get('label') or '')))}
  </div>
</section>
{status_row}

{system_ops_section}

{hierarchy_section}

<section class="supervisor-section">
  <h2 class="section-title">Health Summary</h2>
  <div class="grid-2">
    <div class="card profile-card">
      <p>Top blocker: <strong>{esc((state.get('latest_blockers') or ['—'])[0])}</strong></p>
      <p class="muted">Top 5 qualified: {esc((state.get('top5_status') or {}).get('qualified_count', 0))} ·
      Blocked: {esc((state.get('top5_status') or {}).get('blocked_count', 0))}</p>
      <p class="muted">Last full cycle: {esc(state.get('last_full_cycle_run') or '—')}</p>
    </div>
    <div class="card profile-card">
      <p>{esc(state.get('research_only_note') or 'Research-only oversight — no auto-execution.')}</p>
      <p class="muted">Chart watch: {'available' if state.get('chart_watch_available') else 'not loaded'}</p>
    </div>
  </div>
</section>

<section class="supervisor-section">
  <h2 class="section-title">Active Warnings</h2>
  <div class="card profile-card">{_warning_items(state)}</div>
</section>

{_render_auto_improve_section()}

<section class="supervisor-section">
  <h2 class="section-title">Next Recommended Actions</h2>
  <div class="grid-2">
    <div class="card profile-card">
      <p><strong>{esc(nxt.get('action') or 'Run supervisor daily check')}</strong></p>
      <p class="muted">{esc(nxt.get('reason') or '')}</p>
      <div class="empty-actions">{cmd_chip(nxt.get('command') or 'python main.py supervisor-daily --safe')}</div>
    </div>
    <div class="card profile-card">
      <h3 class="card-subtitle">Do now</h3>
      <ul class="supervisor-list">{_li(plan.get('do_now') or [])}</ul>
      <h3 class="card-subtitle">Do next</h3>
      <ul class="supervisor-list">{_li(plan.get('do_next') or [])}</ul>
    </div>
  </div>
</section>

<section class="supervisor-section">
  <h2 class="section-title">Supervisor Queue / Logs</h2>
  <div class="grid-2">
    <div class="card profile-card">
      <h3 class="card-subtitle">Action queue ({esc(len(payload.get('action_queue') or []))})</h3>
      {_queue_summary(payload.get("action_queue") or [])}
    </div>
    <div class="card profile-card">
      <h3 class="card-subtitle">Decision log</h3>
      {_decision_summary(payload.get("decision_log") or [])}
      <details class="supervisor-details">
        <summary>Latest review file</summary>
        <p class="muted">{review_note}</p>
      </details>
    </div>
  </div>
</section>

<section class="supervisor-section">
  <h2 class="section-title">Desk Inspection</h2>
  {desk_section}
</section>

<section class="supervisor-section">
  <h2 class="section-title">Deployment Readiness</h2>
  <div class="card profile-card">
    <div class="chip-row">
      {badge(f"Deploy: {esc(deploy_label)}", _status_kind(deploy_label))}
      {badge(f"Env: {esc(app_status.get('env_check_status') or '—')}", _status_kind(str(app_status.get('env_check_status') or '')))}
      {badge(f"Server: {esc(app_status.get('server_check_status') or '—')}", _status_kind(str(app_status.get('server_check_status') or '')))}
      {badge(f"Routes: {esc(app_status.get('route_audit_status') or '—')}", _status_kind(str(app_status.get('route_audit_status') or '')))}
    </div>
    <p class="muted" style="margin-top:12px">{esc(app_status.get('pr_readiness_note') or '')}</p>
  </div>
</section>

<section class="supervisor-section">
  <h2 class="section-title">AI / Assistant Status</h2>
  <div class="grid-2">
    <div class="card profile-card">
      <p><strong>Mode:</strong> {esc(ai_mode)}</p>
      <p class="muted">LLM disabled by default — rules-only evaluation with evidence gates.</p>
    </div>
    <div class="card profile-card">
      <h3 class="card-subtitle">Upgrade proposals</h3>
      <ul class="supervisor-list">{prop_lines}</ul>
    </div>
  </div>
</section>

<section class="supervisor-section">
  <div class="card profile-card safety-card">
    <p class="muted">No auto-implement · No broker execution · No gate override · Implementation gate required</p>
  </div>
</section>"""
    return _review_controls(payload) + body


def render_supervisor_page(payload: Dict[str, Any]) -> str:
    """Render full supervisor page from build_supervisor_page_payload() output."""
    return page_shell("ARCA Supervisor", render_supervisor_panel_body(payload), nav_active="supervisor")
