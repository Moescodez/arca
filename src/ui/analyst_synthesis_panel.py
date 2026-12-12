"""Historical Pattern Thesis panel — iOS-inspired analyst synthesis UI."""

from __future__ import annotations

from typing import Any, Dict, List

from src.ui.thesisiq_theme import badge, cmd_chip, empty_state, esc


def _verdict_kind(verdict: str) -> str:
    return {
        "GROUNDED": "ok",
        "PARTIAL": "warn",
        "INSUFFICIENT": "info",
        "BLOCKED": "block",
    }.get(verdict, "neutral")


def _evidence_chips(proof: List[Dict[str, Any]]) -> str:
    chips = []
    for p in proof[:6]:
        dep = p.get("dependability") or "—"
        kind = "ok" if str(dep).upper() in ("DEPENDABLE", "DEVELOPING") else "info"
        chips.append(badge(f"{p.get('claim', '')[:36]}…" if len(str(p.get("claim"))) > 36 else p.get("claim"), kind))
    return f'<div class="chip-row synthesis-evidence-chips">{"".join(chips) or badge("No citations", "neutral")}</div>'


def _causal_list(links: List[Dict[str, Any]]) -> str:
    if not links:
        return '<p class="muted">No causal links derived from desk artifacts yet.</p>'
    items = []
    for link in links[:6]:
        conf = link.get("confidence") or "low"
        items.append(
            f"""<div class="synthesis-causal-row">
  <div class="synthesis-causal-cause">{esc(link.get("cause"))}</div>
  <div class="synthesis-causal-arrow" aria-hidden="true">→</div>
  <div class="synthesis-causal-effect">{esc(link.get("effect"))}</div>
  <div class="synthesis-causal-meta muted">{esc(link.get("evidence_source"))} · {esc(conf)}</div>
</div>"""
        )
    return f'<div class="synthesis-causal-grid">{"".join(items)}</div>'


def _thesis_sections(doc: Dict[str, Any]) -> str:
    sections = [
        ("Executive", doc.get("executive_summary")),
        ("Bull research bias", doc.get("bull_case")),
        ("Bear research bias", doc.get("bear_case")),
        ("Neutral / hold bias", doc.get("neutral_case")),
        ("Calendar notes", doc.get("calendar_notes")),
        ("Current technical observations", doc.get("technical_observations")),
        ("Risks & gaps", doc.get("risks")),
    ]
    blocks = []
    for title, content in sections:
        if not content:
            continue
        if isinstance(content, list):
            body = "<ul>" + "".join(f"<li>{esc(c)}</li>" for c in content) + "</ul>"
        else:
            body = f"<p>{esc(content)}</p>"
        blocks.append(f'<div class="synthesis-thesis-block"><h4>{esc(title)}</h4>{body}</div>')
    return "".join(blocks) or '<p class="muted">Thesis narrative pending desk refresh.</p>'


def _technical_evidence(evidence: Dict[str, Any]) -> str:
    claims = evidence.get("claims") or []
    gaps = evidence.get("unavailable_claims") or []
    if not claims:
        reasons = "; ".join(str(row.get("reason") or "unavailable") for row in gaps[:4])
        return f"""<div class="profile-card synthesis-technical-evidence">
  <h3>Current technical evidence</h3>
  <p class="muted">No traceable current RSI, VWAP, relative-volume, or pattern claim is available.</p>
  <p class="muted">{esc(reasons)}</p>
</div>"""

    rows = []
    for claim in claims:
        provenance = claim.get("provenance") or {}
        digest = str(claim.get("content_sha256") or "")
        rows.append(
            f"""<div class="synthesis-causal-row synthesis-technical-row">
  <div class="synthesis-causal-cause">{esc(claim.get("claim_text"))}</div>
  <div class="chip-row">{badge(str(claim.get("direction") or "unavailable").replace("_", " "), "info")}</div>
  <div class="synthesis-causal-meta muted">Observed {esc(claim.get("observed_at"))} · {esc(claim.get("timeframe"))}</div>
  <div class="synthesis-causal-meta muted">{esc(provenance.get("artifact"))} · {esc(claim.get("evidence_ref"))} · sha256 {esc(digest[:16])}…</div>
</div>"""
        )
    gap_note = ""
    if gaps:
        gap_note = (
            f'<p class="muted">Unavailable claims: '
            + esc(", ".join(str(row.get("claim_type") or "unknown") for row in gaps))
            + ". Missing values are not inferred.</p>"
        )
    return f"""<div class="profile-card synthesis-technical-evidence">
  <h3>Current technical evidence</h3>
  <p class="muted">Saved observations with source pointers and content hashes — research-only.</p>
  <div class="synthesis-causal-grid">{"".join(rows)}</div>
  {gap_note}
</div>"""


