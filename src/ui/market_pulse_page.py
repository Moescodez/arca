"""Phase 13-Lite — Market Pulse dashboard page."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.research.market_pulse import load_latest_market_pulse, run_market_pulse
from src.ui.thesisiq_theme import CSS_MARKER, THEME_CSS, app_nav, badge, cmd_chip, esc, page_shell


def _mood_badge(mood: str) -> str:
    kind = {
        "Bullish": "ok",
        "Bearish": "warn",
        "Mixed": "info",
        "Choppy": "warn",
        "Missing Key Data": "neutral",
    }.get(mood, "neutral")
    return badge(mood or "—", kind)


def _risk_badge(mode: str) -> str:
    kind = {
        "Risk-On": "ok",
        "Risk-Off": "warn",
        "Defensive": "info",
        "Rotation": "info",
        "Not Clean": "neutral",
    }.get(mode, "neutral")
    return badge(mode or "—", kind)


def _read_badge(label: str) -> str:
    kind = {
        "Bullish Lean": "ok",
        "Bearish Lean": "warn",
        "Mixed Tape": "info",
        "Not Clean Yet": "neutral",
        "Needs Refresh": "warn",
        "Risk Too High": "warn",
    }.get(label, "neutral")
    return badge(label or "—", kind)


def _symbol_row_html(row: Dict[str, Any]) -> str:
    sym = esc(row.get("symbol"))
    chg = row.get("change_pct")
    chg_txt = f"{chg:+.1f}%" if chg is not None else "—"
    chg_cls = "tv-green" if (chg or 0) > 0 else ("tv-red" if (chg or 0) < 0 else "")
    trend = esc(row.get("trend") or "—")
    status = row.get("status") or "ok"
    if status != "ok":
        return f'<div class="pulse-symbol pulse-missing"><span>{sym}</span><span class="muted">missing</span></div>'
    return (
        f'<div class="pulse-symbol">'
        f'<span class="pulse-sym">{sym}</span>'
        f'<span class="{chg_cls}">{esc(chg_txt)}</span>'
        f'<span class="muted">{trend}</span>'
        f'</div>'
    )


def _group_card(key: str, grp: Dict[str, Any]) -> str:
    label = grp.get("label") or key
    read = grp.get("read_label") or "Needs Refresh"
    detail = grp.get("detail") or ""
    highlights = grp.get("highlights") or []
    hi_txt = ", ".join(highlights[:3]) if highlights else detail
    symbols = grp.get("symbols") or []
    sym_html = "".join(_symbol_row_html(s) for s in symbols[:6])
    return f"""<div class="card pulse-group-card">
      <div class="pulse-group-head">
        <h3>{esc(label)}</h3>
        {_read_badge(read)}
      </div>
      <p class="muted pulse-detail">{esc(hi_txt)}</p>
      <div class="pulse-symbols">{sym_html or '<span class="muted">No data</span>'}</div>
    </div>"""


def build_market_pulse_payload(*, refresh: bool = False) -> Dict[str, Any]:
    if refresh:
        return run_market_pulse(fast=True, save=True)
    cached = load_latest_market_pulse()
    if cached:
        return cached
    return {"market_mood": "Missing Key Data", "risk_mode": "Not Clean",
            "final_label": "Needs Refresh", "groups": {},
            "what_to_watch": ["No saved Market Pulse report. Run market-pulse --save to populate it."]}


def render_market_pulse_panel_body(payload: Optional[Dict[str, Any]] = None) -> str:
    """Render market pulse HTML fragment."""
    data = payload or build_market_pulse_payload(refresh=False)
    mood = data.get("market_mood") or "Missing Key Data"
    risk = data.get("risk_mode") or "Not Clean"
    final = data.get("final_label") or "Keep Watching"
    generated = data.get("generated_at") or "—"
    groups = data.get("groups") or {}
    watch: List[str] = data.get("what_to_watch") or []

    group_order = (
        "core_index",
        "volatility",
        "tech_ai_semis",
        "rates_bonds",
        "dollar_commodities",
        "sectors",
        "crypto_risk",
    )
    cards = "".join(_group_card(k, groups[k]) for k in group_order if k in groups)
    watch_items = "".join(f"<li>{esc(w)}</li>" for w in watch) or "<li class='muted'>Run market-pulse --save to refresh</li>"

    body = f"""
  <section class="hero-compact">
    <h1 class="screener-title">Market Pulse</h1>
    <p class="screener-subtitle">Rules-only market context · no LLM · research-only · not trade advice</p>
    <p class="muted">Last run: {esc(generated)}</p>
  </section>

  <div class="metric-strip" style="margin-bottom:20px">
    <div class="metric-card">
      <div class="metric-label">Market Mood</div>
      <div class="metric-value">{_mood_badge(mood)}</div>
    </div>
    <div class="metric-card">
      <div class="metric-label">Risk Mode</div>
      <div class="metric-value">{_risk_badge(risk)}</div>
    </div>
    <div class="metric-card">
      <div class="metric-label">Read</div>
      <div class="metric-value">{_read_badge(final)}</div>
    </div>
  </div>

  <div class="section-label">Group reads</div>
  <div class="grid-2 pulse-grid">{cards}</div>

  <div class="section-label">What to Watch Today</div>
  <div class="card">
    <ul class="pulse-watch-list">{watch_items}</ul>
    <div style="margin-top:12px">{cmd_chip("python main.py market-pulse --save")}</div>
  </div>
"""
    return body


_PULSE_EXTRA_CSS = f"""<style>
.pulse-grid {{ gap: 14px; }}
.pulse-group-card h3 {{ margin: 0; font-size: 15px; }}
.pulse-group-head {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 8px; }}
.pulse-detail {{ font-size: 13px; margin: 0 0 10px; }}
.pulse-symbols {{ display: flex; flex-wrap: wrap; gap: 8px; }}
.pulse-symbol {{ display: flex; gap: 8px; align-items: center; padding: 6px 10px; border-radius: 8px; background: var(--surface); border: 1px solid var(--border); font-size: 13px; }}
.pulse-sym {{ font-weight: 600; min-width: 48px; }}
.pulse-watch-list {{ margin: 0; padding-left: 18px; }}
.pulse-watch-list li {{ margin-bottom: 6px; }}
.tv-green {{ color: var(--tv-green, #089981); }}
.tv-red {{ color: var(--tv-red, #F23645); }}
/* {CSS_MARKER} */
</style>"""


def render_market_pulse_page(payload: Optional[Dict[str, Any]] = None) -> str:
    body = render_market_pulse_panel_body(payload)
    return page_shell("Market Pulse — ARCA", body, nav_active="market_pulse", extra_head=_PULSE_EXTRA_CSS)
