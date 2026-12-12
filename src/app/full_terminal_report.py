"""FULL TERMINAL — build report for master phase."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

REPORTS = Path(__file__).resolve().parents[2] / "reports"


def run_full_terminal_report(*, tests_passed: int = 0) -> Dict[str, Any]:
    from src.app.ticker_terminal import build_ticker_page_payload
    from src.research.ticker_data import list_universes
    from src.supervisor.terminal_roadmap import build_terminal_roadmap

    roadmap = build_terminal_roadmap()
    sample = build_ticker_page_payload("AMD")
    payload = {
        "title": "ThesisIQ Full Research Terminal Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "routes": {
            "command_center": "/research",
            "ticker_page": "/research/ticker/{TICKER}",
            "supervisor": "/research/supervisor",
        },
        "tabs_implemented": sample.get("tabs") or [],
        "sample_ticker": "AMD",
        "sample_status": sample.get("final_research_status"),
        "universes": list_universes(),
        "roadmap_phases": roadmap.get("phases"),
        "tests_passed": tests_passed,
        "limitations": [
            "Interactive chart visualization deferred — manual pattern import available",
            "News/catalyst tab depends on cached catalyst research",
            "Universe scans batch-limited in --safe mode",
            "Nasdaq100/S&P500 universes are representative samples until universe-refresh expands",
        ],
        "research_only": True,
    }
    paths = _write(payload)
    payload["report_paths"] = paths
    return payload


def _write(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"thesisiq_full_terminal_report_{ts}.json"
    md_path = REPORTS / f"thesisiq_full_terminal_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md = [
        f"# {payload.get('title')}",
        "",
        f"Tabs: {', '.join(payload.get('tabs_implemented') or [])}",
        "",
        "## Limitations",
    ]
    for lim in payload.get("limitations") or []:
        md.append(f"- {lim}")
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
