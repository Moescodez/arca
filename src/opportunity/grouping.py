"""Group ranked opportunities by tier and professional category tabs."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from configs.opportunity_universes import (
    CATEGORY_BACKTEST,
    CATEGORY_TRADE_READY,
    CONSOLE_CATEGORY_ORDER,
)
from src.strategy.company_evaluation import format_company_console_line
from src.strategy.catalyst_intelligence import format_catalyst_console_line
from src.strategy.catalyst_research_engine import format_catalyst_research_console_line
from src.strategy.move_attribution import format_move_attribution_console_line
from src.opportunity.analyst_reports import format_analyst_reports_console_line
from configs.research_labels import (
    display_blocked_reason,
    display_risk_gate,
    display_tier,
    display_tier_headline_prefix,
)
from src.opportunity.tiers import (
    TIER_AVOID,
    TIER_BLOCKED,
    TIER_OPTIONS,
    TIER_TRADE_READY,
    TIER_WATCHLIST,
    build_opportunity_tiers,
)


def _has_research_board(row: Dict[str, Any]) -> bool:
    return bool(
        row.get("research_board_summary")
        or (row.get("analyst_reports") or {}).get("research_board")
    )


def _format_tier_scores_line(row: Dict[str, Any]) -> str:
    tier = row.get("opportunity_tier") or ""
    tier_display = display_tier(tier)
    tr = row.get("trade_ready_score")
    wl = row.get("watchlist_score")
    opt = row.get("options_opportunity_score")
    tr_txt = f"{tr:.0f}" if tr is not None else "N/A"
    wl_txt = f"{wl:.0f}" if wl is not None else "N/A"
    opt_txt = f"{opt:.0f}" if opt is not None else "N/A"
    primary = row.get("opportunity_score")
    primary_txt = f"{primary:.0f}" if primary is not None else "N/A"
    return (
        f"      Scores: {tier_display} | rank={primary_txt} | "
        f"hq={tr_txt} | watchlist={wl_txt} | options={opt_txt}"
    )


def build_grouped_opportunities(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Build tier lists plus sector/theme grouped_opportunities."""
    tiers = build_opportunity_tiers(records)
    grouped: Dict[str, List[Dict[str, Any]]] = {cat: [] for cat in CONSOLE_CATEGORY_ORDER}
    seen_by_cat: Dict[str, set] = {cat: set() for cat in CONSOLE_CATEGORY_ORDER}

    grouped[CATEGORY_TRADE_READY] = list(tiers["trade_ready_opportunities"])
    grouped[TIER_WATCHLIST] = list(tiers["watchlist_candidates"])
    grouped[TIER_BLOCKED] = list(tiers["blocked_interesting"])
    grouped[TIER_OPTIONS] = list(tiers["options_ideas_to_monitor"])
    grouped[TIER_AVOID] = list(tiers["avoid_weak_setups"])

    tier_keys = {
        CATEGORY_TRADE_READY,
        TIER_WATCHLIST,
        TIER_BLOCKED,
        TIER_OPTIONS,
        TIER_AVOID,
        CATEGORY_BACKTEST,
    }

    for record in records:
        ticker = record.get("ticker", "?")
        for cat in record.get("categories") or [record.get("category", "Custom Watchlist")]:
            if cat in tier_keys:
                continue
            if cat not in grouped:
                grouped[cat] = []
                seen_by_cat[cat] = set()
            if ticker in seen_by_cat[cat]:
                continue
            seen_by_cat[cat].add(ticker)
            grouped[cat].append(_summary_row(record))

    for cat in grouped:
        grouped[cat].sort(key=lambda r: (r.get("opportunity_rank") or 9999))

    return {
        "grouped_opportunities": grouped,
        "trade_ready_opportunities": tiers["trade_ready_opportunities"],
        "watchlist_candidates": tiers["watchlist_candidates"],
        "blocked_interesting": tiers["blocked_interesting"],
        "options_ideas_to_monitor": tiers["options_ideas_to_monitor"],
        "avoid_weak_setups": tiers["avoid_weak_setups"],
        "top_opportunities": tiers["trade_ready_opportunities"],
    }


