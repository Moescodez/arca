"""TERMINAL-3 — options sections for research board payload."""

from __future__ import annotations

from typing import Any, Dict, List

from src.research.ticker_data import load_artifact


def build_options_research_panel(tickers: List[str]) -> Dict[str, Any]:
    candidates: List[Dict[str, Any]] = []
    watchlist: List[Dict[str, Any]] = []
    blocked: List[Dict[str, Any]] = []

    for sym in tickers:
        sym = str(sym).upper()
        research = load_artifact(sym, "options_research.json")
        strategy = load_artifact(sym, "options_strategy_match.json") or {}
        if not research and not strategy:
            blocked.append({"ticker": sym, "reason": "no_options_data"})
            continue
        label = strategy.get("strategy_label") or "NO_VALID_OPTIONS_RESEARCH"
        row = {
            "ticker": sym,
            "strategy_label": label,
            "match_score": strategy.get("options_strategy_match_score"),
            "liquidity_status": (research or {}).get("liquidity_summary"),
            "blocker_reason": strategy.get("blocker_reason"),
            "manual_review_required": strategy.get("manual_review_required", True),
            "terminal_link": f"/research/ticker/{sym}?tab=options_research",
        }
        if label in ("STRONG_RESEARCH_MATCH", "MODERATE_RESEARCH_MATCH"):
            candidates.append(row)
        elif label == "WEAK_RESEARCH_MATCH":
            watchlist.append(row)
        else:
            reason = strategy.get("blocker_reason") or "no_valid_contract"
            blocked.append({**row, "reason": reason})

    return {
        "options_research_candidates": candidates[:12],
        "options_watchlist": watchlist[:12],
        "options_blocked": blocked[:12],
        "research_only": True,
    }
