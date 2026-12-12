"""Research outcome journal — polished dark theme."""

from __future__ import annotations

from typing import Any, Dict, Optional

from src.ui.thesisiq_theme import badge, cmd_chip, esc, metric_card_html, page_shell


def _filter_pill(label: str, href: str, *, active: bool) -> str:
    cls = "tv-filter-pill active" if active else "tv-filter-pill"
    return f'<a href="{href}" class="{cls}">{esc(label)}</a>'


def _status_badge(status: str) -> str:
    low = (status or "").lower()
    if low == "open":
        kind = "info"
    elif low == "target_hit":
        kind = "ok"
    elif low == "invalidation_hit":
        kind = "warn"
    else:
        kind = "neutral"
    return badge(status or "—", kind)


def render_journal_panel_body(
    payload: Dict[str, Any],
    *,
    status_filter: Optional[str] = None,
    ticker: Optional[str] = None,
    spa: bool = False,
) -> str:
    """Render journal HTML fragment from build_journal_dashboard_payload() output."""
    entries = payload.get("entries") or []
    rows = []
    for e in entries:
        out = e.get("outcome") or {}
        sym = esc(e.get("ticker"))
        ret = out.get("current_return_pct", "—")
        vs_spy = out.get("relative_return_vs_spy", "—")
        rows.append(
            f"<tr>"
            f'<td><a href="/research/ticker/{sym}">{sym}</a></td>'
            f"<td>{esc(e.get('research_type'))}</td>"
            f"<td>{_status_badge(str(e.get('status') or ''))}</td>"
            f"<td>{esc(e.get('ai_label') or e.get('final_research_label'))}</td>"
            f'<td class="col-num">{esc(ret)}</td>'
            f'<td class="col-num">{esc(vs_spy)}</td>'
            f"<td>{esc(out.get('outcome_label'))}</td>"
            f"</tr>"
        )

    if rows:
        table_body = "".join(rows)
    else:
        cmd = esc(payload.get("suggested_command") or "python main.py journal-add --ticker TICKER --from-latest")
        table_body = (
            f'<tr><td colspan="7" class="empty-table">'
            f'No journal entries. Run: <span class="cmd-chip">{cmd}</span></td></tr>'
        )

    filt = (status_filter or "").lower()
    if spa:
        base = "/research?tab=journal"
        filter_bar = (
            '<div class="tv-filter-bar" style="margin-bottom:14px">'
            f'{_filter_pill("All", base, active=not filt)}'
            f'{_filter_pill("Open", f"{base}&filter=open", active=filt == "open")}'
            f'{_filter_pill("Target hit", f"{base}&filter=target_hit", active=filt == "target_hit")}'
            f'{_filter_pill("Invalidation hit", f"{base}&filter=invalidation_hit", active=filt == "invalidation_hit")}'
            "</div>"
        )
        clear_href = base
    else:
        filter_bar = (
            '<div class="tv-filter-bar" style="margin-bottom:14px">'
            f'{_filter_pill("All", "/research/journal", active=not filt)}'
            f'{_filter_pill("Open", "/research/journal?filter=open", active=filt == "open")}'
            f'{_filter_pill("Target hit", "/research/journal?filter=target_hit", active=filt == "target_hit")}'
            f'{_filter_pill("Invalidation hit", "/research/journal?filter=invalidation_hit", active=filt == "invalidation_hit")}'
            "</div>"
        )
        clear_href = "/research/journal"

    ticker_chip = ""
    if ticker:
        sym = esc(ticker.upper())
        ticker_chip = (
            f'<div class="chip-row" style="margin-bottom:12px">'
            f'{badge(f"Ticker: {sym}", "info")}'
            f'<a class="chip" href="{clear_href}">Clear filter</a>'
            f"</div>"
        )

    metrics = f"""<div class="metric-strip" style="margin-bottom:20px">
      {metric_card_html("Open", str(payload.get("open_count", 0)), "Active entries")}
      {metric_card_html("Target hits", str(payload.get("target_hits", 0)), "Thesis validated")}
      {metric_card_html("Invalidations", str(payload.get("invalidation_hits", 0)), "Thesis broken")}
      {metric_card_html("Total", str(payload.get("count", 0)), "Filtered view")}
    </div>"""

    body = f"""
  <section class="hero-compact">
    <h1 class="screener-title">Research Journal</h1>
    <p class="screener-subtitle">Research accountability only — not trade execution. Theoretical returns vs benchmarks.</p>
  </section>
  {metrics}
  {ticker_chip}
  {filter_bar}
  <div class="table-panel">
    <div class="table-toolbar"><strong>Outcome journal</strong></div>
    <div class="table-wrap">
      <table class="screener-table">
        <thead>
          <tr>
            <th>Ticker</th><th>Type</th><th>Status</th><th>Label</th>
            <th class="col-num">Return %</th><th class="col-num">vs SPY</th><th>Outcome</th>
          </tr>
        </thead>
        <tbody>{table_body}</tbody>
      </table>
    </div>
  </div>
  <div class="card" style="margin-top:16px">
    <p class="muted" style="margin:0">Add entries from latest research evaluation or manual review.</p>
    <div style="margin-top:10px">{cmd_chip(payload.get("suggested_command") or "python main.py journal-add --ticker TICKER --from-latest")}</div>
  </div>
"""
    return body


def render_journal_page(
    payload: Dict[str, Any],
    *,
    status_filter: Optional[str] = None,
    ticker: Optional[str] = None,
) -> str:
    """Render full journal page from build_journal_dashboard_payload() output."""
    body = render_journal_panel_body(payload, status_filter=status_filter, ticker=ticker, spa=False)
    return page_shell("Research Journal — ARCA", body, nav_active="journal")
