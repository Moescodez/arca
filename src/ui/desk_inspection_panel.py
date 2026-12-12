"""Desk Inspection card — compact analyst desk status for ticker + supervisor views."""

from __future__ import annotations

import json
from typing import Any, Dict, List

from src.ui.thesisiq_theme import badge, cmd_chip, esc


def _desk_badge(status: str) -> str:
    kind = {"present": "ok", "weak": "warn", "missing": "block"}.get(status, "neutral")
    label = {"present": "Present", "weak": "Weak", "missing": "Missing"}.get(status, status)
    return badge(label, kind)


def _prob_badge(detail: Dict[str, Any]) -> str:
    prob = detail.get("probability_display") or "—"
    tier = detail.get("confidence_tier") or "none"
    kind = {"high": "ok", "medium": "info", "low": "warn", "none": "neutral"}.get(tier, "neutral")
    return badge(f"{prob} backtest", kind)


def render_desk_detail_modal_shell() -> str:
    return """<div id="deskDetailModal" class="desk-detail-modal" hidden aria-hidden="true">
  <div class="desk-detail-backdrop" data-desk-close="1"></div>
  <div class="desk-detail-panel profile-card" role="dialog" aria-modal="true" aria-labelledby="deskDetailTitle">
    <button type="button" class="desk-detail-close" data-desk-close="1" aria-label="Close">×</button>
    <p class="desk-detail-kicker muted">Research-only · backtest-derived probability</p>
    <h3 id="deskDetailTitle" class="desk-detail-title">Desk detail</h3>
    <div class="desk-detail-prob-row">
      <span class="desk-detail-prob-label">Historical probability</span>
      <span id="deskDetailProb" class="desk-detail-prob-value">—</span>
    </div>
    <p id="deskDetailBasis" class="muted desk-detail-basis"></p>
    <div class="desk-detail-section">
      <h4>Analysis</h4>
      <p id="deskDetailAnalysis"></p>
    </div>
    <div class="desk-detail-section">
      <h4>Reasoning</h4>
      <p id="deskDetailReasoning" class="muted"></p>
    </div>
    <div class="desk-detail-actions">
      <a id="deskDetailTabLink" class="btn-tv-outline" href="#">Open full tab →</a>
      <span id="deskDetailCmd"></span>
    </div>
  </div>
</div>"""


def render_desk_detail_script(details: Dict[str, Any]) -> str:
    payload = json.dumps(details, default=str).replace("</", "<\\/")
    return f"""<script>
(function() {{
  const DETAILS = {payload};
  const modal = document.getElementById('deskDetailModal');
  if (!modal) return;
  const title = document.getElementById('deskDetailTitle');
  const prob = document.getElementById('deskDetailProb');
  const basis = document.getElementById('deskDetailBasis');
  const analysis = document.getElementById('deskDetailAnalysis');
  const reasoning = document.getElementById('deskDetailReasoning');
  const tabLink = document.getElementById('deskDetailTabLink');
  const cmd = document.getElementById('deskDetailCmd');

  function openDetail(key) {{
    const d = DETAILS[key];
    if (!d) return;
    title.textContent = d.label || key;
    prob.textContent = d.probability_display || '—';
    prob.className = 'desk-detail-prob-value prob-' + (d.confidence_tier || 'none');
    const sample = d.sample_size ? (' · n=' + d.sample_size) : '';
    basis.textContent = (d.probability_basis || 'Backtest basis') + sample;
    analysis.textContent = d.analysis || '—';
    reasoning.textContent = d.reasoning || '—';
    tabLink.href = d.tab_link || '#';
    cmd.innerHTML = d.fix_command
      ? '<code class="cmd-chip">' + d.fix_command.replace(/</g, '&lt;') + '</code>'
      : '';
    modal.hidden = false;
    modal.setAttribute('aria-hidden', 'false');
    document.body.classList.add('desk-modal-open');
  }}

  function closeDetail() {{
    modal.hidden = true;
    modal.setAttribute('aria-hidden', 'true');
    document.body.classList.remove('desk-modal-open');
  }}

  document.querySelectorAll('[data-desk-detail]').forEach(function(el) {{
    el.addEventListener('click', function() {{
      openDetail(el.getAttribute('data-desk-detail'));
    }});
    el.addEventListener('keydown', function(ev) {{
      if (ev.key === 'Enter' || ev.key === ' ') {{
        ev.preventDefault();
        openDetail(el.getAttribute('data-desk-detail'));
      }}
    }});
  }});

  modal.querySelectorAll('[data-desk-close]').forEach(function(el) {{
    el.addEventListener('click', closeDetail);
  }});
  document.addEventListener('keydown', function(ev) {{
    if (ev.key === 'Escape' && !modal.hidden) closeDetail();
  }});
}})();
</script>"""


def _collect_detail_map(inspection: Dict[str, Any], extra: Dict[str, Any] | None = None) -> Dict[str, Any]:
    out: Dict[str, Any] = dict(extra or {})
    for d in inspection.get("desks") or []:
        key = d.get("key")
        detail = d.get("detail")
        if key and detail:
            out[key] = detail
    return out


