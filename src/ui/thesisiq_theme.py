"""ThesisIQ design system — UI Rescue professional theme."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any, List, Optional

from src.ui.ticker_logo import (
    ticker_logo_html,
    ticker_symbol_cell_html,
)

ROOT = Path(__file__).resolve().parents[2]
CSS_PATH = ROOT / "static" / "thesisiq.css"
CSS_VERSION = "1.1"

_FALLBACK_CSS = ":root{--bg:#131722;--text:#d1d4dc}body{margin:0;background:var(--bg);color:var(--text)}"


def load_theme_css() -> str:
    if CSS_PATH.exists():
        return CSS_PATH.read_text(encoding="utf-8")
    return _FALLBACK_CSS


THEME_CSS = load_theme_css()
CSS_MARKER = "ThesisIQ Design System v5 — TradingView dark (default)"


def thesisiq_css_href() -> str:
    """Cache-busted static CSS URL for PWA / browser reload."""
    return f"/static/thesisiq.css?v={CSS_VERSION}"


def portfolio_mode_enabled() -> bool:
    import os
    return os.environ.get("THESIQ_PORTFOLIO_MODE", "").lower() in ("1", "true", "yes")


def theme_badges() -> str:
    """Single static label — not navigation (avoid looking like dead tabs)."""
    if portfolio_mode_enabled():
        return badge("Portfolio demo", "warn")
    return badge("Research-only", "research")


def esc(val: Any) -> str:
    if val is None:
        return "—"
    return html.escape(str(val))


def badge(label: str, kind: str = "neutral") -> str:
    return f'<span class="badge badge-{kind}">{esc(label)}</span>'


def cmd_chip(command: str, *, copy_label: str = "Copy") -> str:
    cmd = esc(command)
    return f"""<span class="cmd-chip" title="{cmd}">{cmd}</span>
    <button type="button" class="cmd-copy btn-sm" onclick="navigator.clipboard.writeText('{cmd}')">{esc(copy_label)}</button>"""


def breadcrumbs_html(parts: List[tuple[str, str]]) -> str:
    """Render TradingView-style breadcrumb trail. Last item is plain text."""
    if not parts:
        return ""
    items = []
    for i, (label, href) in enumerate(parts):
        if i < len(parts) - 1 and href:
            items.append(f'<a href="{esc(href)}">{esc(label)}</a><span class="breadcrumbs-sep">›</span>')
        else:
            items.append(f"<span>{esc(label)}</span>")
    return f'<nav class="breadcrumbs" aria-label="Breadcrumb">{"".join(items)}</nav>'


def tv_key_fact(label: str, value: str) -> str:
    return (
        f'<div class="tv-key-fact"><div class="tv-key-fact-label">{esc(label)}</div>'
        f'<div class="tv-key-fact-value">{esc(value)}</div></div>'
    )


_NAV_TAB_IDS = {
    "research": "markets",
    "market_pulse": "pulse",
    "assistant": "assistant",
    "supervisor": "supervisor",
    "journal": "journal",
}

_TICKER_SEARCH_ONSUBMIT = (
    "event.preventDefault(); let val = this.querySelector('input').value.toUpperCase().trim(); "
    "if (val) { window.location.href = '/research/ticker/' + val; }"
)


def ticker_search_form(*, placeholder: str = "Search ticker (e.g. QQQ)...") -> str:
    """Header ticker jump — form onsubmit, no duplicate global IDs."""
    return (
        f'<div class="tv-search-wrap">'
        f'<form onsubmit="{_TICKER_SEARCH_ONSUBMIT}">'
        f'<input type="text" placeholder="{esc(placeholder)}" aria-label="Search ticker">'
        f"</form></div>"
    )


def app_nav(active: str = "research", *, search_placeholder: str = "Search ticker (e.g. QQQ)...") -> str:
    links = [
        ("workspace", "/research/workspace", "Workspace"),
        ("research", "/research?tab=markets", "Markets"),
        ("market_pulse", "/research/market-pulse", "Pulse"),
        ("assistant", "/research/assistant", "Assistant"),
        ("supervisor", "/research/supervisor", "Supervisor"),
        ("journal", "/research/journal", "Journal"),
    ]
    items = []
    for key, href, label in links:
        cls = "active" if key == active else ""
        items.append(f'<a href="{href}" class="{cls}">{esc(label)}</a>')
    search = ticker_search_form(placeholder=search_placeholder) if active == "research" else ""
    return f"""<header class="app-header"><div class="app-header-inner">
      <div class="app-brand"><span class="app-brand-mark">A</span> ARCA</div>
      {search}
      <nav class="app-nav">{"".join(items)}</nav>
    </div></header>"""


def app_nav_spa(active_tab: str = "markets", *, search_placeholder: str = "Search ticker (e.g. QQQ)...") -> str:
    """SPA tab navigation for unified /research dashboard."""
    links = [
        ("markets", "Markets"),
        ("pulse", "Pulse"),
        ("assistant", "Assistant"),
        ("supervisor", "Supervisor"),
        ("journal", "Journal"),
    ]
    items = ['<a href="/research/workspace">Workspace</a>']
    for tab_id, label in links:
        active_cls = "active border-b-2 border-sky-500" if tab_id == active_tab else ""
        items.append(
            f'<a href="#" id="tab-link-{tab_id}" class="tab-link {active_cls}" '
            f'onclick="switchTab(\'{tab_id}\'); return false;">{esc(label)}</a>'
        )
    search = ticker_search_form(placeholder=search_placeholder)
    return f"""<header class="app-header"><div class="app-header-inner">
      <div class="app-brand"><span class="app-brand-mark">A</span> ARCA</div>
      {search}
      <nav class="app-nav">{"".join(items)}</nav>
    </div></header>"""


def pwa_head_html() -> str:
    """Progressive Web App meta tags for iPad / mobile home-screen install."""
    return """