def _summary_row(record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "ticker": record.get("ticker"),
        "sector": record.get("sector"),
        "theme": record.get("theme"),
        "category": record.get("category"),
        "universe": record.get("universe"),
        "setup_label": record.get("setup_label"),
        "trade_bias": record.get("trade_bias"),
        "trade_allowed": record.get("trade_allowed", False),
        "data_status": record.get("data_status"),
        "risk_status": record.get("risk_status"),
        "opportunity_score": record.get("opportunity_score"),
        "opportunity_rank": record.get("opportunity_rank"),
        "opportunity_tier": record.get("opportunity_tier"),
        "historical_dependability_label": record.get("historical_dependability_label"),
        "backtest_context_note": record.get("backtest_context_note"),
        "trade_ready_score": record.get("trade_ready_score"),
        "watchlist_score": record.get("watchlist_score"),
        "options_opportunity_score": record.get("options_opportunity_score"),
        "avoid_score": record.get("avoid_score"),
        "options_label": record.get("options_label"),
        "likely_option_style": record.get("likely_option_style"),
        "expected_holding_window": record.get("expected_holding_window"),
        "manual_chain_check_required": record.get("manual_chain_check_required"),
        "blocked_reason_summary": record.get("blocked_reason_summary"),
        "watchlist_note": record.get("watchlist_note"),
        "setup_style_category": record.get("setup_style_category"),
        "discount_label": record.get("discount_label"),
        "discount_zone_score": record.get("discount_zone_score"),
        "distance_from_20d_low": record.get("distance_from_20d_low"),
        "nearest_support": record.get("nearest_support"),
        "reclaim_signal": record.get("reclaim_signal"),
        "accumulation_watch": record.get("accumulation_watch"),
        "company_evaluation_label": record.get("company_evaluation_label"),
        "company_evaluation_score": record.get("company_evaluation_score"),
        "company_score": record.get("company_score"),
        "company_warnings": record.get("company_warnings"),
        "catalyst_type": record.get("catalyst_type"),
        "move_quality": record.get("move_quality"),
        "catalyst_score": record.get("catalyst_score"),
        "earnings_reaction_label": record.get("earnings_reaction_label"),
        "catalyst_summary": record.get("catalyst_summary"),
        "sentiment_score": record.get("sentiment_score"),
        "sentiment_signal": record.get("sentiment_signal"),
        "eps_surprise_label": record.get("eps_surprise_label"),
        "live_quote_source": record.get("live_quote_source"),
        "quartr_summary_available": record.get("quartr_summary_available"),
        "quartr_research_summary": record.get("quartr_research_summary"),
        "likely_move_driver": record.get("likely_move_driver"),
        "move_attribution_summary": record.get("move_attribution_summary"),
        "move_start_date": record.get("move_start_date"),
        "move_pct_since_start": record.get("move_pct_since_start"),
        "volume_confirmation": record.get("volume_confirmation"),
        "analyst_reports": record.get("analyst_reports"),
        "research_board_summary": record.get("research_board_summary"),
        "research_classification": (record.get("analyst_reports") or {}).get(
            "research_board", {}
        ).get("research_classification"),
    }