def render_desk_inspection_card(
    inspection: Dict[str, Any],
    *,
    compact: bool = False,
    extra_details: Dict[str, Any] | None = None,
    include_modal: bool = True,
) -> str:
    """Render Desk Inspection card from inspect_ticker_desks() payload."""
    if not inspection or not inspection.get("desks"):
        sym = inspection.get("ticker") or "TICKER"
        cmd = inspection.get("refresh_command") or f"python main.py ticker-refresh --ticker {sym} --safe"
        return f"""<div class="desk-inspection-card profile-card">
  <div class="desk-inspection-header">
    <h3 class="card-subtitle">Desk Inspection</h3>
    <span class="muted desk-inspection-kicker">Rules-only · no API key</span>
  </div>
  <p class="muted">Desk data not loaded — refresh ticker research first.</p>
  <div class="empty-actions">{cmd_chip(cmd)}</div>
</div>"""

    sym = inspection.get("ticker") or ""
    overall = inspection.get("overall_status") or "partial"
    overall_kind = {
        "complete": "ok",
        "partial": "info",
        "incomplete": "warn",
        "needs_work": "block",
    }.get(overall, "neutral")

    desk_rows: List[str] = []
    for d in inspection.get("desks") or []:
        key = d.get("key") or ""
        detail = d.get("detail") or {}
        note = f'<span class="desk-inspection-note">{esc(d.get("note") or "")}</span>' if d.get("note") else ""
        prob_line = _prob_badge(detail) if detail.get("probability_pct") is not None else ""
        desk_rows.append(
            f"""<button type="button" class="desk-inspection-row desk-inspection-clickable"
  data-desk-detail="{esc(key)}" aria-label="View {esc(d.get('label'))} analysis">
  <span class="desk-inspection-label">{esc(d.get("label"))}</span>
  {_desk_badge(d.get("status") or "missing")}
  {prob_line}
  {note}
  <span class="desk-inspection-hint muted">Click for analysis</span>
</button>"""
        )

    actions_html = ""
    actions = inspection.get("missing_actions") or []
    if actions and not compact:
        action_items = "".join(
            f'<li><span class="muted">{esc(a.get("desk"))}</span> — {cmd_chip(a.get("command") or "")}</li>'
            for a in actions[:4]
        )
        actions_html = f"""<div class="desk-inspection-actions">
  <p class="desk-inspection-actions-title muted">What's missing</p>
  <ul class="desk-inspection-action-list">{action_items}</ul>
</div>"""

    score = inspection.get("score")
    max_score = inspection.get("max_score")
    score_line = ""
    if score is not None and max_score:
        score_line = f'<span class="muted">{score}/{max_score} desk points</span>'

    detail_map = _collect_detail_map(inspection, extra_details)
    modal = render_desk_detail_modal_shell() if include_modal else ""
    script = render_desk_detail_script(detail_map) if include_modal else ""

    return f"""<div class="desk-inspection-card profile-card status-{overall_kind}">
  <div class="desk-inspection-header">
    <div>
      <h3 class="card-subtitle">Desk Inspection</h3>
      <p class="muted desk-inspection-kicker">Click any desk for backtest probability · rules-first</p>
    </div>
    <div class="desk-inspection-meta">
      {badge(overall.replace("_", " ").title(), overall_kind)}
      {score_line}
    </div>
  </div>
  <div class="desk-inspection-grid">{"".join(desk_rows)}</div>
  {actions_html}
  {modal}
  {script}
</div>"""


def render_supervisor_desk_summary(summary: Dict[str, Any]) -> str:
    """Compact site-wide desk inspection table for supervisor page."""
    if not summary or not summary.get("tickers"):
        cmd = summary.get("next_command") or "python main.py desk-inspection --universe core_watchlist"
        return f"""<div class="card profile-card">
  <h3 class="card-subtitle">Desk Inspection</h3>
  <p class="muted">No desk inspection data — run universe scan.</p>
  <div class="empty-actions">{cmd_chip(cmd)}</div>
</div>"""

    rows = []
    desk_total = len(summary.get("desk_keys") or ()) or 6
    for r in summary.get("tickers") or []:
        status = r.get("overall_status") or "—"
        kind = {
            "complete": "ok",
            "partial": "info",
            "incomplete": "warn",
            "needs_work": "block",
            "no_record": "block",
        }.get(status, "neutral")
        gap = r.get("top_gap") or "—"
        rows.append(
            f"""<tr>
  <td><a href="/research/ticker/{esc(r.get('ticker'))}">{esc(r.get('ticker'))}</a></td>
  <td>{badge(status.replace("_", " "), kind)}</td>
  <td>{r.get('present_count', 0)}/{desk_total}</td>
  <td class="muted">{esc(str(gap))}</td>
</tr>"""
        )

    cmd = summary.get("next_command") or ""
    return f"""<div class="card profile-card desk-inspection-summary">
  <div class="desk-inspection-header">
    <div>
      <h3 class="card-subtitle">Desk Inspection</h3>
      <p class="muted">Site-wide analyst desk coverage · {summary.get('complete_count', 0)} complete · {summary.get('incomplete_count', 0)} need work</p>
    </div>
    {badge("Rules-only", "research")}
  </div>
  <div class="table-wrap">
    <table class="desk-inspection-table">
      <thead><tr><th>Ticker</th><th>Status</th><th>Desks</th><th>Top gap</th></tr></thead>
      <tbody>{"".join(rows)}</tbody>
    </table>
  </div>
  <div class="empty-actions">{cmd_chip(cmd)}</div>
</div>"""
