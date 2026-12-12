"""FULL TERMINAL — tabbed ticker research page (ThesisIQ TERMINAL-7 polish)."""

from __future__ import annotations

import json
from typing import Any, Dict, List

from src.ui.peer_carousel import peer_carousel_html
from src.ui.ticker_logo import resolve_company_name, ticker_logo_html
from src.ui.thesisiq_theme import (
    CSS_MARKER,
    THEME_CSS,
    app_nav,
    badge,
    breadcrumbs_html,
    cmd_chip,
    empty_state,
    esc,
    tab_section,
    thesisiq_css_href,
    tv_key_fact,
)

TAB_TITLES = {
    "overview": "Overview",
    "company": "Company",
    "technicals": "Technicals",
    "patterns": "Patterns",
    "strategy_backtest": "Strategy",
    "risk_plan": "Risk Plan",
    "options_research": "Options",
    "confluence": "Confluence",
    "weekly_outlook": "Weekly Outlook",
    "historical_thesis": "Historical Thesis",
    "news_catalysts": "News",
    "earnings_intel": "Earnings",
    "analysts": "Analysts",
    "ai_thesis": "AI Thesis",
    "journal": "Journal",
}

TAB_PURPOSES = {
    "overview": "Executive snapshot — what the company is, current setup, and what to review next.",
    "company": "Business context, bull/bear cases, and key unknowns from company research.",
    "technicals": "Multi-timeframe structure — trend, location, and technical validity.",
    "patterns": "Detected and manual chart patterns with validity status.",
    "strategy_backtest": "How this ticker matches your configured strategy rules and backtest stats.",
    "risk_plan": "Research entry zone, target, invalidation, and risk/reward plan.",
    "options_research": "Options liquidity, DTE fit, and strategy-aligned contract research.",
    "confluence": "Combined score across technicals, risk, options, earnings, and evidence gates.",
    "weekly_outlook": "One-week research scenario band from technicals, fundamentals, and risk-plan levels — AI-supervised.",
    "historical_thesis": "Historical pattern thesis — causal links, constructive research windows, and backtest proof across desks.",
    "news_catalysts": "Verified news items with impact on the thesis.",
    "earnings_intel": "Earnings dates, surprises, and catalyst timing context.",
    "analysts": "External analyst consensus vs system structural view.",
    "ai_thesis": "AI/rules thesis evaluation with confirm/invalidate criteria.",
    "journal": "Research journal entries and outcome tracking for this ticker.",
}


def _tab_link(ticker: str, tab: str, label: str, active: str) -> str:
    cls = "active" if tab == active else ""
    return f'<a class="{cls}" href="/research/ticker/{esc(ticker)}?tab={tab}">{esc(label)}</a>'


def _stat_box(label: str, value: str, *, detail_key: str | None = None) -> str:
    if detail_key:
        return (
            f'<button type="button" class="stat-box stat-box-clickable" data-desk-detail="{esc(detail_key)}" '
            f'aria-label="View {esc(label)} analysis">'
            f'<div class="stat-label">{esc(label)}</div>'
            f'<div class="stat-value">{esc(value)}</div>'
            f'<span class="stat-hint muted">Tap for backtest detail</span></button>'
        )
    return f"""<div class="stat-box"><div class="stat-label">{esc(label)}</div><div class="stat-value">{esc(value)}</div></div>"""


def _structure_label(raw: str) -> str:
    s = (raw or "").lower()
    if "strong" in s and "bear" in s:
        return "Strong bearish pressure"
    if "strong" in s and "bull" in s:
        return "Strong bullish pressure"
    if "bear" in s:
        return "Bearish structure"
    if "bull" in s:
        return "Bullish structure"
    return "Neutral structure"


def _card(title: str, body: str) -> str:
    return f'<div class="card"><h4>{esc(title)}</h4>{body}</div>'


def _tab_header(tab: str, payload: Dict[str, Any]) -> str:
    section = payload.get(tab) or payload.get("overview") or {}
    freshness = section.get("freshness") or section.get("as_of") or payload.get("data_as_of") or "—"
    source = section.get("source_status") or section.get("provider_status") or "cached"
    return tab_section(
        TAB_TITLES.get(tab, tab.replace("_", " ").title()),
        TAB_PURPOSES.get(tab, ""),
        freshness=f"Freshness: {freshness}" if freshness != "—" else "",
        source=f"Source: {source}",
    )


def _populate_cmd(sym: str) -> str:
    return f"python main.py populate-workspace --tickers {sym} --safe --fast"


def _empty(
    message: str,
    *,
    sym: str,
    title: str = "",
    load_command: str = "",
    populate_command: str = "",
    source_status: str = "missing",
    why_matters: str = "",
    blocks: str = "",
) -> str:
    return empty_state(
        message,
        title=title,
        load_command=load_command or f"python main.py ticker-refresh --ticker {sym} --safe",
        populate_command=populate_command or _populate_cmd(sym),
        source_status=source_status,
        why_matters=why_matters,
        blocks=blocks,
        ticker=sym,
    )


def _safe_price(price: Any) -> str:
    if price is None:
        return "—"
    try:
        return f"${float(price):.2f}"
    except (TypeError, ValueError):
        return esc(price)


def _status_kind(status: str) -> str:
    s = (status or "").lower()
    if "block" in s or "weak" in s or "pass" in s:
        return "block" if "block" in s else "neutral"
    if "high" in s or "ready" in s or "ok" in s:
        return "ok"
    if "mixed" in s or "watch" in s or "manual" in s:
        return "warn"
    return "info"


def _change_display(change: Any) -> tuple[str, str]:
    try:
        chg_val = float(change) if change is not None else None
    except (TypeError, ValueError):
        chg_val = None
    if chg_val is None:
        return "—", "tv-flat"
    cls = "tv-up" if chg_val > 0.001 else "tv-down" if chg_val < -0.001 else "tv-flat"
    sign = "+" if chg_val > 0 else ""
    return f"{sign}{chg_val:.2f}%", cls


