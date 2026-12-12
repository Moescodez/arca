"""TERMINAL-3 — phase completion report."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def run_terminal3_report(*, pr7_merged: bool = True, branch: str = "cursor/terminal-3-options-research-intelligence") -> Dict[str, Any]:
    from src.data.options_provider import fetch_options_chain

    probe = fetch_options_chain("AMD", min_dte=90, max_dte=180)
    payload: Dict[str, Any] = {
        "title": "TERMINAL-3 — Options Chain Research Intelligence",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "pr7_merge_status": "merged" if pr7_merged else "pending",
        "branch": branch,
        "options_provider_status": probe.get("provider_status"),
        "commands_added": [
            "options-chain",
            "options-liquidity",
            "options-research",
            "options-strategy-match",
            "options-watchlist",
            "options-report",
            "options-universe-scan",
            "options-top-research",
            "supervisor-options-status",
        ],
        "ticker_tab": "options_research on /research/ticker/{TICKER}",
        "scoring": "liquidity 0-100, strategy match 0-100, DTE 90-180 preferred",
        "known_limitations": [
            "Live options data unavailable without provider/yfinance response",
            "Historical options pricing not simulated",
            "Options analysis is research-only",
            "No execution or broker integration",
        ],
        "next_recommended_phase": "TERMINAL-4 — deployment hardening or earnings/options confluence depth",
        "research_only": True,
    }
    paths = _write(payload)
    payload["report_paths"] = paths
    return payload


def _write(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"terminal3_options_research_report_{ts}.json"
    md_path = REPORTS / f"terminal3_options_research_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [f"# {payload['title']}", "", f"PR #7: {payload['pr7_merge_status']}", f"Provider: {payload['options_provider_status']}", ""]
    for c in payload.get("commands_added") or []:
        lines.append(f"- `python main.py {c}`")
    lines.extend(["", "## Limitations"])
    for lim in payload.get("known_limitations") or []:
        lines.append(f"- {lim}")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
