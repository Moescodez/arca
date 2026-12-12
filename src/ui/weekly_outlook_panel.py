"""Weekly Outlook — iOS-inspired research scenario panel."""

from __future__ import annotations

from typing import Any, Dict, List

from src.ui.thesisiq_theme import badge, cmd_chip, empty_state, esc


def _verdict_kind(verdict: str) -> str:
    return {
        "ALIGNED": "ok",
        "MIXED": "warn",
        "CONFLICT": "block",
    }.get(verdict, "neutral")


def _verdict_status(verdict: str) -> str:
    return {
        "ALIGNED": "ok",
        "MIXED": "warn",
        "CONFLICT": "block",
        "INSUFFICIENT": "info",
    }.get(verdict, "info")


def _scenario_metrics(display: Dict[str, Any]) -> str:
    cards: List[str] = []
    for item in display.get("scenarios") or []:
        key = item.get("key") or "base"
        cards.append(
            f"""<div class="scenario-metric scenario-metric-{key}">
              <div class="scenario-metric-label">{esc(item.get("label"))}</div>
              <div class="scenario-metric-value">${item.get("price", 0):.2f}</div>
              <div class="scenario-metric-delta">{esc(item.get("pct_label"))}</div>
            </div>"""
        )
    if not cards:
        return ""
    return f'<div class="scenario-metrics">{"".join(cards)}</div>'


def _chart_legend() -> str:
    items = [
        ("legend-hist", "Recent price"),
        ("legend-base", "Base path"),
        ("legend-bull", "Bull band"),
        ("legend-bear", "Bear band"),
        ("legend-band", "Scenario range"),
    ]
    return "".join(
        f'<span class="weekly-legend-item"><span class="weekly-legend-dot {cls}"></span>{esc(lbl)}</span>'
        for cls, lbl in items
    )


def _supervisor_card(sup: Dict[str, Any], display: Dict[str, Any], *, compact: bool) -> str:
    verdict = sup.get("verdict") or "INSUFFICIENT"
    v_kind = _verdict_kind(verdict)
    v_status = _verdict_status(verdict)
    headline = display.get("headline") or sup.get("headline") or "Supervisor review pending"
    bullets = display.get("supervisor_bullets") or sup.get("bullets") or []

    bullet_html = ""
    if not compact and bullets:
        bullet_html = (
            '<ul class="weekly-checklist">'
            + "".join(f"<li>{esc(b)}</li>" for b in bullets[:5])
            + "</ul>"
        )
    elif compact and bullets:
        bullet_html = f'<p class="weekly-supervisor-lead">{esc(bullets[0])}</p>'

    detail = ""
    if not compact and sup.get("summary"):
        detail = f'<details class="weekly-supervisor-details"><summary>Full supervisor log</summary><pre class="supervisor-log">{esc(sup.get("summary"))}</pre></details>'

    return f"""<div class="weekly-supervisor-card status-{v_status}">
      <div class="weekly-supervisor-top">
        <div class="weekly-supervisor-icon" aria-hidden="true"></div>
        <div>
          <div class="weekly-supervisor-kicker">AI supervisor · rules-first</div>
          <h4 class="weekly-supervisor-title">{esc(headline)}</h4>
        </div>
      </div>
      <div class="chip-row weekly-supervisor-badges">
        {badge(verdict.replace("_", " "), v_kind)}
        {badge(f"Confidence · {sup.get('confidence') or 'low'}", "info")}
        {badge("Research-only", "research")}
      </div>
      {bullet_html}
      {detail}
    </div>"""


def _eval_cards(ev: Dict[str, Any]) -> str:
    tech = ev.get("technical_summary") or ev.get("technical_bias") or "—"
    fund = ev.get("fundamental_summary") or ev.get("fundamental_tilt") or "—"
    return f"""<div class="weekly-eval-grid">
      <div class="weekly-eval-card weekly-eval-tech">
        <div class="weekly-eval-kicker">Technical</div>
        <p>{esc(tech)}</p>
      </div>
      <div class="weekly-eval-card weekly-eval-fund">
        <div class="weekly-eval-kicker">Fundamental</div>
        <p>{esc(fund)}</p>
      </div>
    </div>"""


def _nav_link(sym: str, *, compact: bool) -> str:
    if not compact:
        return ""
    return f"""<a class="weekly-nav-link" href="/research/ticker/{esc(sym)}?tab=weekly_outlook">
      <span>Open Weekly Outlook</span>
      <span class="weekly-nav-chevron" aria-hidden="true">›</span>
    </a>"""