def render_ticker_research_page(payload: Dict[str, Any]) -> str:
    if not payload.get("data_loaded", True):
        return _render_missing(payload)

    sym = payload.get("ticker") or ""
    active = payload.get("active_tab") or "overview"
    ov = payload.get("overview") or {}

    tabs = [
        ("overview", "Overview"),
        ("company", "Financials"),
        ("technicals", "Technicals"),
        ("patterns", "Patterns"),
        ("strategy_backtest", "Strategy"),
        ("risk_plan", "Risk Plan"),
        ("options_research", "Options"),
        ("confluence", "Confluence"),
        ("weekly_outlook", "Forecast"),
        ("historical_thesis", "Historical Thesis"),
        ("news_catalysts", "News"),
        ("earnings_intel", "Earnings"),
        ("analysts", "Analysts"),
        ("ai_thesis", "AI Thesis"),
        ("journal", "Journal"),
    ]
    tab_bar = "".join(_tab_link(sym, k, lbl, active) for k, lbl in tabs)
    content = _render_tab_content(payload, active)

    status = ov.get("final_research_status") or payload.get("final_research_status") or "—"
    price = ov.get("current_price")
    change = ov.get("daily_change_pct")
    chg_text, chg_cls = _change_display(change)
    try:
        chg_val = float(change) if change is not None else None
    except (TypeError, ValueError):
        chg_val = None
    company = resolve_company_name(sym, record=payload, overview=ov)
    classification = ov.get("classification") or ov.get("research_classification") or "—"
    header_badges = " ".join([
        badge("Research-only", "research"),
        badge("AI: Rules-only", "info"),
    ])
    company_subtitle = (
        f'<span class="ticker-title-sep">·</span><span class="ticker-company-name">{esc(company)}</span>'
        if company.upper() != sym
        else ""
    )
    header_stats = "".join([
        _stat_box("Research Status", str(status), detail_key="research_status"),
        _stat_box("Confluence", str(ov.get("confluence_score") or "—"), detail_key="confluence"),
        _stat_box("Risk Plan", str(ov.get("risk_plan_status") or "—"), detail_key="risk_plan"),
        _stat_box("AI Review", "Rules-only", detail_key="ai_review"),
    ])
    chg_abs = ""
    if chg_val is not None and price is not None:
        try:
            chg_abs = f"{(float(price) * chg_val / 100):+.2f}"
        except (TypeError, ValueError):
            chg_abs = ""
    chg_display = f"{esc(chg_abs)} {esc(chg_text)}" if chg_abs else esc(chg_text)
    sector = ov.get("sector") or "—"
    logo_url = ov.get("logo_url") or payload.get("logo_url")
    logo = ticker_logo_html(sym, size=56, logo_url=logo_url, css_class="ticker-logo ticker-logo-lg")

    key_facts = "".join([
        tv_key_fact("Next earnings", str(ov.get("next_earnings_date") or "—")),
        tv_key_fact("Confluence", str(ov.get("confluence_score") or "—")),
        tv_key_fact("Strategy match", str(ov.get("strategy_match_score") or "—")),
        tv_key_fact("Risk plan", str(ov.get("risk_plan_status") or "—")),
        tv_key_fact("Research status", status),
        tv_key_fact("Technical grade", str(ov.get("technical_grade") or "—")),
        tv_key_fact("Setup quality", str(ov.get("setup_quality_label") or "—")),
        tv_key_fact("Evidence gate", str(ov.get("evidence_gate_status") or "—")),
    ])

    crumbs = breadcrumbs_html([
        ("Markets", "/research"),
        ("USA", "/research"),
        ("Stocks", "/research"),
        (str(sector) if sector != "—" else "Equities", "/research"),
        (sym, ""),
    ])

    peer_block = peer_carousel_html(sym, payload.get("peer_comparison"))

    from src.ui.desk_inspection_panel import render_desk_detail_modal_shell, render_desk_detail_script

    header_details = payload.get("header_stat_details") or {}
    desk_details = {
        (d.get("key") or ""): d.get("detail")
        for d in (payload.get("desk_inspection") or {}).get("desks") or []
        if d.get("key") and d.get("detail")
    }
    merged_details = {**desk_details, **header_details}
    detail_modal = render_desk_detail_modal_shell() + render_desk_detail_script(merged_details)

    return f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(sym)} — ARCA Research</title>
<link rel="stylesheet" href="{thesisiq_css_href()}">
<style>{THEME_CSS}
.chart-panel {{ background:var(--tv-chart-bg); border:none; border-radius:var(--radius); padding:8px; margin-bottom:16px; overflow:hidden; }}
.impact-high {{ color:var(--tv-red); font-weight:600; }}
.impact-med {{ color:var(--warning); }}
.manual-tag {{ font-size:0.75rem; color:var(--warning); }}
</style></head>
<body>
<div class="wrap">
  {app_nav("research")}
  {crumbs}
  <header class="ticker-header ticker-profile-header profile-card" id="tickerHeader">
    <div class="ticker-header-main">
      {logo}
      <div class="ticker-header-meta">
        <h1 class="ticker-title-row">
          <span class="ticker-symbol">{esc(sym)}</span>{company_subtitle}
        </h1>
        <div class="ticker-price-row">
          <span class="ticker-price">{_safe_price(price)}</span>
          <span class="ticker-currency muted">USD</span>
          <span class="ticker-change {chg_cls}">{chg_display}</span>
        </div>
        <p class="ticker-meta">{esc(sector)} · {esc(classification)}</p>
        <div class="chip-row ticker-chip-row">{header_badges} {badge(f"Source: {payload.get('source_freshness') or ov.get('source_freshness') or 'cached'}", "neutral")}</div>
      </div>
    </div>
    <div class="ticker-stats ticker-header-stats">{header_stats}</div>
  </header>
  <div class="tv-key-facts">{key_facts}</div>
  {peer_block}
  <nav class="tab-bar" id="tabNavigation">{tab_bar}</nav>
  <section>{content}</section>
  <div class="disclaimer">Research-only decision support — not financial advice, not trade execution. Manual review required.</div>
  {detail_modal}
</div>
</body></html>"""


def _render_missing(payload: Dict[str, Any]) -> str:
    sym = payload.get("ticker") or "TICKER"
    cmds = payload.get("suggested_commands") or [payload.get("refresh_command")]
    cmd_html = "".join(f"<li><code>{esc(c)}</code></li>" for c in cmds if c)
    refresh = payload.get("refresh_command") or f"python main.py ticker-refresh --ticker {sym} --safe"
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(sym)} — ARCA Research</title>
<link rel="stylesheet" href="{thesisiq_css_href()}">
<style>{THEME_CSS}</style></head>
<body><div class="wrap">
{app_nav("research")}
<header class="ticker-header"><div class="ticker-header-main">{ticker_logo_html(sym, size=48, css_class="ticker-logo ticker-logo-lg")}<div class="ticker-header-meta"><h1 class="ticker-symbol">{esc(sym)}</h1>
<p class="ticker-company">{esc(payload.get('error') or 'Research data not loaded for this ticker yet.')}</p></div></div>
<div class="ticker-stats">{_stat_box("Status", "Awaiting data")}{_stat_box("Source", "Missing")}</div></header>
{empty_state("Research data not loaded", title="No cached research record", why_matters="Run a refresh to populate all tabs.", load_command=refresh, ticker=sym)}
<div class="disclaimer">Research-only decision support — not financial advice, not trade execution.</div>
</div></body></html>"""


def _render_tab_content(payload: Dict[str, Any], tab: str) -> str:
    fn = {
        "overview": _tab_overview,
        "company": _tab_company,
        "technicals": _tab_technicals,
        "patterns": _tab_patterns,
        "strategy_backtest": _tab_strategy,
        "risk_plan": _tab_risk,
        "options_research": _tab_options,
        "confluence": _tab_confluence,
        "weekly_outlook": _tab_weekly_outlook,
        "historical_thesis": _tab_historical_thesis,
        "news_catalysts": _tab_news,
        "earnings_intel": _tab_earnings,
        "analysts": _tab_analysts,
        "ai_thesis": _tab_ai,
        "journal": _tab_journal,
    }.get(tab, _tab_overview)
    try:
        return fn(payload)
    except Exception as exc:
        sym = payload.get("ticker") or "TICKER"
        return _tab_header(tab, payload) + _empty(
            f"Tab could not render ({type(exc).__name__}). Data may be incomplete.",
            sym=sym,
            source_status="error",
            why_matters="This tab failed to load — refresh ticker data and retry.",
        )


