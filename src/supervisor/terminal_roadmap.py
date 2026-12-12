"""FULL TERMINAL — supervisor roadmap and next-action for research terminal."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
ROADMAP_PATH = ROOT / "data" / "supervisor" / "roadmap.json"

TERMINAL_PHASES = [
    {"id": "ticker_pages", "label": "Ticker pages (/research/ticker/{TICKER})", "status": "active"},
    {"id": "company_tab", "label": "Company tab", "status": "active"},
    {"id": "technicals_tab", "label": "Technicals tab", "status": "active"},
    {"id": "patterns_validity", "label": "Pattern validity logic", "status": "active"},
    {"id": "strategy_match", "label": "Strategy match engine", "status": "active"},
    {"id": "risk_plan_tab", "label": "Risk plan tab integration", "status": "active"},
    {"id": "news_catalysts", "label": "News & catalysts tab", "status": "partial"},
    {"id": "earnings_intel", "label": "Earnings / Quartr-style intelligence", "status": "partial"},
    {"id": "analysts_tab", "label": "Analysts tab", "status": "partial"},
    {"id": "ai_thesis", "label": "AI Thesis tab", "status": "active"},
    {"id": "journal_tab", "label": "Journal / outcomes tab", "status": "active"},
    {"id": "universe_scan", "label": "Universe scanning", "status": "active"},
    {"id": "chart_viz", "label": "Interactive chart visualization", "status": "later"},
    {"id": "manual_patterns", "label": "Manual pattern annotations", "status": "active"},
]


def build_terminal_roadmap() -> Dict[str, Any]:
    from src.supervisor.supervisor_state import build_supervisor_state

    state = build_supervisor_state()
    payload = {
        "title": "ThesisIQ Full Research Terminal Roadmap",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "phases": TERMINAL_PHASES,
        "supervisor_state": {
            "system_usable_today": state.get("system_usable_today"),
            "top5_status": state.get("top5_status"),
            "dashboard_readiness": state.get("dashboard_readiness"),
        },
        "primary_routes": [
            "/research",
            "/research/ticker/{TICKER}",
            "/research/supervisor",
        ],
        "research_only": True,
    }
    ROADMAP_PATH.parent.mkdir(parents=True, exist_ok=True)
    ROADMAP_PATH.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return payload


def supervisor_next_action() -> Dict[str, Any]:
    from src.app.ticker_terminal import load_ticker_record
    from src.research.ticker_data import list_artifacts, resolve_universe_tickers

    actions: List[Dict[str, str]] = []
    core = resolve_universe_tickers("core_watchlist")
    for sym in core[:5]:
        arts = list_artifacts(sym)
        missing = [k for k, v in arts.items() if v == "missing" and k in ("risk_plan.json", "ai_evaluation.json")]
        if missing:
            actions.append(
                {
                    "priority": "high",
                    "action": f"Refresh ticker data for {sym}",
                    "command": f"python main.py ticker-refresh --ticker {sym} --safe",
                }
            )
        rec = load_ticker_record(sym)
        if rec and not (rec.get("risk_plan") or {}).get("target_price"):
            actions.append(
                {
                    "priority": "medium",
                    "action": f"Risk plan incomplete for {sym}",
                    "command": f"python main.py diagnose-risk-plan --ticker {sym} --latest",
                }
            )

    if not actions:
        actions.append(
            {
                "priority": "medium",
                "action": "Run demo workflow to validate end-to-end",
                "command": "python main.py demo-workflow --tickers PLTR AMD NVDA META TSLA --safe",
            }
        )

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "next_actions": actions[:8],
        "research_only": True,
    }
