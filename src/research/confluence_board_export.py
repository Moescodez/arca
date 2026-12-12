"""TERMINAL-4 — confluence sections for research board."""

from __future__ import annotations

from typing import Any, Dict, List

from src.research.ticker_data import load_artifact


def build_confluence_panel(tickers: List[str]) -> Dict[str, Any]:
    highest: List[Dict[str, Any]] = []
    watchlist: List[Dict[str, Any]] = []
    blocked: List[Dict[str, Any]] = []
    earnings_watch: List[Dict[str, Any]] = []
    leaders: List[Dict[str, Any]] = []

    for sym in tickers:
        sym = str(sym).upper()
        conf = load_artifact(sym, "confluence.json")
        setup = load_artifact(sym, "setup_quality.json") or {}
        if not conf:
            blocked.append({"ticker": sym, "reason": "no_confluence_data", "terminal_link": f"/research/ticker/{sym}?tab=confluence"})
            continue
        row = {
            "ticker": sym,
            "confluence_score": conf.get("confluence_score"),
            "confluence_label": conf.get("confluence_label"),
            "setup_quality_label": setup.get("setup_quality_label"),
            "strategy_match_score": conf.get("strategy_match_score"),
            "options_research_label": conf.get("options_research_label"),
            "earnings_options_status": (conf.get("earnings_options") or {}).get("earnings_options_status"),
            "top_blocker": (conf.get("blockers") or [None])[0],
            "next_action": conf.get("next_research_action"),
            "manual_review_required": conf.get("manual_review_required", True),
            "terminal_link": f"/research/ticker/{sym}?tab=confluence",
        }
        label = conf.get("confluence_label")
        if label == "HIGH_CONFLUENCE_RESEARCH":
            highest.append(row)
            leaders.append(row)
        elif label == "MODERATE_CONFLUENCE_RESEARCH":
            watchlist.append(row)
        else:
            blocked.append({**row, "reason": (conf.get("blockers") or ["low_confluence"])[0]})
        eo = conf.get("earnings_options") or {}
        if eo.get("earnings_options_status") in ("EARNINGS_TOO_CLOSE", "EARNINGS_BEFORE_EXPIRATION"):
            earnings_watch.append(row)

    highest.sort(key=lambda x: -float(x.get("confluence_score") or 0))
    leaders.sort(key=lambda x: -float(x.get("confluence_score") or 0))
    return {
        "highest_confluence_candidates": highest[:12],
        "confluence_watchlist": watchlist[:12],
        "confluence_blocked": blocked[:12],
        "earnings_options_watch": earnings_watch[:12],
        "setup_quality_leaders": leaders[:12],
        "research_only": True,
    }
