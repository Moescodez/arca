"""
Authoritative per-ticker decision summary — reduces score confusion in output.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from configs.research_labels import display_tier


def build_decision_summary(record: Dict[str, Any]) -> Dict[str, Any]:
    """Single decision card explaining rank, tier, data trust, and next action."""
    tier = record.get("opportunity_tier") or "Unclassified"
    ticker = record.get("ticker", "?")
    setup = record.get("setup_label", "No Trade")
    bias = str(record.get("trade_bias") or "neutral").upper()
    data_status = record.get("data_status", "UNKNOWN")
    risk_status = record.get("risk_status", "UNKNOWN")
    freshness = record.get("data_freshness") or "unknown"

    score_label = _primary_score_label(tier)
    primary_score = _primary_score_value(record, tier)

    blocked = record.get("blocked_reason_summary") or ""
    watchlist_note = record.get("watchlist_note") or ""

    tier_display = display_tier(tier)
    if tier == "Trade-Ready Opportunities":
        action = "High-quality candidate — review desk reports before you decide expression"
        headline = f"{ticker} — High-Quality Candidate — Rules {setup} {bias}"
    elif tier == "Watchlist Candidates":
        action = watchlist_note or "Strong watchlist — monitor for confirmation or risk improvement"
        headline = f"{ticker} — Strong Watchlist Candidate — {setup} {bias}"
    elif tier == "Blocked But Interesting":
        action = blocked or "Needs more confirmation — resolve blockers in risk desk"
        headline = f"{ticker} — Needs More Confirmation — {setup} {bias}"
    elif tier == "Options Ideas To Monitor":
        action = "Options desk — manual chain check required (research only)"
        headline = f"{ticker} — Options research — {record.get('options_label', 'Needs Chain Check')}"
    else:
        action = blocked or "Avoid / poor evidence — weak setup or historical edge"
        headline = f"{ticker} — {tier_display} — {setup} {bias}"

    data_line = (
        f"Data {data_status} | Risk {risk_status} | Freshness {freshness} | "
        f"Source {record.get('price_basis') or record.get('price_source', 'unknown')}"
    )
    if record.get("quote_vs_close_pct") is not None:
        data_line += f" | Quote vs close {record.get('quote_vs_close_pct')}%"

    backtest = record.get("historical_dependability_label") or "INSUFFICIENT"
    discount = record.get("discount_label") or "No Discount"

    score_detail = (
        f"{score_label}={primary_score} | trade_ready={record.get('trade_ready_score')} | "
        f"watchlist={record.get('watchlist_score')} | options={record.get('options_opportunity_score')}"
    )

    integrations = record.get("data_integrations") or {}
    fund_line = integrations.get("fundamentals") or record.get("data_sources", {}).get("fundamentals", "missing")
    earn_line = integrations.get("earnings") or record.get("data_sources", {}).get("earnings", "missing")
    company_label = record.get("company_evaluation_label") or "Missing Data"
    company_score = record.get("company_evaluation_score")
    company_score_txt = (
        f"{company_score:.0f}" if company_score is not None else "N/A"
    )

    return {
        "headline": headline,
        "primary_action": action,
        "authoritative_score_label": score_label,
        "authoritative_score": primary_score,
        "score_detail": score_detail,
        "data_trust_line": data_line,
        "backtest_line": f"Backtest: {backtest} | Discount: {discount}",
        "integration_line": f"Fundamentals: {fund_line} | Earnings: {earn_line}",
        "company_line": f"Company: {company_label} ({company_score_txt})",
        "catalyst_line": (
            f"Catalyst: {record.get('catalyst_type', 'unknown')} | "
            f"{record.get('move_quality', 'Unknown')} — "
            f"{record.get('earnings_reaction_label', 'Missing Data')}"
        ),
        "quartr_line": _quartr_line(record),
        "move_attribution_line": _move_attribution_line(record),
        "move_attribution": _move_attribution_payload(record),
        "tier": tier,
    }


def format_decision_summary_console(record: Dict[str, Any]) -> str:
    card = record.get("decision_summary") or build_decision_summary(record)
    lines = [
        f"      ▶ {card.get('headline')}",
        f"        {card.get('primary_action')}",
        f"        {card.get('authoritative_score_label')} {card.get('authoritative_score')} — {card.get('backtest_line')}",
    ]
    if card.get("data_trust_line"):
        lines.append(f"        {card.get('data_trust_line')}")
    if card.get("company_line"):
        lines.append(f"        {card.get('company_line')}")
    ticker = record.get("ticker") or "?"
    if card.get("catalyst_line"):
        lines.append(f"        {ticker} | {card.get('catalyst_line')}")
    if card.get("quartr_line"):
        lines.append(f"        {ticker} | {card.get('quartr_line')}")
    if card.get("move_attribution_line"):
        lines.append(f"        {ticker} | {card.get('move_attribution_line')}")
    return "\n".join(lines)


def _move_attribution_line(record: Dict[str, Any]) -> Optional[str]:
    driver = record.get("likely_move_driver")
    if not driver:
        return None
    summary = record.get("move_attribution_summary") or ""
    short = summary[:120] + "…" if len(summary) > 120 else summary
    return f"Move: {driver} — {short}"


def _move_attribution_payload(record: Dict[str, Any]) -> Dict[str, Any]:
    """Compact payload for Phase L decision explanation engine."""
    return {
        "move_start_date": record.get("move_start_date"),
        "move_pct_since_start": record.get("move_pct_since_start"),
        "volume_confirmation": record.get("volume_confirmation"),
        "related_earnings_event": record.get("related_earnings_event"),
        "related_news_event": record.get("related_news_event"),
        "sector_aligned": record.get("sector_aligned"),
        "market_aligned": record.get("market_aligned"),
        "likely_move_driver": record.get("likely_move_driver"),
        "move_attribution_summary": record.get("move_attribution_summary"),
    }


def _quartr_line(record: Dict[str, Any]) -> Optional[str]:
    if not record.get("catalyst_research_available") and not record.get("document_context_available"):
        return "Catalyst Research: not available"
    source = record.get("catalyst_research_source") or (
        "quartr_manual" if record.get("quartr_summary_available") else "automated"
    )
    return (
        f"Catalyst Research ({source}): {record.get('management_tone_label', 'Unknown')} / "
        f"{record.get('earnings_quality_label', 'Unknown')} — "
        f"{(record.get('catalyst_research_summary') or record.get('quartr_research_summary') or '')[:100]}"
    )


def _primary_score_label(tier: str) -> str:
    if tier == "Trade-Ready Opportunities":
        return "trade_ready_score"
    if tier in ("Watchlist Candidates", "Blocked But Interesting"):
        return "watchlist_score"
    if tier == "Options Ideas To Monitor":
        return "options_opportunity_score"
    return "opportunity_score"


def _primary_score_value(record: Dict[str, Any], tier: str) -> Any:
    """Tier-specific authoritative score; falls back to opportunity_score."""
    label = _primary_score_label(tier)
    value = record.get(label)
    if value is not None:
        return value
    return record.get("opportunity_score")
