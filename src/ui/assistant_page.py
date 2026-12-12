"""Phase 11 — polished dark-theme assistant page."""

from __future__ import annotations

from src.assistant.answer_engine import ask
from src.ui.thesisiq_theme import cmd_chip, esc, page_shell, theme_badges


def _build_answer_html(question: str, answer_payload=None) -> str:
    if not question:
        return ""
    result = answer_payload
    if result is None:
        result = ask(question, ticker=None, mode="rules-only")
    if isinstance(result, dict):
        direct = result.get("direct_answer", "")
        evidence = result.get("evidence") or []
        missing = result.get("missing_data") or []
        cmds = result.get("suggested_commands") or []
    else:
        direct = result.direct_answer
        evidence = [e.to_dict() for e in result.evidence]
        missing = result.missing_data
        cmds = result.suggested_commands

    ev_items = "".join(
        f'<div class="chip-row"><span class="chip">{esc(e.get("section"))}: {esc(str(e.get("summary", ""))[:80])}</span>'
        f'<span class="chip muted">{esc(e.get("artifact_path", ""))}</span></div>'
        for e in evidence[:8]
    ) or '<p class="muted">No evidence retrieved.</p>'
    miss_items = "".join(f"<li>{esc(m)}</li>" for m in missing) or "<li class='muted'>None flagged</li>"
    cmd_items = "".join(f"<div style='margin-top:6px'>{cmd_chip(c)}</div>" for c in cmds[:4])

    return f"""
        <div class="card" id="assistantAnswer">
          <h2>Answer</h2>
          <p style="font-size:16px;line-height:1.6;color:var(--text-primary)">{esc(direct)}</p>
        </div>
        <div class="grid-2">
          <div class="card" id="assistantSources"><h2>Retrieved sources</h2>{ev_items}</div>
          <div class="card" id="assistantMissing"><h2>Missing / stale data</h2><ul>{miss_items}</ul></div>
        </div>
        <div class="card"><h2>Suggested commands</h2>{cmd_items}</div>"""


def _history_html(history: list) -> str:
    if not history:
        return '<p class="muted">No Q&amp;A history yet — ask a question above.</p>'
    rows = []
    for item in history[:8]:
        summary = item.get("summary") or item.get("title") or item.get("type") or "—"
        ts = str(item.get("timestamp") or item.get("generated_at") or "")[:19]
        rows.append(f"<li><span class='muted'>{esc(ts)}</span> — {esc(summary)}</li>")
    return f"<ul class='supervisor-list'>{''.join(rows)}</ul>"


def render_assistant_panel_body(
    *,
    question: str = "",
    ticker: str = "",
    answer_payload=None,
    history: list | None = None,
    spa: bool = False,
) -> str:
    answer_html = _build_answer_html(question, answer_payload) if question else ""
    form_action = "/research" if spa else "/research/assistant"
    hidden_tab = '<input type="hidden" name="tab" value="assistant">' if spa else ""
    sample_questions = (
        "What is AMD's current thesis?",
        "Why is AMD blocked?",
        "What should I review next?",
        "Compare AMD and NVDA technical structure.",
        "Which tickers have stale data?",
    )
    if spa:
        chips = "".join(
            f'<a class="chip" href="/research?tab=assistant&q={esc(q.replace(" ", "+"))}">{esc(q)}</a>'
            for q in sample_questions
        )
    else:
        chips = "".join(
            f'<a class="chip" href="/research/assistant?q={esc(q.replace(" ", "+"))}">{esc(q)}</a>'
            for q in sample_questions
        )
    q_val = esc(question)
    t_val = esc(ticker)
    history_block = _history_html(history or [])

    return f"""
  <section class="hero-compact hero-centered">
    <h1 class="page-title">Ask ARCA</h1>
    <p class="page-subtitle">Ask questions across local research artifacts, board records, journals, technicals, risk plans, and AI briefs.</p>
    <div class="theme-badge-row">{theme_badges()}</div>
  </section>
  <form class="card profile-card" method="get" action="{form_action}" style="max-width:720px;margin:0 auto 18px">
    {hidden_tab}
    <label class="section-label" style="margin-top:0">Your question</label>
    <input class="assistant-query-box" name="q" type="search" placeholder="What is AMD's current thesis?" value="{q_val}">
    <input name="ticker" type="search" placeholder="Optional ticker hint (AMD)" value="{t_val}" style="width:220px;padding:10px 14px;margin-top:12px;border-radius:var(--radius-sm);border:1px solid var(--border);background:var(--surface);color:var(--text-primary)">
    <button type="submit" class="btn btn-primary" style="margin-top:14px">Ask ARCA</button>
  </form>
  <div class="chip-row" style="justify-content:center;margin:0 auto 20px;max-width:720px">{chips}</div>
  <div class="card" style="max-width:720px;margin:0 auto 18px">
    <h2>Q&amp;A history</h2>
    {history_block}
  </div>
  {answer_html}
"""


def render_assistant_page(*, question: str = "", ticker: str = "", answer_payload=None) -> str:
    body = render_assistant_panel_body(
        question=question,
        ticker=ticker,
        answer_payload=answer_payload,
        spa=False,
    )
    return page_shell("Ask ARCA", body, nav_active="assistant")
