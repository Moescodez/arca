"""TERMINAL-4 — supervisor confluence status."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List

from src.research.confluence_board_export import build_confluence_panel
from src.research.ticker_data import load_artifact, resolve_universe_tickers


def run_supervisor_confluence_status() -> Dict[str, Any]:
    tickers = resolve_universe_tickers("core_watchlist")
    panel = build_confluence_panel(tickers)
    missing = [t for t in tickers if not load_artifact(t, "confluence.json")]
    gaps = []
    for t in tickers:
        c = load_artifact(t, "confluence.json") or {}
        if c.get("missing_data"):
            gaps.append({"ticker": t, "missing": c.get("missing_data")})

    actions = []
    if missing:
        actions.append({"priority": "high", "action": "Run confluence scan for missing tickers", "command": "python main.py confluence-scan --universe core_watchlist --safe"})
    if panel.get("confluence_blocked"):
        actions.append({"priority": "medium", "action": "Inspect blocked confluence candidates", "command": "python main.py confluence-top --universe core_watchlist --top 10"})
    if panel.get("earnings_options_watch"):
        actions.append({"priority": "medium", "action": "Review earnings + options timing watchlist", "command": "python main.py earnings-options-confluence --tickers PLTR AMD NVDA"})
    if not actions:
        actions.append({"priority": "info", "action": "Review highest confluence research candidates", "command": "python main.py confluence-top --universe core_watchlist --top 10"})

    return {
        "title": "Supervisor Confluence Status",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "top_candidates": panel.get("highest_confluence_candidates") or [],
        "confluence_blockers": panel.get("confluence_blocked") or [],
        "data_gaps": gaps[:15],
        "earnings_options_conflicts": panel.get("earnings_options_watch") or [],
        "missing_confluence_data": missing,
        "next_actions": actions,
        "research_only": True,
    }


def supervisor_next_research_action() -> Dict[str, Any]:
    status = run_supervisor_confluence_status()
    actions: List[Dict[str, Any]] = list(status.get("next_actions") or [])
    if status.get("missing_confluence_data"):
        actions.insert(0, {"priority": "high", "action": "Refresh ticker before confluence", "command": f"python main.py ticker-refresh --ticker {status['missing_confluence_data'][0]} --safe"})
    actions.append({"priority": "low", "action": "Add manual pattern if chart observation pending", "command": "python main.py pattern-add --ticker AMD --type manual"})
    return {"generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "next_actions": actions[:8], "research_only": True}


def format_supervisor_confluence_console(payload: Dict[str, Any]) -> str:
    lines = [
        f"📊 {payload.get('title')}",
        f"Top candidates: {len(payload.get('top_candidates') or [])}",
        f"Blocked: {len(payload.get('confluence_blockers') or [])}",
        f"Missing data: {len(payload.get('missing_confluence_data') or [])}",
        "",
        "Next actions:",
    ]
    for a in payload.get("next_actions") or []:
        lines.append(f"  [{a.get('priority')}] {a.get('action')}")
        lines.append(f"    $ {a.get('command')}")
    return "\n".join(lines)
