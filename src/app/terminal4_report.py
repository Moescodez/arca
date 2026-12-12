"""TERMINAL-4 — phase completion report."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def run_terminal4_report(*, pr8_merged: bool = True, branch: str = "cursor/terminal-4-confluence-engine") -> Dict[str, Any]:
    from src.research.confluence_scoring import load_confluence_config

    cfg = load_confluence_config()
    payload: Dict[str, Any] = {
        "title": "TERMINAL-4 — Confluence Engine",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "pr8_merge_status": "merged" if pr8_merged else "pending",
        "branch": branch,
        "modules": [
            "src/research/confluence_engine.py",
            "src/research/confluence_scoring.py",
            "src/research/confluence_report.py",
            "src/research/earnings_options_confluence.py",
            "src/research/setup_quality.py",
        ],
        "scoring_weights": cfg.get("weights"),
        "commands_added": [
            "earnings-options-confluence",
            "setup-quality",
            "confluence-report",
            "confluence-scan",
            "confluence-top",
            "supervisor-confluence-status",
            "supervisor-next-research-action",
            "journal-add --from-confluence",
            "journal-confluence-report",
        ],
        "dashboard_integration": "confluence_panel on /research",
        "ticker_integration": "confluence tab + overview cards",
        "known_limitations": [
            "Confluence quality depends on available data",
            "Live options data may be unavailable or stale",
            "Earnings transcripts limited to accessible sources",
            "Journal outcomes need time to accumulate",
            "Not a trade signal — no execution",
        ],
        "next_recommended_phase": "TERMINAL-5 — deployment hardening or guest research mode",
        "research_only": True,
    }
    paths = _write(payload)
    payload["report_paths"] = paths
    return payload


def _write(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"terminal4_confluence_engine_report_{ts}.json"
    md_path = REPORTS / f"terminal4_confluence_engine_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [f"# {payload['title']}", "", f"PR #8: {payload['pr8_merge_status']}", ""]
    for c in payload.get("commands_added") or []:
        lines.append(f"- `python main.py {c}`")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
