"""TERMINAL-2 — build phase completion report."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def run_terminal2_report(*, pr6_merged: bool = True, branch: str = "cursor/terminal-2-charts-data-depth") -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "title": "TERMINAL-2 — Charts, Manual Patterns, News Impact, Terminal Polish",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "pr6_merge_status": "merged" if pr6_merged else "pending",
        "branch": branch,
        "chart_implementation": {
            "status": "complete",
            "module": "src/ui/ticker_chart.py",
            "cli": "python main.py ticker-chart --ticker TICKER",
            "note": "Plotly local OHLCV — not TradingView",
        },
        "manual_pattern_annotation": {
            "status": "complete",
            "storage": "data/research/companies/{TICKER}/manual_patterns.json",
            "cli": ["pattern-add", "pattern-list", "pattern-validate"],
            "label": "Manual Annotation — requires review",
        },
        "news_impact_scoring": {
            "status": "complete",
            "module": "src/research/news_impact.py",
            "cli": "python main.py news-impact-report --ticker TICKER",
        },
        "universe_tooling": {
            "status": "complete",
            "features": ["progress reporting", "partial saves", "source health summary", "universe-strategy-scan"],
        },
        "dashboard_link_polish": {
            "status": "complete",
            "route": "/research/ticker/{TICKER}",
            "ticker_search": "hero jump box on /research",
        },
        "commands_added": [
            "ticker-chart",
            "pattern-add",
            "news-impact-report",
            "universe-strategy-scan",
            "demo-screenshot-checklist",
        ],
        "known_limitations": [
            "Nasdaq100/S&P500 use representative samples in safe mode",
            "Chart requires cached or fetchable OHLCV",
            "Manual patterns are not auto-verified",
            "News impact scoring conservative when sources missing",
        ],
        "next_recommended_phase": "TERMINAL-3 — options chain research view (read-only) or deployment hardening",
        "research_only": True,
    }
    paths = _write(payload)
    payload["report_paths"] = paths
    return payload


def _write(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"terminal2_charts_data_depth_report_{ts}.json"
    md_path = REPORTS / f"terminal2_charts_data_depth_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [
        f"# {payload['title']}",
        "",
        f"Generated: {payload['generated_at']}",
        f"PR #6: {payload['pr6_merge_status']}",
        f"Branch: {payload['branch']}",
        "",
        "## Status",
        f"- Chart: {payload['chart_implementation']['status']}",
        f"- Manual patterns: {payload['manual_pattern_annotation']['status']}",
        f"- News impact: {payload['news_impact_scoring']['status']}",
        f"- Universe tooling: {payload['universe_tooling']['status']}",
        f"- Dashboard polish: {payload['dashboard_link_polish']['status']}",
        "",
        "## Commands added",
    ]
    for c in payload.get("commands_added") or []:
        lines.append(f"- `python main.py {c}`")
    lines.extend(["", "## Known limitations"])
    for lim in payload.get("known_limitations") or []:
        lines.append(f"- {lim}")
    lines.extend(["", f"## Next phase", f"- {payload.get('next_recommended_phase')}"])
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