def _render_chart_panel(p: Dict[str, Any]) -> str:
    from src.ui.thesisiq_theme import badge, cmd_chip

    chart = p.get("chart") or {}
    sym = p.get("ticker") or "TICKER"
    tf = (
        chart.get("timeframe")
        or p.get("selected_tf")
        or (p.get("technicals") or {}).get("selected_timeframe")
        or "1D"
    )
    cmd = chart.get("refresh_command") or f"python main.py chart-refresh --ticker {sym} --timeframe {tf}"

    if chart.get("status") == "ok" and chart.get("chart_html"):
        source = chart.get("source") or "local"
        freshness = chart.get("freshness_label") or "Local OHLCV"
        return f"""<div class="chart-panel-card profile-card">
  <div class="chart-panel-header">
    <div>
      <h3 class="chart-panel-title">Price chart</h3>
      <div class="chip-row">{badge(tf, "info")} {badge(freshness, "neutral")}</div>
    </div>
    <a class="btn-tv-outline" href="/research/ticker/{esc(sym)}?tab=technicals&tf={esc(tf)}">Full chart →</a>
  </div>
  <div class="chart-panel-body chart-panel chart-panel-dark">{chart["chart_html"]}</div>
  <div class="chart-panel-footer">
    <p class="muted chart-source-line">Source: {esc(source)} · Local OHLCV workspace — research-only</p>
    <div class="empty-actions">{cmd_chip(cmd)}</div>
  </div>
</div>"""

    return _empty(
        chart.get("message") or "Chart data not loaded",
        sym=sym,
        title="Chart data not loaded",
        load_command=cmd,
        source_status="Manual refresh required",
        why_matters="This timeframe needs refreshed local chart data before technical review. Does not fabricate chart output.",
        blocks="Does not block company research, but reduces visual confirmation.",
    )


def _render_weekly_expectancy_panel(p: Dict[str, Any], *, compact: bool = False) -> str:
    from src.ui.weekly_outlook_panel import render_weekly_outlook_panel

    return render_weekly_outlook_panel(p, compact=compact)


def _render_analyst_synthesis_panel(p: Dict[str, Any], *, compact: bool = False) -> str:
    from src.ui.analyst_synthesis_panel import render_analyst_synthesis_panel

    return render_analyst_synthesis_panel(p, compact=compact)


def _story(label: str, text: Any) -> str:
    return f'<div class="story-block"><strong>{esc(label)}</strong><p class="muted" style="margin:0">{esc(text)}</p></div>'


def _render_desk_inspection_panel(p: Dict[str, Any], *, compact: bool = False) -> str:
    from src.ui.desk_inspection_panel import render_desk_inspection_card

    return render_desk_inspection_card(p.get("desk_inspection") or {}, compact=compact, include_modal=False)


def _render_live_readiness_panel(p: Dict[str, Any], *, compact: bool = False) -> str:
    lr = p.get("live_readiness") or {}
    if not lr:
        sym = p.get("ticker") or "TICKER"
        return _card(
            "Canonical Reliability",
            f'<p class="muted">Run <code>python main.py reliability-audit --ticker {esc(sym)}</code></p>',
        )
    gates = lr.get("gates") or {}
    gate_rows = "".join(
        f"<li>{esc(k.replace('_', ' ').title())}: "
        f"{'✓' if (gates.get(k) or {}).get('passed') else '—'} "
        f"<span class=\"muted\">{esc((gates.get(k) or {}).get('detail') or '')}</span></li>"
        for k in (
            "canonical_receipt",
            "historical_research",
            "prospective_shadow",
            "human_operated_paper",
            "external_human_authorization",
        )
    )
    missing = lr.get("missing_before_live") or []
    miss_html = (
        "<ul>" + "".join(f"<li>{esc(m)}</li>" for m in missing[:6]) + "</ul>"
        if missing
        else "<p class=\"muted\">No software response grants evaluation or live authority.</p>"
    )
    body = f"""<p><strong>{esc(lr.get('status'))}</strong> · {esc(lr.get('user_label'))}</p>
    <p class="muted" style="font-size:12px">The legacy live/tiny-live pathway is retired. Canonical research evidence only; no broker or execution authority.</p>
    <ul style="font-size:13px;margin:8px 0;padding-left:18px">{gate_rows}</ul>
    <h4 style="margin:12px 0 6px">Canonical blockers</h4>
    {miss_html}"""
    return _card("Canonical Reliability", body)


def _render_market_movers_chip(p: Dict[str, Any]) -> str:
    mm = p.get("market_movers") or {}
    movers = mm.get("movers") or []
    if not movers:
        return ""
    chips = []
    for m in movers:
        sym = m.get("symbol") or "—"
        price = m.get("price_display") or (f"${m['price']:.2f}" if m.get("price") is not None else "—")
        chg = m.get("change_pct")
        if chg is None:
            delta = "—"
            cls = ""
        else:
            sign = "+" if float(chg) > 0 else ""
            delta = f"{sign}{float(chg):.2f}%"
            cls = "up" if float(chg) > 0.02 else "down" if float(chg) < -0.02 else ""
        chips.append(
            f'<span class="market-macro-chip"><strong>{esc(sym)}</strong> {esc(price)} '
            f'<span class="chip-delta {cls}">{esc(delta)}</span></span>'
        )
    summary = mm.get("summary") or (mm.get("context") or {}).get("summary") or ""
    summary_html = f'<span class="muted" style="font-size:12px">{esc(summary[:140])}</span>' if summary else ""
    return f'<div class="market-macro-chip-row">{"".join(chips)}{summary_html}</div>'


