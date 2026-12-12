"""
Phase L3 — Research Board narrative from analyst_reports (L2 envelope).

Synthesizes desk reports into a concise research classification — not trade instructions.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from configs.research_labels import display_tier

CLASSIFICATIONS = (
    "High-Quality Candidate",
    "Strong Watchlist Candidate",
    "Needs More Confirmation",
    "Risk Problem",
    "Weak Evidence",
    "Avoid / Poor Evidence",
)

_TIER_BASE_CLASSIFICATION = {
    "Trade-Ready Opportunities": "High-Quality Candidate",
    "Watchlist Candidates": "Strong Watchlist Candidate",
    "Blocked But Interesting": "Needs More Confirmation",
    "Options Ideas To Monitor": "Strong Watchlist Candidate",
    "Avoid / Weak Setups": "Avoid / Poor Evidence",
}

_STRONG_FUNDAMENTALS = ("Elite Foundation", "Strong Foundation", "Good Speculative")
_STRONG_TECHNICAL = ("A", "B")
_WEAK_TECHNICAL = ("C", "No Trade")
_OPTIONS_NOT_CLEAN = ("Too Risky", "Avoid Options")

_TRADE_COMMAND_TOKENS = (
    "buy now",
    "sell now",
    "take trade",
    "take the trade",
    "you should trade",
    "go long now",
    "go short now",
    "trade-ready",
    "paper trade",
)


def build_research_board_narrative(
    record: Dict[str, Any],
    analyst_reports: Dict[str, Any],
) -> Dict[str, Any]:
    """Build Research Board summary fields from seven desk reports."""
    fund = analyst_reports.get("fundamentals") or {}
    tech = analyst_reports.get("technical") or {}
    bt = analyst_reports.get("backtest") or {}
    cat = analyst_reports.get("catalyst_quartr") or {}
    opts = analyst_reports.get("options") or {}
    risk = analyst_reports.get("risk") or {}

    classification = _resolve_classification(record, analyst_reports)
    consensus = _resolve_consensus(analyst_reports, record)
    strengths = _narrative_strengths(fund, tech, bt, cat, record)
    risks = _narrative_risks(fund, tech, bt, opts, risk, record)
    confirmation = _confirmation_needed(record, risk, tech, opts)
    questions = _questions_before_deciding(record, analyst_reports, classification)
    expression = _best_expression_research_view(record, opts, tech, fund, classification)
    final_summary = _compose_final_summary(
        record=record,
        classification=classification,
        consensus=consensus,
        strengths=strengths,
        risks=risks,
        fund=fund,
        tech=tech,
        bt=bt,
        cat=cat,
        expression=expression,
    )

    board = {
        "research_classification": classification,
        "analyst_consensus": consensus,
        "key_strengths": strengths,
        "key_risks": risks,
        "confirmation_needed": confirmation,
        "questions_to_answer_before_deciding": questions,
        "final_research_summary": final_summary,
        "best_expression_research_view": expression,
        "opportunity_quality": record.get("opportunity_score"),
    }
    _assert_no_trade_commands(_board_text_blob(board))
    return board


def enrich_research_board_summary(record: Dict[str, Any]) -> Dict[str, Any]:
    """Attach research_board_summary and refresh analyst_reports.research_board."""
    reports = record.get("analyst_reports") or {}
    if not reports.get("fundamentals"):
        from src.opportunity.analyst_reports import build_analyst_reports

        reports = build_analyst_reports(record)

    board = build_research_board_narrative(record, reports)
    reports = {**reports, "research_board": board}
    return {"analyst_reports": reports, "research_board_summary": board}


def _truncate_console_phrase(text: str, max_len: int = 42) -> str:
    s = str(text).strip()
    return s if len(s) <= max_len else s[: max_len - 1] + "…"


def _board_payload(record: Dict[str, Any]) -> Dict[str, Any]:
    return record.get("research_board_summary") or (
        (record.get("analyst_reports") or {}).get("research_board") or {}
    )


def format_research_board_compact_line(record: Dict[str, Any], *, max_len: int = 150) -> str:
    """One-line Research Board summary for compact console (max 1–2 lines)."""
    board = _board_payload(record)
    if not board:
        return ""
    summary = (board.get("final_research_summary") or "").strip()
    if not summary:
        parts = [
            board.get("research_classification"),
            board.get("analyst_consensus"),
        ]
        summary = " — ".join(str(p) for p in parts if p)
    if len(summary) > max_len:
        summary = summary[: max_len - 1] + "…"
    if board.get("research_classification") == "High-Quality Candidate":
        summary = f"{summary} (manual review required)" if summary else "Manual review required"
    return f"      Board: {summary}" if summary else ""


def format_research_board_console(record: Dict[str, Any]) -> str:
    """Short multi-line Research Board block for console (verbose mode)."""
    ticker = record.get("ticker", "?")
    board = _board_payload(record)
    if not board:
        return ""

    strengths = [
        _truncate_console_phrase(s) for s in (board.get("key_strengths") or [])[:3]
    ]
    risks = [_truncate_console_phrase(r) for r in (board.get("key_risks") or [])[:3]]
    strength_txt = ", ".join(strengths) if strengths else "none noted"
    risk_txt = ", ".join(risks) if risks else "none noted"
    questions = board.get("questions_to_answer_before_deciding") or []
    q_lines = [f"        - {q}" for q in questions[:2]]

    lines = [
        f"      {ticker} Research Board:",
        f"        Classification: {board.get('research_classification', 'Unclassified')}",
        f"        Consensus: {board.get('analyst_consensus', 'Unknown')}",
        f"        Strengths: {strength_txt}",
        f"        Risks: {risk_txt}",
    ]
    confirm = board.get("confirmation_needed") or ""
    if confirm:
        lines.append(f"        Confirmation: {_truncate_console_phrase(confirm, 72)}")
    expr = board.get("best_expression_research_view") or ""
    if expr:
        lines.append(f"        Expression: {_truncate_console_phrase(expr, 72)}")
    if q_lines:
        lines.append("        Questions:")
        lines.extend(q_lines)
    summary = board.get("final_research_summary") or ""
    if summary:
        short = summary if len(summary) <= 200 else summary[:197] + "…"
        lines.append(f"        Summary: {short}")
    return "\n".join(lines)


def _foundation_label(fund: Dict[str, Any]) -> str:
    return (
        fund.get("foundation_label")
        or fund.get("company_label")
        or fund.get("fundamentals_grade")
        or ""
    )


def _resolve_classification(record: Dict[str, Any], reports: Dict[str, Any]) -> str:
    tier = record.get("opportunity_tier") or ""
    classification = _TIER_BASE_CLASSIFICATION.get(tier) or display_tier(tier)
    if classification not in CLASSIFICATIONS:
        classification = "Needs More Confirmation"

    risk = reports.get("risk") or {}
    if risk.get("risk_label") == "BAD_RISK":
        if classification == "High-Quality Candidate":
            classification = "Risk Problem"
        elif classification == "Strong Watchlist Candidate":
            classification = "Risk Problem"

    bt = reports.get("backtest") or {}
    edge = (bt.get("backtest_edge_label") or "").upper()
    if edge == "AVOID":
        if classification == "High-Quality Candidate":
            classification = "Avoid / Poor Evidence"
        elif classification not in ("Risk Problem", "Avoid / Poor Evidence"):
            classification = "Weak Evidence"

    tech = reports.get("technical") or {}
    grade = tech.get("technical_grade") or record.get("setup_label")
    if grade in _WEAK_TECHNICAL and classification == "High-Quality Candidate":
        classification = "Weak Evidence"

    if record.get("opportunity_tier") == "Avoid / Weak Setups":
        classification = "Avoid / Poor Evidence"

    return classification


def _resolve_consensus(reports: Dict[str, Any], record: Dict[str, Any]) -> str:
    supportive = 0
    total = 6

    fund = reports.get("fundamentals") or {}
    if _foundation_label(fund) in _STRONG_FUNDAMENTALS:
        supportive += 1

    tech = reports.get("technical") or {}
    if tech.get("technical_grade") in _STRONG_TECHNICAL:
        supportive += 1

    bt = reports.get("backtest") or {}
    if bt.get("backtest_edge_label") in ("DEPENDABLE", "DEVELOPING", "PROMISING"):
        supportive += 1
    elif bt.get("backtest_edge_label") == "AVOID":
        supportive -= 1

    if (reports.get("catalyst_quartr") or {}).get("catalyst_score") is not None:
        try:
            if float((reports.get("catalyst_quartr") or {})["catalyst_score"]) >= 45:
                supportive += 1
        except (TypeError, ValueError):
            pass

    opts = reports.get("options") or {}
    if opts.get("options_label") in ("Options Suitable", "Needs Chain Check"):
        supportive += 1
    elif opts.get("options_label") in _OPTIONS_NOT_CLEAN:
        supportive -= 1

    risk = reports.get("risk") or {}
    if risk.get("risk_label") == "OK" and record.get("trade_allowed"):
        supportive += 1
    elif risk.get("risk_label") == "BAD_RISK":
        supportive -= 1

    if supportive >= 4:
        return "Supportive"
    if supportive >= 2:
        return "Mixed"
    return "Limited"


def _narrative_strengths(
    fund: Dict[str, Any],
    tech: Dict[str, Any],
    bt: Dict[str, Any],
    cat: Dict[str, Any],
    record: Dict[str, Any],
) -> List[str]:
    out: List[str] = []
    fg = _foundation_label(fund)
    if fg in _STRONG_FUNDAMENTALS:
        out.append("strong foundation")
    elif fg and fg not in ("Missing Data", "ETF / Foundation N/A"):
        out.append(f"fundamentals {fg.lower()}")

    tg = tech.get("technical_grade")
    if tg in _STRONG_TECHNICAL:
        out.append("directional setup")
    bias = tech.get("technical_bias")
    if bias in ("long", "short") and "directional setup" not in out:
        out.append(f"{bias} bias")

    if record.get("catalyst_research_available") or record.get("quartr_summary_available"):
        src = record.get("catalyst_research_source") or ("quartr_manual" if record.get("quartr_summary_available") else "automated")
        out.append(f"Catalyst Research on file ({src})")

    edge = bt.get("backtest_edge_label")
    if edge in ("DEPENDABLE", "DEVELOPING"):
        out.append(f"backtest {edge.lower()}")

    if cat.get("move_driver") and cat.get("move_driver") != "Unknown":
        out.append(f"move driver: {cat.get('move_driver').lower()}")

    if len(out) < 3:
        for s in fund.get("company_strengths") or []:
            if len(out) >= 3:
                break
            short = str(s).split(";")[0].lower()[:32]
            if short and short not in out and "/" not in short:
                out.append(short)

    return out[:4] if out else ["limited strengths tagged"]


def _narrative_risks(
    fund: Dict[str, Any],
    tech: Dict[str, Any],
    bt: Dict[str, Any],
    opts: Dict[str, Any],
    risk: Dict[str, Any],
    record: Dict[str, Any],
) -> List[str]:
    out: List[str] = []

    if risk.get("risk_label") == "BAD_RISK":
        out.append("risk gate failed")
    rr = risk.get("rr_quality")
    if rr == "BAD":
        out.append("R/R weak")
    for b in (risk.get("risk_blockers") or [])[:2]:
        short = str(b).lower()
        if "r/r" in short or "risk/reward" in short:
            out.append("R/R weak")
        elif short not in out:
            out.append(short[:50])

    edge = bt.get("backtest_edge_label")
    if edge == "AVOID":
        out.append("weak historical pattern evidence")
    elif edge == "WEAK":
        out.append("backtest edge weak")
    elif not record.get("backtest_context_available"):
        out.append("backtest context incomplete")

    ol = opts.get("options_label")
    if ol in _OPTIONS_NOT_CLEAN:
        out.append("options not clean for research")

    if not record.get("catalyst_research_available") and not record.get("document_context_available"):
        out.append("Catalyst Research missing")

    for w in (fund.get("company_risks") or [])[:2]:
        if len(out) >= 6:
            break
        out.append(str(w)[:50])

    return list(dict.fromkeys(out))[:6] if out else ["review risk desk for blockers"]


def _confirmation_needed(
    record: Dict[str, Any],
    risk: Dict[str, Any],
    tech: Dict[str, Any],
    opts: Dict[str, Any],
) -> str:
    parts: List[str] = []
    if risk.get("risk_label") != "OK":
        parts.append("tighter invalidation")
        parts.append("better R/R")
    vol = record.get("volume_confirmation")
    if vol == "Not confirmed":
        parts.append("stronger volume confirmation")
    elif record.get("catalyst_volume_spike_ratio") is not None:
        try:
            if float(record["catalyst_volume_spike_ratio"]) < 1.2:
                parts.append("stronger volume confirmation")
        except (TypeError, ValueError):
            pass
    if opts.get("manual_chain_check_required"):
        parts.append("manual option chain review")
    if record.get("blocked_reason_summary"):
        parts.append("resolve blockers in risk desk")
    if not parts:
        return "review desk alignment before deciding expression"
    return ", ".join(dict.fromkeys(parts))


def _questions_before_deciding(
    record: Dict[str, Any],
    reports: Dict[str, Any],
    classification: str,
) -> List[str]:
    questions: List[str] = []
    cat = reports.get("catalyst_quartr") or {}

    if not record.get("document_context_available"):
        questions.append("Run Catalyst Research or optional Quartr override if earnings context matters?")
    else:
        questions.append("Is the move earnings-supported or only momentum/volume?")

    questions.append("Is there a better entry near support/resistance?")

    opts = reports.get("options") or {}
    if opts.get("options_label") not in _OPTIONS_NOT_CLEAN:
        questions.append("Does the option chain have enough liquidity?")
    elif opts.get("options_label") in _OPTIONS_NOT_CLEAN:
        questions.append("Is stock/ETF expression cleaner than options here?")

    if classification in ("Needs More Confirmation", "Strong Watchlist Candidate"):
        questions.append("What would upgrade this to a high-quality research candidate?")

    if (cat.get("earnings_reaction") or "") == "Missing Data" and record.get("last_earnings_date"):
        questions.append("Is recent earnings reaction confirmed in catalyst desk data?")

    return list(dict.fromkeys(questions))[:5]


def _best_expression_research_view(
    record: Dict[str, Any],
    opts: Dict[str, Any],
    tech: Dict[str, Any],
    fund: Dict[str, Any],
    classification: str,
) -> str:
    ol = opts.get("options_label") or ""
    if ol in _OPTIONS_NOT_CLEAN:
        return "Stock/ETF research focus — options desk not clean"
    if ol == "Stock/ETF Better":
        return "Stock/ETF preferred over options for this setup"
    if ol == "Options Suitable":
        return "Options research candidate — manual chain check required"
    if ol == "Needs Chain Check":
        return "Options possible — verify chain liquidity manually"

    if classification in ("Avoid / Poor Evidence", "Risk Problem", "Weak Evidence"):
        return "Watchlist-only research — expression not clean"

    fg = _foundation_label(fund)
    tg = tech.get("technical_grade")
    if fg in _STRONG_FUNDAMENTALS and tg in _STRONG_TECHNICAL:
        return "Stock/ETF primary; options secondary if chain passes review"
    if tg in _STRONG_TECHNICAL and fg in ("Missing Data", "ETF / Foundation N/A"):
        return "Technical research idea — fundamentals incomplete"
    return "Research expression open — compare stock/ETF vs options desks"


def _compose_final_summary(
    *,
    record: Dict[str, Any],
    classification: str,
    consensus: str,
    strengths: List[str],
    risks: List[str],
    fund: Dict[str, Any],
    tech: Dict[str, Any],
    bt: Dict[str, Any],
    cat: Dict[str, Any],
    expression: str,
) -> str:
    ticker = record.get("ticker", "?")
    parts: List[str] = []

    if classification in ("Risk Problem", "Avoid / Poor Evidence"):
        parts.append(f"{ticker} is interesting but not clean for high-quality research.")
    elif classification == "High-Quality Candidate":
        parts.append(f"{ticker} passes core research gates — still verify desks before deciding.")
    elif classification == "Strong Watchlist Candidate":
        parts.append(f"{ticker} is a strong watchlist research name — confirmation still needed.")
    else:
        parts.append(f"{ticker} needs more confirmation across desks.")

    fg = _foundation_label(fund)
    tg = tech.get("technical_grade")
    if fg in _STRONG_FUNDAMENTALS and tg in _WEAK_TECHNICAL:
        parts.append("Good company, weak setup.")
    elif tg in _STRONG_TECHNICAL and fg in ("Missing Data", "ETF / Foundation N/A"):
        parts.append("Technical idea, research incomplete on fundamentals.")
    elif tg in _STRONG_TECHNICAL and not record.get("document_context_available"):
        parts.append("Technical idea; Catalyst Research incomplete.")

    if bt.get("backtest_edge_label") == "AVOID":
        parts.append("Backtest desk flags weak historical pattern evidence.")

    if (cat.get("quartr_notes_summary") or "") == "" and not record.get("document_context_available"):
        parts.append("Quartr/Catalyst Research missing — do not infer catalyst quality.")

    risk_note = _risk_phrase(record, risks)
    if risk_note:
        parts.append(risk_note)

    parts.append(f"Consensus {consensus.lower()}; expression view: {expression}")
    weekly_note = str(record.get("weekly_options_entry_note") or "").strip()
    if weekly_note:
        parts.append(weekly_note)
    text = " ".join(parts)
    _assert_no_trade_commands(text)
    return text


def _risk_phrase(record: Dict[str, Any], risks: List[str]) -> str:
    if "R/R weak" in risks or record.get("risk_status") == "BAD_RISK":
        fund_ok = (record.get("company_evaluation_label") in _STRONG_FUNDAMENTALS)
        if fund_ok:
            return "Fundamentals are relatively strong, but the current setup has poor R/R or risk gate issues."
    if "weak historical pattern evidence" in risks:
        return "Historical pattern evidence is weak on the backtest desk."
    return ""


def _board_text_blob(board: Dict[str, Any]) -> str:
    return " ".join(
        str(v)
        for v in [
            board.get("research_classification"),
            board.get("analyst_consensus"),
            board.get("confirmation_needed"),
            board.get("final_research_summary"),
            board.get("best_expression_research_view"),
            " ".join(board.get("key_strengths") or []),
            " ".join(board.get("key_risks") or []),
            " ".join(board.get("questions_to_answer_before_deciding") or []),
        ]
        if v
    )


def _assert_no_trade_commands(text: str) -> None:
    lower = text.lower()
    for token in _TRADE_COMMAND_TOKENS:
        if token in lower:
            raise ValueError(f"Trade-command language not allowed: {token}")