def format_grouped_console(
    grouped_payload: Dict[str, Any],
    *,
    verbose: bool = False,
    ranked: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Format grouped scan output. Default is compact; pass verbose=True for full desk detail."""
    if not verbose:
        from src.opportunity.console_compact import format_grouped_console_compact

        return format_grouped_console_compact(grouped_payload, ranked or [])

    return _format_grouped_console_verbose(grouped_payload)


def _format_grouped_console_verbose(grouped_payload: Dict[str, Any]) -> str:
    from configs.research_labels import CONSOLE_SECTION_HEADERS

    lines: List[str] = ["", "=" * 60, CONSOLE_SECTION_HEADERS["OPPORTUNITY_TIERS"], "=" * 60]
    lines.extend(_format_tier_headline(grouped_payload))

    lines.extend(["", "=" * 60, "CATEGORIZED OPPORTUNITIES", "=" * 60])
    grouped = grouped_payload.get("grouped_opportunities") or {}

    for cat in CONSOLE_CATEGORY_ORDER:
        rows = grouped.get(cat) or []
        if not rows:
            continue
        lines.extend(["", f"── {display_tier(cat)} ({len(rows)}) ──"])
        for row in rows[:8]:
            gate = display_risk_gate(bool(row.get("trade_allowed")))
            lines.append(
                f"  #{row.get('opportunity_rank', '?')} {row.get('ticker')} | "
                f"Rules {row.get('setup_label')} | "
                f"{row.get('trade_bias', '').upper()} | {gate}"
            )
            lines.append(_format_tier_scores_line(row))
            if row.get("risk_status"):
                lines.append(f"      Risk: {row.get('risk_status')} | Data: {row.get('data_status')}")
            if row.get("blocked_reason_summary") and row.get("opportunity_tier") != TIER_TRADE_READY:
                lines.append(
                    f"      Blocked: {display_blocked_reason(row.get('blocked_reason_summary'))}"
                )
            if row.get("watchlist_note") and row.get("opportunity_tier") == TIER_WATCHLIST:
                lines.append(f"      Note: {row.get('watchlist_note')}")
            if row.get("setup_style_category"):
                lines.append(f"      Style: {row.get('setup_style_category')}")
            if row.get("discount_label"):
                lines.append(
                    f"      Discount: {row.get('discount_label')} "
                    f"({row.get('discount_zone_score')})"
                )
            if row.get("historical_dependability_label") and not _has_research_board(row):
                note = row.get("backtest_context_note") or ""
                if len(note) > 80:
                    note = note[:77] + "…"
                lines.append(
                    f"      {row.get('ticker')} | Backtest: {row.get('historical_dependability_label')}"
                    + (f" — {note}" if note else "")
                )
            if not _has_research_board(row):
                if row.get("options_label"):
                    warn = ""
                    if row.get("options_label") in ("Too Risky", "Avoid Options"):
                        warn = " | options not clean"
                    lines.append(
                        f"      {row.get('ticker')} | {row.get('options_label')} | "
                        f"Score {row.get('options_opportunity_score')} | "
                        f"Style {row.get('likely_option_style')}{warn}"
                    )
                if row.get("company_evaluation_label"):
                    lines.append(format_company_console_line(row))
                if row.get("catalyst_type"):
                    lines.append(format_catalyst_console_line(row))
                catalyst_line = format_catalyst_research_console_line(row)
                if catalyst_line:
                    lines.append(catalyst_line)
                elif row.get("last_earnings_date") or row.get("catalyst_type"):
                    lines.append(f"      {row.get('ticker')} | Catalyst Research: not available")
                if row.get("likely_move_driver"):
                    lines.append(format_move_attribution_console_line(row))
            if _has_research_board(row):
                lines.append(format_analyst_reports_console_line(row))

    lines.append("=" * 60)
    return "\n".join(lines)


def _format_tier_headline(grouped_payload: Dict[str, Any]) -> List[str]:
    trade_ready = grouped_payload.get("trade_ready_opportunities") or []
    watchlist = grouped_payload.get("watchlist_candidates") or []
    lines: List[str] = []

    if trade_ready:
        tickers = ", ".join(r["ticker"] for r in trade_ready[:5])
        lines.append(f"{display_tier_headline_prefix(TIER_TRADE_READY)}: {tickers}")
    else:
        lines.append(f"{display_tier_headline_prefix(TIER_TRADE_READY)}: none")
        if watchlist:
            names = ", ".join(r["ticker"] for r in watchlist[:5])
            lines.append(f"{display_tier_headline_prefix(TIER_WATCHLIST)}: {names}")

    blocked = grouped_payload.get("blocked_interesting") or []
    if blocked:
        names = ", ".join(r["ticker"] for r in blocked[:5])
        lines.append(f"{display_tier_headline_prefix(TIER_BLOCKED)}: {names}")

    options_ideas = grouped_payload.get("options_ideas_to_monitor") or []
    if options_ideas:
        names = ", ".join(r["ticker"] for r in options_ideas[:5])
        lines.append(f"{display_tier_headline_prefix(TIER_OPTIONS)}: {names}")

    avoid = grouped_payload.get("avoid_weak_setups") or []
    if avoid:
        names = ", ".join(r["ticker"] for r in avoid[:5])
        lines.append(f"{display_tier_headline_prefix(TIER_AVOID)}: {names}")

    options_ready = [
        r for r in (grouped_payload.get("trade_ready_opportunities") or [])
        if r.get("options_label") == "Options Suitable"
    ]
    if options_ready:
        names = ", ".join(r["ticker"] for r in options_ready[:5])
        lines.append(f"Options Suitable (chain check required): {names}")

    return lines