def _tab_overview(p: Dict[str, Any]) -> str:
    ov = p.get("overview") or {}
    sym = p.get("ticker") or "TICKER"
    blockers = ov.get("promotion_blockers") or []
    bl = ", ".join(blockers) if blockers else "none recorded"
    chart_block = _render_chart_panel(p)
    desk_block = _render_desk_inspection_panel(p, compact=True)
    live_readiness_block = _render_live_readiness_panel(p, compact=True)
    weekly_block = _render_weekly_expectancy_panel(p, compact=True)
    thesis_block = _render_analyst_synthesis_panel(p, compact=True)
    conflicts = ", ".join((p.get("confluence") or {}).get("primary_conflicts") or []) or "—"
    next_cmd = ov.get("next_action_command") or f"python main.py ticker-refresh --ticker {sym} --safe"
    ge = ov.get("gate_explanation") or {}
    gate_status = ge.get("final_status") or ov.get("final_research_status") or "Manual Review Required"
    failed_g = ", ".join(ge.get("failed_gates") or []) or "none"
    missing_g = ", ".join(ge.get("missing_data_gates") or []) or "none"
    gate_next = ge.get("next_action") or "Run gate-explain for details."
    gate_blocker = ge.get("top_blocker") or bl
    gate_card = _card(
        "Gate Explanation",
        f'<p><strong>Status:</strong> {esc(gate_status)}</p>'
        f'<p>Top blocker: {esc(gate_blocker)}</p>'
        f'<p>Failed gates: {esc(failed_g)}</p>'
        f'<p>Missing data: {esc(missing_g)}</p>'
        f'<p class="muted">{esc(gate_next)}</p>'
        f'<p class="cmd-chip">{esc(ge.get("exact_review_command") or f"python main.py gate-explain --ticker {sym}")}</p>',
    )

    thesis_row = f"""<div class="thesis-row">
      <div class="thesis-card"><h4>Thesis</h4><p>{esc(ov.get("plain_english_summary") or ov.get("thesis_summary") or "Run company research to populate thesis.")}</p></div>
      <div class="thesis-card"><h4>Confirmation</h4><p>{esc(ov.get("what_would_confirm") or ov.get("what_needs_confirmation") or "—")}</p></div>
      <div class="thesis-card"><h4>Invalidation / Blocker</h4><p>{esc(ov.get("what_would_invalidate") or bl)}</p></div>
    </div>"""

    return f"""
    {_tab_header("overview", p)}
    {_render_market_movers_chip(p)}
    {thesis_row}
    {desk_block}
    {live_readiness_block}
    {chart_block}
    {weekly_block}
    {thesis_block}
    <div class="grid">
      {_card("Grades", f'<p>Technical: {esc(ov.get("technical_grade"))}<br>Fundamental: {esc(ov.get("fundamental_grade"))}<br>Risk plan: {esc(ov.get("risk_plan_status"))}</p>')}
      {_card("Strategy Match", f'<p>Score: {esc(ov.get("strategy_match_score"))}<br>Confidence: {esc(ov.get("strategy_confidence"))}</p>')}
      {gate_card}
      {_card("Confluence", f'<p>{esc(ov.get("confluence_score"))}</p><p>Setup: {esc(ov.get("setup_quality_label"))}</p><p><a href="/research/ticker/{esc(sym)}?tab=confluence">Open Confluence →</a></p>')}
    </div>"""


def _tab_company(p: Dict[str, Any]) -> str:
    sym = p.get("ticker") or "TICKER"
    c = p.get("company") or {}
    header = _tab_header("company", p)
    if c.get("source_status") == "missing":
        return header + _empty(
            c.get("message") or "Company research packet is not loaded yet.",
            sym=sym,
            load_command=c.get("load_command") or f"python main.py company-research-packet --ticker {sym}",
            source_status="missing",
            why_matters="Company context helps explain why the ticker matters for your thesis.",
            blocks="Does not block technicals, but reduces fundamental confluence.",
        )
    return header + f"""
    <div class="grid">
      {_card("Business", f'<p>{esc(c.get("business_description"))}</p><p class="muted">This matters because sector context frames risk and catalyst timing.</p>')}
      {_card("Bull Case", f'<p>{esc(c.get("bull_case"))}</p><p class="muted">This confirms upside thesis when supported by technicals and catalysts.</p>')}
      {_card("Bear Case", f'<p>{esc(c.get("bear_case"))}</p><p class="muted">This conflicts with bullish setup when bear drivers are active.</p>')}
      {_card("Key Unknowns", "<ul>" + "".join(f"<li>{esc(x)}</li>" for x in (c.get("key_unknowns") or [])) + "</ul>")}
    </div>"""


def _tab_technicals(p: Dict[str, Any]) -> str:
    sym = p.get("ticker") or "TICKER"
    t = p.get("technicals") or {}
    header = _tab_header("technicals", p)
    selected = t.get("selected_timeframe") or p.get("selected_tf") or "1D"
    supported = t.get("supported_timeframes") or list((t.get("timeframes") or {}).keys()) or ["1D", "1W"]
    chart_status_map = t.get("chart_status_by_timeframe") or {}

    if t.get("source_status") == "missing" and not t.get("timeframes"):
        return header + _empty(
            f"{selected} chart data is not loaded yet.",
            sym=sym,
            title="Technicals not loaded",
            load_command=t.get("load_command") or f"python main.py chart-refresh --ticker {sym} --timeframe {selected}",
            source_status="missing",
            why_matters="Technical structure drives setup quality and confluence scoring.",
            blocks="Blocks technical confluence",
        )

    tf_buttons = ""
    for tf in supported:
        active = " active" if tf == selected else ""
        href = f"/research/ticker/{sym}?tab=technicals&tf={tf}"
        tf_buttons += f'<a class="tf-btn{active}" href="{esc(href)}">{esc(tf)}</a>'

    tf_data = (t.get("timeframes") or {}).get(selected) or {}
    sel_status = t.get("selected_chart_status") or (chart_status_map.get(selected) or {}).get("status") or "missing"
    status_badge = badge(sel_status.replace("_", " "), "warn" if sel_status not in ("DATA_OK", "ok") else "ok")

    trend_raw = (tf_data.get("trend") or {}).get("label") if isinstance(tf_data.get("trend"), dict) else tf_data.get("trend") or tf_data.get("structure_label") or t.get("trend_summary") or "neutral"
    structure = _structure_label(str(trend_raw))
    mom = tf_data.get("momentum") or {}
    rsi = mom.get("rsi_14")
    rsi_label = "Strong bullish pressure" if mom.get("rsi_overbought") else "Strong bearish pressure" if mom.get("rsi_oversold") else "Neutral structure"

    osc_rows = ""
    if rsi is not None:
        osc_rows += f"<tr><td>RSI (14)</td><td>{esc(f'{float(rsi):.1f}')}</td><td>{esc(rsi_label)}</td></tr>"
    vol = tf_data.get("volatility") or {}
    if vol.get("atr_pct") is not None:
        osc_rows += f"<tr><td>ATR %</td><td>{esc(vol.get('atr_pct'))}</td><td>Volatility context</td></tr>"

    ma = tf_data.get("moving_averages") or {}
    ma_rows = ""
    for label, key in [("SMA 20", "sma_20"), ("EMA 20", "ema_20"), ("EMA 50", "ema_50"), ("EMA 200", "ema_200")]:
        val = ma.get(key)
        if val is not None:
            above = ma.get(f"price_above_{key.replace('sma_', 'sma').replace('ema_', 'ema')}" if "sma" in key else f"price_above_{key}")
            ma_rows += f"<tr><td>{label}</td><td>{esc(f'${float(val):.2f}')}</td><td>{'Above price' if above else 'Below price' if above is False else '—'}</td></tr>"

    supports = ", ".join(str(x) for x in (t.get("support_zones") or [])[:4]) or "—"
    resistances = ", ".join(str(x) for x in (t.get("resistance_zones") or [])[:4]) or "—"
    chart_block = _render_chart_panel(p)
    meaning = t.get("structure_explanation") or "Multi-timeframe alignment informs setup quality — review each timeframe before promotion."
    refresh_cmd = t.get("refresh_command") or f"python main.py chart-refresh --ticker {sym} --timeframe {selected}"

    body = f"""
    <div class="tf-selector">{tf_buttons}</div>
    <div class="tech-summary">
      <div><div class="stat-label">Structure ({esc(selected)})</div><div class="stat-value">{esc(structure)}</div></div>
      {status_badge}
      {badge(f"Location: {t.get('price_location') or 'pending'}", "info")}
      {cmd_chip(refresh_cmd)}
    </div>
    {chart_block}
    <div class="tech-grid">
      <div class="card"><h4>Oscillators</h4>
        <div class="table-wrap"><table><thead><tr><th>Indicator</th><th>Value</th><th>Read</th></tr></thead>
        <tbody>{osc_rows or '<tr><td colspan="3" class="muted">No oscillator data</td></tr>'}</tbody></table></div>
      </div>
      <div class="card"><h4>Moving averages</h4>
        <div class="table-wrap"><table><thead><tr><th>MA</th><th>Level</th><th>Position</th></tr></thead>
        <tbody>{ma_rows or '<tr><td colspan="3" class="muted">No MA data</td></tr>'}</tbody></table></div>
      </div>
    </div>
    <div class="grid-2" style="margin-top:14px">
      <div class="card"><h4>Support / resistance</h4><p><strong>Support:</strong> {esc(supports)}</p><p><strong>Resistance:</strong> {esc(resistances)}</p></div>
      <div class="card"><h4>What this means</h4><p class="muted">{esc(meaning)}</p></div>
    </div>"""
    if sel_status in ("missing", "INSUFFICIENT_BARS", "STALE_DATA", "TIMEFRAME_UNSUPPORTED"):
        body = _empty(
            f"{selected} chart data is not loaded yet.",
            sym=sym,
            load_command=refresh_cmd,
            source_status=sel_status,
            why_matters="Multi-timeframe structure requires refreshed local chart artifacts.",
        ) + body
    return header + body