def render_weekly_outlook_panel(payload: Dict[str, Any], *, compact: bool = False) -> str:
    """Render polished week-ahead scenario section for overview or dedicated tab."""
    wo = payload.get("weekly_outlook") or {}
    sym = payload.get("ticker") or "TICKER"
    chart = wo.get("chart") or {}
    sup = wo.get("supervisor") or {}
    ev = wo.get("evaluation") or {}
    display = wo.get("display") or {}
    hist = wo.get("scenario_history") or {}
    cmd = wo.get("refresh_command") or f"python main.py weekly-expectancy --ticker {sym}"

    hero_cls = "weekly-hero weekly-hero-compact" if compact else "weekly-hero"
    title = "Week ahead" if compact else "Weekly Outlook"
    sub = display.get("subheadline") or "Research scenario from desk data — not a forecast."
    range_label = display.get("range_label") or "—"
    current = display.get("current_price_label") or "—"

    hero = f"""<div class="{hero_cls}">
      <div class="weekly-hero-copy">
        <h3 class="weekly-hero-title">{esc(title)}</h3>
        <p class="weekly-hero-sub">{esc(sub)}</p>
        <div class="chip-row" style="margin-top:8px">
          {badge(f"History · {hist.get('snapshot_count', 0)} snapshots", "info") if hist.get('snapshot_count') else badge("History · none yet", "neutral")}
        </div>
      </div>
      <div class="weekly-hero-meta">
        <div class="weekly-range-pill">
          <span class="weekly-range-label">5-session band</span>
          <span class="weekly-range-value">{esc(range_label)}</span>
        </div>
        <div class="weekly-spot-pill">
          <span class="weekly-range-label">Spot</span>
          <span class="weekly-range-value">{esc(current)}</span>
        </div>
      </div>
    </div>"""

    metrics = _scenario_metrics(display)

    if chart.get("status") == "ok" and chart.get("chart_html"):
        chart_block = f"""<div class="chart-panel-card profile-card weekly-chart-card">
  <div class="chart-panel-header weekly-chart-header">
    <div>
      <h3 class="chart-panel-title">Scenario paths</h3>
      <p class="muted weekly-chart-caption">Historical close plus forward research bands</p>
    </div>
  </div>
  <div class="chart-panel-body chart-panel weekly-chart-body">{chart["chart_html"]}</div>
  <div class="weekly-legend">{_chart_legend()}</div>
  <div class="chart-panel-footer">
    <p class="muted chart-source-line">{esc(wo.get("disclaimer") or "")}</p>
    <div class="empty-actions">{cmd_chip(cmd)}</div>
  </div>
</div>"""
    else:
        chart_block = empty_state(
            chart.get("message") or "Weekly scenario chart not loaded",
            title="Scenario chart unavailable",
            load_command=cmd,
            source_status=wo.get("source_status") or "missing",
            why_matters="Refresh OHLCV and risk plan to render the week-ahead band.",
            blocks="Other research tabs remain available.",
            ticker=sym,
        )

    supervisor = _supervisor_card(sup, display, compact=compact)
    eval_block = "" if compact else _eval_cards(ev)
    nav = _nav_link(sym, compact=compact)

    return f"""<section class="weekly-outlook-section{" weekly-outlook-compact" if compact else ""}">
  {hero}
  {metrics}
  {chart_block}
  {supervisor}
  {eval_block}
  {nav}
</section>"""


def render_weekly_outlook_extras(payload: Dict[str, Any]) -> str:
    """Traced inputs + supervisor checks for the full tab."""
    wo = payload.get("weekly_outlook") or {}
    inputs = wo.get("inputs_used") or {}
    checks = wo.get("supervisor") or {}
    rows = "".join(
        f"<tr><td>{esc(k.replace('_', ' ').title())}</td><td>{esc(str(v))}</td></tr>"
        for k, v in inputs.items()
    )
    check_items = checks.get("checks") or checks.get("bullets") or []
    checklist = "".join(f'<li><span class="weekly-check-icon" aria-hidden="true">✓</span>{esc(c)}</li>' for c in check_items)

    return f"""
    <div class="weekly-extras">
      <div class="table-panel weekly-input-panel">
        <div class="table-toolbar"><strong>Evidence traced</strong><span class="muted">Sources behind this scenario</span></div>
        <div class="table-wrap"><table><thead><tr><th>Input</th><th>Source</th></tr></thead>
        <tbody>{rows or '<tr><td colspan="2" class="muted">No traced inputs</td></tr>'}</tbody></table></div>
      </div>
      <div class="weekly-checks-panel profile-card">
        <h4>Supervisor checks</h4>
        <ul class="weekly-checklist weekly-checklist-full">{checklist or '<li class="muted">No additional checks recorded</li>'}</ul>
      </div>
    </div>"""
