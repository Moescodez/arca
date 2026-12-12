"""
Phase V4E — Final 100/10 roadmap report.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]

V2_PHASES = ["V2A", "V2B", "V2C", "V2D", "V2E", "V2F", "V2G", "V2H", "V2I", "V2J"]
V3_PHASES = ["V3A", "V3B", "V3C", "V3D", "V3E", "V3F", "V3G"]
V4_PHASES = ["V4A", "V4B", "V4C", "V4D", "V4E"]

NOT_BUILT = [
    "Broker automation / Robinhood",
    "Live order execution",
    "TradingView integration",
    "Quartr API / scraping",
    "ML training pipeline",
    "Full dashboard UI",
    "Notion auto-sync after every scan",
    "Mobile app",
]

FUTURE_ROADMAP = [
    "Options chain data (manual checklist exists; no live chain fetch)",
    "Proper dashboard UI consuming dashboard_latest.json",
    "Notion API full bidirectional sync",
    "TradingView only if explicitly requested later",
    "Quartr API/MCP only if access exists",
    "ML only after 50+ logged outcomes",
]


def build_final_roadmap_payload() -> Dict[str, Any]:
    from src.app.v1_readiness import assess_v1_readiness

    readiness = assess_v1_readiness(run_tests=False)
    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "v1_ready": readiness.get("v1_ready"),
        "v2_complete": V2_PHASES,
        "v3_complete": V3_PHASES,
        "v4_complete": V4_PHASES,
        "intentionally_not_built": NOT_BUILT,
        "future_roadmap": FUTURE_ROADMAP,
        "safe_daily_workflow": [
            "python3 main.py doctor",
            "python3 main.py system-check --quick",
            "python3 main.py scan-universe custom --tickers ... --fast",
            "python3 main.py export-research-board --latest",
            "python3 main.py research-session --latest",
            "python3 main.py log-outcome TICKER \"what happened\"",
        ],
        "next_human_review": "Run pltr-context after PLTR + pltr_drivers scans; log outcomes weekly.",
    }


def format_final_roadmap_markdown(payload: Dict[str, Any]) -> str:
    lines = [
        "# Final 100/10 Research Roadmap Report",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**V1 ready:** {payload.get('v1_ready')}",
        "",
        "## Complete",
        "",
        f"- V2: {', '.join(payload.get('v2_complete') or [])}",
        f"- V3: {', '.join(payload.get('v3_complete') or [])}",
        f"- V4: {', '.join(payload.get('v4_complete') or [])}",
        "",
        "## Intentionally Not Built",
        "",
    ]
    for item in payload.get("intentionally_not_built") or []:
        lines.append(f"- {item}")
    lines.extend(["", "## Future Roadmap", ""])
    for item in payload.get("future_roadmap") or []:
        lines.append(f"- {item}")
    lines.extend(["", "## Safe Daily Workflow", ""])
    for cmd in payload.get("safe_daily_workflow") or []:
        lines.append(f"- `{cmd}`")
    lines.extend(["", f"**Next human review:** {payload.get('next_human_review')}"])
    return "\n".join(lines)


def write_final_roadmap_report() -> Dict[str, str]:
    payload = build_final_roadmap_payload()
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    reports = ROOT / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    md = reports / f"final_100_10_roadmap_{ts}.md"
    js = reports / f"final_100_10_roadmap_{ts}.json"
    md.write_text(format_final_roadmap_markdown(payload), encoding="utf-8")
    js.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return {"markdown_path": str(md), "json_path": str(js)}


def write_master_v2_v3_v4_report(
    *,
    tests_result: str,
    system_check_result: str,
    files_changed: List[str],
) -> Dict[str, str]:
    payload = {
        **build_final_roadmap_payload(),
        "tests_result": tests_result,
        "system_check_result": system_check_result,
        "files_changed": files_changed,
        "commands_added": [
            "doctor", "research-session", "v2-report", "compare-universes",
            "deep-dive", "pltr-context", "what-changed", "notion-status",
            "dashboard-data", "v3-report", "calibration-report",
            "rule-suggestions", "ml-readiness", "learning-review", "final-roadmap",
        ],
        "performance_notes": [
            "--fast and --no-news skip slow sentiment fetches",
            "system-check --quick for ~3s validation",
        ],
    }
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    reports = ROOT / "reports"
    md = reports / f"master_v2_v3_v4_build_report_{ts}.md"
    js = reports / f"master_v2_v3_v4_build_report_{ts}.json"
    lines = [
        "# Master V2/V3/V4 Build Report",
        "",
        f"**Tests:** {tests_result}",
        f"**System check:** {system_check_result}",
        "",
        "## Phases Completed",
        "",
        f"V2: {', '.join(V2_PHASES)}",
        f"V3: {', '.join(V3_PHASES)}",
        f"V4: {', '.join(V4_PHASES)}",
        "",
        "## Commands Added",
        "",
    ]
    for c in payload["commands_added"]:
        lines.append(f"- `{c}`")
    md.write_text("\n".join(lines), encoding="utf-8")
    js.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return {"markdown_path": str(md), "json_path": str(js)}