def _tab_patterns(p: Dict[str, Any]) -> str:
    sym = p.get("ticker") or "TICKER"
    pat = p.get("patterns") or {}
    header = _tab_header("patterns", p)
    selected = pat.get("selected_timeframe") or pat.get("timeframe") or p.get("selected_tf") or "1D"
    supported = pat.get("supported_timeframes") or ["1D", "1W"]
    items = pat.get("patterns") or []
    manual = pat.get("manual_patterns") or []
    scan = pat.get("scan_meta") or {}
    qa_status = pat.get("pattern_qa_status") or "unknown"
    chart_block = _render_chart_panel(p)

    tf_buttons = ""
    for tf in supported:
        active = " active" if tf == selected else ""
        href = f"/research/ticker/{sym}?tab=patterns&tf={tf}"
        tf_buttons += f'<a class="tf-btn{active}" href="{esc(href)}">{esc(tf)}</a>'

    body = f'<div class="tf-selector">{tf_buttons}</div>{badge(f"Pattern QA: {qa_status}", "warn" if qa_status == "FAIL" else "ok")}{chart_block}'
    body += f'<p class="muted">Scanned {esc(str(scan.get("bars_scanned") or "—"))} bars on {esc(selected)} — {esc(scan.get("scan_reason") or "scan pending")}</p>'
    body += cmd_chip(pat.get("load_command") or f"python main.py pattern-scan --ticker {sym} --timeframe {selected}")

    if items:
        cards = ""
        for x in items[:12]:
            status = x.get("status") or "candidate"
            cards += f"""<div class="card pattern-card">
              <h4>{esc(x.get('pattern_name'))} {badge(status, 'warn' if status == 'candidate' else 'ok')}</h4>
              <p><strong>TF:</strong> {esc(x.get('timeframe') or selected)}</p>
              <p><strong>Confidence:</strong> {esc(str(x.get('confidence')))}</p>
              <p><strong>Confirmation:</strong> {esc(str(x.get('confirmation_level') or x.get('key_levels')))}</p>
              <p><strong>Invalidation:</strong> {esc(str(x.get('invalidation_level') or '—'))}</p>
              <p class="muted">{esc(str(x.get('reason') or x.get('evidence') or ''))[:160]}</p>
              {badge('Manual review required', 'warn') if x.get('manual_review_required') else ''}
            </div>"""
        body += f"<h4>Detected patterns ({esc(selected)})</h4><div class='pattern-grid'>{cards}</div>"
    else:
        body += _empty(
            f"No patterns detected on {selected} — {scan.get('scan_reason') or 'run pattern scan after chart refresh'}.",
            sym=sym,
            load_command=pat.get("load_command") or f"python main.py pattern-scan --ticker {sym} --timeframe {selected}",
            source_status=scan.get("chart_status") or "empty",
            why_matters="Pattern candidates validate structure timing — absence means structure-only review.",
        )
    if manual:
        mrows = ""
        for x in manual[:12]:
            mrows += f"""<tr>
          <td>{esc(x.get('pattern_type') or x.get('pattern_name'))} <span class="manual-tag">Manual — requires review</span></td>
          <td>{esc(x.get('timeframe'))}</td>
          <td>{esc(x.get('status'))}</td>
          <td>{esc(x.get('notes') or '')[:80]}</td>
        </tr>"""
        body += f"<h4>Manual annotations</h4><table><tr><th>Pattern</th><th>TF</th><th>Status</th><th>Notes</th></tr>{mrows}</table>"
    else:
        body += f'<p class="muted">No manual annotations — <code>python main.py pattern-add --ticker {esc(sym)}</code></p>'
    return header + body


def _tab_strategy(p: Dict[str, Any]) -> str:
    sym = p.get("ticker") or "TICKER"
    s = p.get("strategy_backtest") or {}
    header = _tab_header("strategy_backtest", p)
    if not s.get("strategy_match_score") and not s.get("matched_rules"):
        return header + _empty(
            "Strategy match data not loaded.",
            sym=sym,
            load_command=f"python main.py strategy-backtest --ticker {sym}",
            source_status="missing",
            why_matters="Strategy match shows how this ticker fits your configured rules.",
        )
    matched = ", ".join(s.get("matched_rules") or []) or "—"
    failed = ", ".join(s.get("failed_rules") or []) or "—"
    return header + f"""
    <div class="grid">
      {_card("Match Score", f'<p><strong>{esc(s.get("strategy_match_score"))}</strong> — {esc(s.get("strategy_confidence"))}</p><p class="muted">This confirms thesis when matched rules outweigh failed rules.</p>')}
      {_card("Matched Rules", f'<p>{esc(matched)}</p>')}
      {_card("Failed Rules", f'<p>{esc(failed)}</p><p class="muted">This conflicts with promotion when critical rules fail.</p>')}
      {_card("Backtest", f'<p>Sample: {esc(s.get("historical_sample_size"))} · Win rate: {esc(s.get("historical_success_rate"))}<br>{esc(s.get("sample_size_warning"))}</p>')}
    </div>"""


def _tab_risk(p: Dict[str, Any]) -> str:
    sym = p.get("ticker") or "TICKER"
    r = p.get("risk_plan") or {}
    header = _tab_header("risk_plan", p)
    if r.get("source_status") == "missing":
        return header + _empty(
            r.get("message") or "Risk plan not built for this ticker.",
            sym=sym,
            load_command=r.get("load_command") or f"python main.py build-risk-plan --ticker {sym} --latest",
            source_status="missing",
            why_matters="Risk plan defines invalidation and R/R — required for confluence promotion.",
            blocks="Missing risk plan blocks confluence promotion.",
        )
    zone = r.get("research_entry_zone") or {}
    blockers = ", ".join(r.get("block_reasons") or []) or "—"
    return header + f"""
    <div class="grid">
      {_card("Levels", f'<p>Target: {esc(r.get("target"))} ({esc(r.get("target_source"))})<br>Invalidation: {esc(r.get("invalidation"))}<br>R/R: {esc(r.get("estimated_rr"))}</p>')}
      {_card("Research Entry Zone", f'<p><em>{esc(zone.get("label"))}</em><br>{esc(zone.get("note"))}</p><p class="muted">Research-only zone — not a trade instruction.</p>')}
      {_card("Confidence", f'<p>{esc(r.get("risk_label"))}<br>Blockers: {esc(blockers)}</p><p class="muted">Manual review required when blockers are present.</p>')}
    </div>"""


