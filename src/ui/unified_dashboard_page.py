"""Unified single-page /research dashboard — Markets, Pulse, Assistant, Supervisor, Journal."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.ui.assistant_page import render_assistant_panel_body
from src.ui.journal_page import render_journal_panel_body
from src.ui.market_pulse_page import _PULSE_EXTRA_CSS, build_market_pulse_payload, render_market_pulse_panel_body
from src.ui.research_dashboard_v2 import render_markets_panel_body, render_markets_panel_scripts
from src.ui.supervisor_page import render_supervisor_panel_body
from src.ui.thesisiq_theme import CSS_MARKER, THEME_CSS, app_nav_spa, esc, pwa_head_html, thesisiq_css_href


def _load_assistant_history(limit: int = 8) -> List[Dict[str, Any]]:
    try:
        from src.supervisor.project_memory import load_decision_log

        items = load_decision_log(limit=50)
        return [i for i in items if "assistant" in str(i.get("type", "")).lower()][:limit]
    except Exception:
        return []


def build_unified_dashboard_payload(
    *,
    active_tab: str = "markets",
    question: str = "",
    ticker: str = "",
    journal_filter: Optional[str] = None,
    journal_ticker: Optional[str] = None,
) -> Dict[str, Any]:
    from src.app.research_dashboard import build_supervisor_page_payload
    from src.research.outcome_journal import build_journal_dashboard_payload

    answer_payload = None
    if question:
        from src.assistant.answer_engine import ask

        answer_payload = ask(question, ticker=ticker or None, mode="rules-only")

    return {
        "market_pulse": build_market_pulse_payload(refresh=False) if active_tab == "pulse" else {},
        "supervisor": build_supervisor_page_payload(cached_only=True) if active_tab == "supervisor" else {},
        "journal": build_journal_dashboard_payload(status_filter=journal_filter, ticker=journal_ticker) if active_tab == "journal" else {},
        "assistant": {
            "question": question,
            "ticker": ticker,
            "answer": answer_payload,
            "history": _load_assistant_history(),
        },
    }


def _tab_switcher_script(initial_tab: str = "markets") -> str:
    tab = esc(initial_tab or "markets")
    return f"""
<script>
function switchTab(tabId) {{
  if (!['markets','pulse','assistant','supervisor','journal'].includes(tabId)) tabId = 'markets';
  if (tabId !== '{tab}') {{ location.href = '/research?tab=' + tabId; return; }}
  document.querySelectorAll('.tab-panel').forEach(panel => panel.classList.add('hidden'));
  document.getElementById('panel-' + tabId).classList.remove('hidden');
  document.querySelectorAll('.tab-link').forEach(link => link.classList.remove('active', 'border-b-2', 'border-sky-500'));
  let activeLink = document.getElementById('tab-link-' + tabId);
  if (activeLink) {{
    activeLink.classList.add('active', 'border-b-2', 'border-sky-500');
  }}
}}
document.addEventListener('DOMContentLoaded', () => {{
  const params = new URLSearchParams(location.search);
  const hash = (location.hash || '').replace('#', '');
  const tab = params.get('tab') || hash || '{tab}';
  switchTab(tab);
}});
</script>"""


def render_unified_dashboard_page(
    payload: Dict[str, Any],
    *,
    active_tab: str = "markets",
    journal_filter: Optional[str] = None,
    journal_ticker: Optional[str] = None,
) -> str:
    assistant = payload.get("assistant") or {}
    markets_body = render_markets_panel_body(spa=True)
    pulse_body = render_market_pulse_panel_body(payload.get("market_pulse")) if active_tab == "pulse" else ""
    assistant_body = render_assistant_panel_body(
        question=assistant.get("question") or "",
        ticker=assistant.get("ticker") or "",
        answer_payload=assistant.get("answer"),
        history=assistant.get("history") or [],
        spa=True,
    )
    supervisor_body = render_supervisor_panel_body(payload.get("supervisor") or {})
    journal_body = render_journal_panel_body(
        payload.get("journal") or {},
        status_filter=journal_filter,
        ticker=journal_ticker,
        spa=True,
    )

    panel_class = lambda tab: "tab-panel" if tab == active_tab else "tab-panel hidden"

    body = f"""
<div id="panel-markets" class="{panel_class("markets")}">
{markets_body}
</div>
<div id="panel-pulse" class="{panel_class("pulse")}">
{pulse_body}
</div>
<div id="panel-assistant" class="{panel_class("assistant")}">
{assistant_body}
</div>
<div id="panel-supervisor" class="{panel_class("supervisor")}">
{supervisor_body}
</div>
<div id="panel-journal" class="{panel_class("journal")}">
{journal_body}
</div>
{render_markets_panel_scripts(spa=True) if active_tab == "markets" else ""}
{_tab_switcher_script(active_tab)}
"""

    extra_head = f"""<style>
.hidden {{ display: none; }}
.tab-link.active {{ color: var(--text-primary); }}
/* {CSS_MARKER} */
</style>
{_PULSE_EXTRA_CSS}"""

    return f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>ARCA Research Terminal</title>
{pwa_head_html()}
<link rel="stylesheet" href="{thesisiq_css_href()}">
<style>{THEME_CSS}</style>
{extra_head}
</head><body>
<div class="wrap">
{app_nav_spa(active_tab)}
{body}
<div class="disclaimer">Research-only decision support — not financial advice, not trade execution. Manual review required.</div>
</div>
</body></html>"""