<link rel="manifest" href="/static/manifest.json">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="ARCA">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="mobile-web-app-capable" content="yes">
<meta name="theme-color" content="#131722">
<link rel="apple-touch-icon" href="/static/icons/icon-192.svg">
"""


def page_shell(title: str, body: str, *, nav_active: str = "research", extra_head: str = "") -> str:
    return f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
{pwa_head_html()}
<link rel="stylesheet" href="{thesisiq_css_href()}">
<style>{THEME_CSS}</style>
{extra_head}
</head><body>
<div class="wrap">
{app_nav(nav_active)}
{body}
<div class="disclaimer">Research-only decision support — not financial advice, not trade execution. Manual review required.</div>
</div>
</body></html>"""


def tab_section(title: str, purpose: str, *, freshness: str = "", source: str = "") -> str:
    meta = ""
    if freshness or source:
        parts = []
        if freshness:
            parts.append(badge(freshness, "info"))
        if source:
            parts.append(badge(source, "neutral"))
        meta = f'<div class="chip-row" style="margin-top:8px">{"".join(parts)}</div>'
    return f"""<div class="tab-purpose">
      <strong>{esc(title)}</strong>
      <p class="muted" style="margin:4px 0 0">{esc(purpose)}</p>
      {meta}
    </div>"""


def empty_state(
    message: str,
    *,
    title: str = "",
    load_command: str = "",
    populate_command: str = "",
    source_status: str = "missing",
    why_matters: str = "",
    blocks: str = "",
    ticker: str = "TICKER",
) -> str:
    cmd = load_command or f"python main.py ticker-refresh --ticker {ticker} --safe"
    populate = populate_command or f"python main.py populate-workspace --tickers {ticker} --safe --fast"
    display_title = title or message
    display_text = why_matters if title else (why_matters or "Refresh local artifacts to populate this section.")
    block_html = f'<div class="chip-row">{badge(blocks, "warn")}</div>' if blocks else ""
    return f"""<div class="empty-state">
      <div class="empty-icon" aria-hidden="true">◇</div>
      <p class="empty-title">{esc(display_title)}</p>
      <p class="empty-text">{esc(display_text)}</p>
      <div class="chip-row">{badge(f"Source: {source_status}", "warn" if source_status == "missing" else "neutral")}</div>
      {block_html}
      <div class="empty-actions">{cmd_chip(cmd)}{cmd_chip(populate)}</div>
    </div>"""


def metric_card_html(title: str, value: str, sub: str = "", *, status: str = "") -> str:
    status_cls = f" status-{status}" if status else ""
    return f"""<div class="metric-card{status_cls}">
      <div class="metric-title">{esc(title)}</div>
      <div class="metric-value">{esc(value)}</div>
      <div class="metric-sub">{esc(sub)}</div>
    </div>"""