def _tab_confluence(p: Dict[str, Any]) -> str:
    sym = p.get("ticker") or "TICKER"
    c = p.get("confluence") or {}
    header = _tab_header("confluence", p)
    if c.get("source_status") == "missing" and not c.get("confluence_score"):
        return header + _empty(
            "Confluence data not loaded.",
            sym=sym,
            load_command=c.get("refresh_command") or f"python main.py confluence-report --tickers {sym}",
            source_status="missing",
            why_matters="Confluence combines all research pillars into one research status.",
            blocks="Cannot assess promotion readiness without confluence report.",
        )
    breakdown = c.get("score_breakdown") or {}
    rows = "".join(f"<tr><td>{esc(k)}</td><td>{esc(v)}</td></tr>" for k, v in breakdown.items())
    strengths = ", ".join(c.get("primary_strengths") or []) or "—"
    conflicts = ", ".join(c.get("primary_conflicts") or []) or "—"
    blockers = ", ".join(c.get("blockers") or []) or "—"
    missing = ", ".join(c.get("missing_data") or []) or "—"
    sq = c.get("setup_quality") or {}
    return header + f"""
    <div class="grid">
      {_card("Score", f'<p><strong>{esc(c.get("confluence_score"))}</strong> — {esc(c.get("confluence_label"))}</p><p class="muted">{esc(c.get("explanation"))}</p>')}
      {_card("Setup Quality", f'<p>{esc(sq.get("setup_quality_label"))}</p><p>{esc(sq.get("why_it_matters"))}</p>')}
      {_card("Earnings + Options", f'<p>{esc((c.get("earnings_options") or {}).get("earnings_options_status"))}</p><p class="muted">{esc((c.get("earnings_options") or {}).get("explanation"))}</p>')}
    </div>
    <h4>Score breakdown</h4><table><tr><th>Component</th><th>Score</th></tr>{rows}</table>
    <p><strong>Strengths:</strong> {esc(strengths)} <span class="muted">— This confirms thesis alignment.</span></p>
    <p><strong>Conflicts:</strong> {esc(conflicts)} <span class="muted">— This conflicts with full promotion.</span></p>
    <p><strong>Blockers:</strong> {esc(blockers)} <span class="muted">— This blocks promotion because gates are not satisfied.</span></p>
    <p><strong>Missing data:</strong> {esc(missing)}</p>
    <p><code>{esc(c.get("next_research_action"))}</code></p>
    <p class="muted">{esc(c.get("disclaimer"))}</p>"""


def _tab_weekly_outlook(p: Dict[str, Any]) -> str:
    sym = p.get("ticker") or "TICKER"
    wo = p.get("weekly_outlook") or {}
    header = _tab_header("weekly_outlook", p)
    if wo.get("source_status") == "missing" and not wo.get("scenario"):
        return header + _empty(
            "Weekly scenario requires price and volatility inputs.",
            sym=sym,
            load_command=wo.get("refresh_command") or f"python main.py ticker-refresh --ticker {sym} --safe",
            source_status="missing",
            why_matters="The weekly band combines ATR, technical bias, fundamentals, and risk-plan levels.",
            blocks="Does not block other tabs — refresh OHLCV and risk plan for full scenario.",
        )
    body = _render_weekly_expectancy_panel(p, compact=False)
    from src.ui.weekly_outlook_panel import render_weekly_outlook_extras

    return header + body + render_weekly_outlook_extras(p)


def _tab_historical_thesis(p: Dict[str, Any]) -> str:
    sym = p.get("ticker") or "TICKER"
    syn = p.get("historical_thesis") or p.get("analyst_synthesis") or {}
    header = _tab_header("historical_thesis", p)
    if syn.get("source_status") == "missing" and not syn.get("historical_proof"):
        return header + _empty(
            "Historical thesis requires desk artifacts and OHLCV cache.",
            sym=sym,
            load_command=syn.get("refresh_command") or f"python main.py analyst-synthesis --ticker {sym}",
            source_status="missing",
            why_matters="Synthesizes backtests, calendar seasonality, and causal links across analyst desks.",
            blocks="Does not block other tabs — refresh desks and run analyst-synthesis.",
        )
    return header + _render_analyst_synthesis_panel(p, compact=False)


