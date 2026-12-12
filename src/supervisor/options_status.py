"""TERMINAL-3 — supervisor options data status."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from src.research.ticker_data import COMPANIES_ROOT, load_artifact, resolve_universe_tickers

ROOT = Path(__file__).resolve().parents[2]


def run_supervisor_options_status() -> Dict[str, Any]:
    """Research-only options supervisor status — no execution recommendations."""
    tickers = resolve_universe_tickers("core_watchlist")
    missing: List[str] = []
    stale: List[str] = []
    liquidity_blockers: List[str] = []
    manual_review: List[str] = []
    incomplete_scan = False

    partial = ROOT / "data" / "universes" / "partial_options_core_watchlist.json"
    if partial.exists():
        incomplete_scan = True

    for sym in tickers:
        research = load_artifact(sym, "options_research.json")
        strategy = load_artifact(sym, "options_strategy_match.json")
        if not research:
            missing.append(sym)
            continue
        if research.get("status") == "missing":
            missing.append(sym)
        if research.get("provider_status") in ("STALE", "NOT_AVAILABLE"):
            stale.append(sym)
        sm = strategy or research.get("strategy_match") or {}
        if sm.get("blocker_reason") == "poor_liquidity":
            liquidity_blockers.append(sym)
        if sm.get("manual_review_required"):
            manual_review.append(sym)

    actions = []
    if missing:
        actions.append({"priority": "high", "action": "Refresh options chain for missing tickers", "command": "python main.py options-universe-scan --universe core_watchlist --safe"})
    if liquidity_blockers:
        actions.append({"priority": "medium", "action": "Inspect liquidity blockers", "command": "python main.py options-liquidity --ticker AMD"})
    if manual_review:
        actions.append({"priority": "medium", "action": "Evaluate manual review options candidates", "command": "python main.py options-top-research --universe core_watchlist --top 10"})
    if incomplete_scan:
        actions.append({"priority": "low", "action": "Complete partial options universe scan", "command": "python main.py options-universe-scan --universe core_watchlist --safe"})

    if not actions:
        actions.append({"priority": "info", "action": "Options research status nominal — review contract watchlists", "command": "python main.py options-top-research --universe core_watchlist --top 10"})

    return {
        "title": "Supervisor Options Status",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "missing_options_data": missing,
        "stale_options_data": stale,
        "liquidity_blockers": liquidity_blockers,
        "manual_review_candidates": manual_review[:15],
        "universe_scan_incomplete": incomplete_scan,
        "next_actions": actions,
        "research_only": True,
        "note": "Review options data only — no broker execution.",
    }


def format_supervisor_options_console(payload: Dict[str, Any]) -> str:
    lines = [
        f"📋 {payload.get('title')}",
        f"Missing data: {len(payload.get('missing_options_data') or [])}",
        f"Liquidity blockers: {len(payload.get('liquidity_blockers') or [])}",
        f"Manual review: {len(payload.get('manual_review_candidates') or [])}",
        "",
        "Next actions:",
    ]
    for a in payload.get("next_actions") or []:
        lines.append(f"  [{a.get('priority')}] {a.get('action')}")
        lines.append(f"    $ {a.get('command')}")
    return "\n".join(lines)