def _chart_grid(charts: Dict[str, Any], cmd: str, sym: str) -> str:
    chart_pack = charts.get("charts") or {}
    panels = [
        ("calendar_heatmap", "Calendar heatmap", "Weekly returns with constructive windows"),
        ("causality_timeline", "Causality timeline", "Price with desk event annotations"),
        ("scenario_band", "Scenario band", "Expectancy paths + backtest overlay"),
        ("desk_radar", "Desk radar", "Completeness + backtest dependability"),
    ]
    blocks = []
    for key, title, caption in panels:
        ch = chart_pack.get(key) or {}
        if ch.get("status") == "ok" and ch.get("chart_html"):
            blocks.append(
                f"""<div class="chart-panel-card profile-card synthesis-chart-card">
  <div class="chart-panel-header"><div>
    <h3 class="chart-panel-title">{esc(title)}</h3>
    <p class="muted synthesis-chart-caption">{esc(caption)}</p>
  </div></div>
  <div class="chart-panel-body chart-panel">{ch["chart_html"]}</div>
</div>"""
            )
        else:
            blocks.append(
                f"""<div class="synthesis-chart-fallback profile-card">
  <h4>{esc(title)}</h4>
  <p class="muted">{esc(ch.get("message") or "Chart unavailable")}</p>
</div>"""
            )
    return f'<div class="synthesis-chart-grid">{"".join(blocks)}</div>'


def _nav_link(sym: str, *, compact: bool) -> str:
    if not compact:
        return ""
    return f"""<a class="weekly-nav-link synthesis-nav-link" href="/research/ticker/{esc(sym)}?tab=historical_thesis">
  <span>Open Historical Pattern Thesis</span>
  <span class="weekly-nav-chevron" aria-hidden="true">›</span>
</a>"""


def render_analyst_synthesis_panel(payload: Dict[str, Any], *, compact: bool = False) -> str:
    """Render Historical Pattern Thesis section for overview or dedicated tab."""
    syn = payload.get("analyst_synthesis") or payload.get("historical_thesis") or {}
    sym = payload.get("ticker") or "TICKER"
    display = syn.get("display") or {}
    sup = syn.get("supervisor") or {}
    doc = syn.get("thesis_document") or {}
    charts = syn.get("charts") or {}
    cmd = syn.get("refresh_command") or f"python main.py analyst-synthesis --ticker {sym}"

    verdict = sup.get("verdict") or "INSUFFICIENT"
    v_kind = _verdict_kind(verdict)
    title = "Historical thesis" if compact else "Historical Pattern Thesis"
    sub = display.get("subheadline") or "Rules-first synthesis across analyst desks — not a trade signal."

    hero_cls = "weekly-hero synthesis-hero weekly-hero-compact" if compact else "weekly-hero synthesis-hero"
    hero = f"""<div class="{hero_cls}">
  <div class="weekly-hero-copy">
    <h3 class="weekly-hero-title">{esc(title)}</h3>
    <p class="weekly-hero-sub">{esc(sub)}</p>
  </div>
  <div class="weekly-hero-meta">
    <div class="weekly-range-pill">
      <span class="weekly-range-label">Scenario band</span>
      <span class="weekly-range-value">{esc(display.get("move_range_label") or "—")}</span>
    </div>
    <div class="weekly-spot-pill">
      <span class="weekly-range-label">Constructive weeks</span>
      <span class="weekly-range-value">{esc(display.get("constructive_weeks", 0))}</span>
    </div>
  </div>
</div>"""

    supervisor = f"""<div class="weekly-supervisor-card status-{_verdict_kind(verdict)} synthesis-supervisor">
  <div class="weekly-supervisor-top">
    <div class="weekly-supervisor-icon" aria-hidden="true"></div>
    <div>
      <div class="weekly-supervisor-kicker">Supervisor · rules-first</div>
      <h4 class="weekly-supervisor-title">{esc(sup.get("headline") or display.get("headline"))}</h4>
    </div>
  </div>
  <div class="chip-row weekly-supervisor-badges">
    {badge(verdict.replace("_", " "), v_kind)}
    {badge(f"Desks · {display.get('desk_score', '—')}", "info")}
    {badge("Research-only", "research")}
  </div>
</div>"""

    evidence = "" if compact else _evidence_chips(syn.get("historical_proof") or [])
    technical = "" if compact else _technical_evidence(syn.get("technical_evidence") or {})
    causal = "" if compact else _causal_list(syn.get("causal_links") or [])
    thesis = "" if compact else f'<div class="synthesis-thesis-doc profile-card">{_thesis_sections(doc)}</div>'
    chart_block = "" if compact else _chart_grid(charts, cmd, sym)
    nav = _nav_link(sym, compact=compact)

    if syn.get("source_status") == "missing" and not syn.get("historical_proof"):
        empty = empty_state(
            "Refresh desk artifacts to build historical pattern thesis.",
            title="Synthesis unavailable",
            load_command=cmd,
            source_status="missing",
            why_matters="Combines backtests, calendar seasonality, and desk evidence.",
            blocks="Weekly Outlook and other tabs remain available.",
            ticker=sym,
        )
        return f'<section class="synthesis-section{" synthesis-compact" if compact else ""}">{hero}{empty}{nav}</section>'

    return f"""<section class="synthesis-section{" synthesis-compact" if compact else ""}">
  {hero}
  {supervisor}
  {technical}
  {evidence}
  {causal}
  {thesis}
  {chart_block}
  <p class="muted synthesis-disclaimer">{esc(syn.get("disclaimer") or "")}</p>
  <div class="empty-actions">{cmd_chip(cmd)}</div>
  {nav}
</section>"""