def _tab_options(p: Dict[str, Any]) -> str:
    from src.ui.thesisiq_theme import badge

    sym = p.get("ticker") or "TICKER"
    o = p.get("options_research") or {}
    header = _tab_header("options_research", p)
    if o.get("source_status") == "missing":
        return header + _empty(
            o.get("message") or "Options chain data is not loaded for this ticker.",
            sym=sym,
            title="Options data not loaded",
            load_command=o.get("load_command") or f"python main.py options-research --ticker {sym} --min-dte 90 --max-dte 180 --include-short-dte",
            source_status="missing",
            why_matters="Options confluence is unavailable until the local options research artifact is refreshed.",
            blocks="Blocks options confluence",
        )

    long_term = o.get("long_term_candidates") or o.get("best_research_contracts") or []
    short_term = o.get("short_term_candidates") or []
    ranked_buckets = o.get("ranked_buckets") or (o.get("opportunity_ranking") or {}).get("ranked_buckets") or []
    best_opp = o.get("best_opportunity") or (o.get("opportunity_ranking") or {}).get("best_opportunity")
    vs_watchlist = o.get("vs_watchlist") or (o.get("opportunity_ranking") or {}).get("vs_watchlist") or {}
    why_not = o.get("why_not_other_timeframes") or (o.get("opportunity_ranking") or {}).get("why_not_other_timeframes") or []
    rejected = o.get("rejected_contracts") or []
    gaps = ", ".join(o.get("data_gaps") or []) or "—"
    short_badge = o.get("short_term_badge") or "does_not_meet_short_dte_gates"
    short_recommended = o.get("short_term_recommended", False)
    short_reject = o.get("short_dte_rejection_reasons") or []
    short_pass = o.get("short_term_pass_reasons") or []

    def _contract_rows(contracts: list, *, show_label: bool = False) -> str:
        rows = ""
        for c in contracts[:8]:
            label_cell = esc(c.get("research_dte_label") or "research candidate") if show_label else "—"
            rows += f"""<tr>
          <td>{esc(c.get('contract_symbol'))}</td>
          <td>{esc(c.get('option_type'))} @ {esc(c.get('strike'))}</td>
          <td>{esc(c.get('days_to_expiration'))} DTE</td>
          <td>{label_cell if show_label else esc(c.get('liquidity_label'))} ({esc(c.get('liquidity_score'))})</td>
          <td>{esc(c.get('options_strategy_match_score') or c.get('short_dte_match_score'))}</td>
        </tr>"""
        return rows

    short_status_html = badge("Worth review", "success") if short_recommended else badge("Does not meet short-DTE gates", "warn")
    short_detail = ""
    if short_recommended:
        reason_lines = "".join(f"<li>{esc(r)}</li>" for r in short_pass)
        short_detail = f"<ul class='muted'>{reason_lines}</ul>"
        if _contract_rows(short_term):
            short_detail += f"<table><tr><th>Symbol</th><th>Type</th><th>DTE</th><th>Liquidity</th><th>Match</th></tr>{_contract_rows(short_term)}</table>"
    else:
        reason_lines = "".join(f"<li>{esc(r)}</li>" for r in short_reject) or "<li>Short-DTE track not populated — refresh with --include-short-dte</li>"
        short_detail = f"<ul class='muted'>{reason_lines}</ul>"

    opp_rows = ""
    for row in ranked_buckets[:8]:
        c = row.get("contract") or {}
        is_best = best_opp and row.get("dte_bucket") == best_opp.get("dte_bucket")
        highlight = ' class="highlight-row"' if is_best else ""
        vs_col = "Best on ticker" if is_best else f"#{row.get('relative_rank')}"
        opp_rows += f"""<tr{highlight}>
          <td>{esc(row.get('dte_bucket'))} ({esc(row.get('dte_range'))})</td>
          <td>{esc(c.get('option_type'))} @ {esc(c.get('strike'))} · {esc(c.get('days_to_expiration'))} DTE</td>
          <td>{esc(row.get('estimated_opportunity_score'))}</td>
          <td>{esc(row.get('liquidity_label'))} ({esc(row.get('liquidity_score'))})</td>
          <td>{esc(vs_col)}</td>
        </tr>"""

    opp_banner = ""
    if best_opp:
        opp_banner = badge("Best opportunity on this ticker", "success")
        c = best_opp.get("contract") or {}
        opp_banner += f" <span class='muted'>{esc(best_opp.get('dte_bucket'))} · est. score {esc(best_opp.get('estimated_opportunity_score'))} · {esc(c.get('option_type'))} {esc(c.get('strike'))}</span>"
    vw_label = vs_watchlist.get("label") or ""
    if vs_watchlist.get("better_elsewhere"):
        be = vs_watchlist["better_elsewhere"]
        opp_banner += f"<p>{badge('Better opportunity elsewhere (research label)', 'warn')} {esc(be.get('ticker'))} {esc(be.get('dte_bucket'))} · est. score {esc(be.get('estimated_opportunity_score'))}</p>"
    elif vs_watchlist.get("best_on_watchlist"):
        opp_banner += f"<p class='muted'>{esc(vw_label or 'Best relative estimated score on watchlist')}</p>"

    why_block = ""
    if why_not:
        why_block = "<ul class='muted'>" + "".join(f"<li>{esc(n)}</li>" for n in why_not[:4]) + "</ul>"

    body = f"""
    <div class="grid">
      {_card("Status", f'<p>Provider: {esc(o.get("provider_status"))}<br>Long-term DTE: {esc(o.get("preferred_dte_range"))}<br>Strategy: {esc(o.get("strategy_label"))} ({esc(o.get("options_strategy_match_score"))})</p>')}
      {_card("Structure", f'<p>{esc(o.get("suggested_research_structure"))}</p><p class="muted">{esc(o.get("explanation"))}</p>')}
      {_card("Data Gaps", f'<p>{esc(gaps)}</p>')}
    </div>
    <h4>Opportunity ranking (estimated research score)</h4>
    <p class="muted">Primary sort: relative opportunity score across DTE buckets — timeframe is secondary.</p>
    {opp_banner}
    """
    if opp_rows:
        body += f"""<table><tr><th>DTE bucket</th><th>Contract</th><th>Est. ROI score</th><th>Liquidity</th><th>Rank</th></tr>{opp_rows}</table>"""
    else:
        body += "<p class='muted'>No ranked opportunities — refresh with <code>options-opportunity-rank</code> or <code>options-research --include-short-dte</code>.</p>"
    if why_block:
        body += f"<h5>Why not other timeframes</h5>{why_block}"
    body += f"""
    <h4>Long-term research (primary)</h4>
    <p class="muted">LEAPS and swing window ({esc(o.get("preferred_dte_range"))} DTE) — research candidates only.</p>"""
    if _contract_rows(long_term, show_label=True):
        body += f"<table><tr><th>Symbol</th><th>Type</th><th>DTE</th><th>Label / Liquidity</th><th>Match</th></tr>{_contract_rows(long_term, show_label=True)}</table>"
    else:
        body += "<p class='muted'>No long-term research candidates in cache.</p>"

    body += f"""
    <h4>Short-term (&lt;30 DTE)</h4>
    <p>{short_status_html} <span class="muted">Window: {esc(o.get("short_dte_range") or "7-30")} DTE — populated only when gates pass.</span></p>
    {short_detail}"""

    if rejected:
        body += f"<p class='muted'>{len(rejected)} contracts rejected (liquidity/DTE/spread/earnings).</p>"
    body += f"<p><code>{esc(o.get('refresh_command'))}</code></p>"
    body += f"<p class='muted'>{esc(o.get('disclaimer') or 'Research-only — manual review required.')}</p>"
    return header + body


def _tab_news(p: Dict[str, Any]) -> str:
    sym = p.get("ticker") or "TICKER"
    n = p.get("news_catalysts") or {}
    header = _tab_header("news_catalysts", p)
    items = n.get("items") or []
    summary = n.get("impact_summary") or {}
    if not items:
        return header + _empty(
            "No verified news items cached.",
            sym=sym,
            load_command=n.get("load_command") or f"python main.py news-impact-report --ticker {sym}",
            source_status="missing",
            why_matters="News catalysts can confirm or invalidate the thesis near events.",
        )
    sum_line = f"High: {summary.get('high_impact_count', 0)} · Medium: {summary.get('medium_impact_count', 0)} · Manual review: {summary.get('manual_review_count', 0)}"
    chips = (
        '<div class="news-filter-chips">'
        '<span class="tv-filter-pill active">All</span>'
        '<span class="tv-filter-pill">Key facts</span>'
        '<span class="tv-filter-pill">Earnings</span>'
        '<span class="tv-filter-pill">Catalysts</span>'
        "</div>"
    )
    sym_logo = ticker_logo_html(sym, size=20, css_class="ticker-logo ticker-logo-sm")
    rows = "".join(
        f"""<tr>
          <td class="news-time">{esc(i.get('published_at') or i.get('time') or '—')}</td>
          <td class="news-instrument">{sym_logo}</td>
          <td class="news-headline">{esc(i.get('headline'))}</td>
          <td class="news-provider">{esc(i.get('source') or i.get('provider') or 'Local')}</td>
        </tr>"""
        for i in items
    )
    return (
        header
        + f'<h2 class="tv-section-heading">Latest headlines</h2>'
        + f"<p class='muted'>{esc(sum_line)}</p>"
        + chips
        + f'<table class="news-feed-table"><thead><tr><th>Time</th><th>Instrument</th><th>Headline</th><th>Provider</th></tr></thead><tbody>{rows}</tbody></table>'
    )


def _tab_earnings(p: Dict[str, Any]) -> str:
    sym = p.get("ticker") or "TICKER"
    e = p.get("earnings_intel") or {}
    header = _tab_header("earnings_intel", p)
    if e.get("source_status") == "missing":
        return header + _empty(
            e.get("message") or "Earnings intelligence unavailable from accessible sources.",
            sym=sym,
            load_command=e.get("load_command") or f"python main.py earnings-intelligence-run --ticker {sym} --safe",
            source_status="missing",
            why_matters="Earnings timing affects options DTE selection and catalyst risk.",
            blocks="Missing earnings intel reduces earnings/options confluence.",
        )
    themes = ", ".join(e.get("key_themes") or []) or "—"
    return header + f"""
    <div class="grid">
      {_card("Summary", f'<p>{esc(e.get("summary"))}</p>')}
      {_card("Dates & Surprises", f'<p>Next: {esc(e.get("earnings_date"))}<br>EPS surprise: {esc(e.get("eps_surprise"))}</p>')}
      {_card("Themes", f'<p>{esc(themes)}</p>')}
      {_card("Sources", f'<p>{esc(", ".join(e.get("sources_used") or []))}</p>')}
    </div>"""


def _tab_analysts(p: Dict[str, Any]) -> str:
    sym = p.get("ticker") or "TICKER"
    a = p.get("analysts") or {}
    header = _tab_header("analysts", p)
    if a.get("source_status") == "missing":
        return header + _empty(
            a.get("message") or "Analyst consensus data not loaded.",
            sym=sym,
            load_command=a.get("load_command") or f"python main.py analyst-consensus --ticker {sym}",
            source_status="missing",
            why_matters="Analyst targets provide external reference — compare to system structural view.",
        )
    av = a.get("analyst_view") or {}
    sv = a.get("system_view") or {}
    return header + f"""
    <div class="grid">
      {_card("Analyst View (external)", f'<p>Target: {esc(av.get("price_target_range"))}<br>{esc(av.get("note"))}</p>')}
      {_card("System View (structure)", f'<p>Target: {esc(sv.get("target"))} · Invalidation: {esc(sv.get("invalidation"))}</p>')}
      {_card("Agreement", "<ul>" + "".join(f"<li>{esc(x)}</li>" for x in (a.get("where_they_agree") or [])) + "</ul>")}
      {_card("Conflict", "<ul>" + "".join(f"<li>{esc(x)}</li>" for x in (a.get("where_they_conflict") or [])) + "</ul><p class='muted'>This conflicts with external consensus when listed here.</p>")}
    </div>"""


def _ai_section(title: str, body: str) -> str:
    return f'<div class="card ai-section"><h4>{esc(title)}</h4>{body}</div>'


def _source_chips(items: List[Any]) -> str:
    if not items:
        return '<p class="muted">No evidence artifacts referenced.</p>'
    chips = "".join(f'<span class="chip">{esc(x)}</span>' for x in items[:12])
    return f'<div class="chip-row">{chips}</div>'


def _tab_ai(p: Dict[str, Any]) -> str:
    sym = p.get("ticker") or "TICKER"
    ai = p.get("ai_thesis") or {}
    if ai.get("source_status") == "missing":
        return _tab_header("ai_thesis", p) + _empty(
            ai.get("message") or "AI research layer not generated yet.",
            sym=sym,
            title="Source-Grounded AI Thesis unavailable",
            load_command=ai.get("load_command") or f"python main.py ai-evidence-packet --ticker {sym} --save",
            source_status="missing",
            why_matters="AI thesis synthesizes evidence into a structured research brief — rules-only works without API key.",
            blocks="Does not block technical research",
        )

    mode = ai.get("evaluation_mode") or "rules_only"
    mode_badge = "Rules-only · LLM disabled" if mode in ("rules_only", "rules-only") else f"Mode: {esc(mode)}"
    guard = ai.get("guardrail_status") or "—"
    guard_kind = "ok" if guard == "ok" else "warn" if guard == "NEEDS_REVIEW" else "neutral"
    missing = ai.get("missing_data") or []
    warnings = ai.get("guardrail_warnings") or []
    checklist = ai.get("manual_review_items") or []
    conflicts = ai.get("conflicts") or []

    warn_block = ""
    if missing or warnings:
        warn_block = f'<div class="warning-card">{" · ".join(str(x) for x in (missing[:3] + warnings[:2]))}</div>'

    hero = f"""<div class="ai-hero" id="aiThesisHero">
      <h2>Source-Grounded AI Thesis</h2>
      <div class="chip-row">
        {badge("Rules-only mode", "info")}
        {badge("Guardrails active", guard_kind if guard == "ok" else "warn")}
        {badge("Evidence packet", "neutral")}
        {badge("No model memory", "neutral")}
        {badge("Research-only", "research")}
        {badge(mode_badge, "info")}
        {badge(f"Generated: {ai.get('generated_at') or '—'}", "neutral")}
      </div>
      {warn_block}
    </div>"""

    sections = [
        _ai_section("Executive brief", f'<p>{esc(ai.get("ai_research_brief") or ai.get("summary") or "—")}</p>'),
        _ai_section("Evidence used", _source_chips(ai.get("evidence_used") or [])),
        _ai_section("Bullish case", f'<p>{esc(ai.get("bullish_thesis") or "—")}</p>'),
        _ai_section("Bearish case", f'<p>{esc(ai.get("bearish_thesis") or "—")}</p>'),
        _ai_section("Neutral case", f'<p>{esc(ai.get("neutral_thesis") or "—")}</p>'),
        _ai_section("Technical interpretation", f'<p>{esc(ai.get("technical_interpretation") or "—")}</p>'),
        _ai_section("Options interpretation", f'<p>{esc(ai.get("options_interpretation") or "—")}</p>'),
        _ai_section("News / catalyst interpretation", f'<p>{esc(ai.get("news_interpretation") or "—")}</p>'),
        _ai_section("Conflicts and missing data",
            f'<p><strong>Conflicts:</strong> {esc(", ".join(str(c) for c in conflicts) or "—")}</p>'
            f'<p><strong>Missing:</strong> {esc(", ".join(str(m) for m in missing) or "—")}</p>'),
        _ai_section("Manual review checklist",
            "<ul>" + "".join(f"<li>{esc(c)}</li>" for c in checklist[:8]) + "</ul>"
            if checklist else '<p class="muted">Review missing evidence before promotion.</p>'),
    ]

    return _tab_header("ai_thesis", p) + hero + '<div class="grid">' + "".join(sections) + "</div>"


def _tab_journal(p: Dict[str, Any]) -> str:
    sym = p.get("ticker") or "TICKER"
    j = p.get("journal") or {}
    header = _tab_header("journal", p)
    entries = j.get("entries") or []
    if not entries:
        return header + _empty(
            "No journal entries yet.",
            sym=sym,
            load_command=j.get("load_command") or f"python main.py journal-add --ticker {sym} --from-latest",
            source_status="empty",
            why_matters="Journal tracks research decisions and outcomes over time.",
        )
    rows = "".join(
        f"<tr><td>{esc(e.get('journal_id'))}</td><td>{esc(e.get('status'))}</td><td>{esc(e.get('outcome_label'))}</td></tr>"
        for e in entries[:20]
    )
    return header + f"<table><tr><th>ID</th><th>Status</th><th>Outcome</th></tr>{rows}</table>"
