"""FIX-READINESS1 — Build report for readiness phase."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

REPORTS = Path(__file__).resolve().parents[2] / "reports"


def run_fix_readiness_build_report(*, tests_passed: int = 0) -> Dict[str, Any]:
    from src.research.readiness_score import compute_readiness_scores

    readiness = compute_readiness_scores()
    payload = {
        "title": "FIX-READINESS1 Build Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "before_issues": [
            "SPY/QQQ showed unknown without explanation",
            "price_data_status_bad_data undiagnosed",
            "missing_target/missing_invalidation without cause",
            "manual review queue showed Failed without action",
            "Top 5 empty with no watchlist middle tier",
        ],
        "fixes_made": [
            "market_context_panel + refresh_market_context OHLCV fix",
            "diagnose-price-data + intraday close mismatch WARNING",
            "build_risk_plans recompute + risk_plan.json merge",
            "diagnose-backtest-coverage",
            "watchlist candidate tier",
            "actionable blockers + manual review queue",
            "readiness-report scoring",
            "dashboard command center layout",
        ],
        "commands_added": [
            "market-context-report",
            "diagnose-price-data",
            "diagnose-backtest-coverage",
            "readiness-report",
            "fix-readiness-report",
            "build-risk-plan (alias)",
        ],
        "tests_passed": tests_passed,
        "readiness_label": readiness.get("readiness_label"),
        "overall_readiness": readiness.get("overall_readiness"),
        "dashboard_usable": readiness.get("dashboard_usable"),
        "remaining_blockers": readiness.get("remaining_blockers"),
        "next_steps": [
            "python main.py refresh-market-context --safe",
            "python main.py diagnose-price-data --tickers PLTR AMD NVDA META TSLA --latest",
            "python main.py build-risk-plans --latest",
            "python main.py full-cycle-run --tickers PLTR AMD NVDA META TSLA --safe --fast",
            "python main.py readiness-report",
            "python main.py server",
        ],
    }
    paths = write_fix_readiness_report(payload)
    payload["report_paths"] = paths
    return payload


def write_fix_readiness_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"fix_readiness1_build_report_{ts}.json"
    md_path = REPORTS / f"fix_readiness1_build_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [
        f"# {payload.get('title')}",
        "",
        f"**Readiness:** {payload.get('readiness_label')} ({payload.get('overall_readiness')})",
        f"**Dashboard usable:** {payload.get('dashboard_usable')}",
        "",
        "## Fixes",
        "",
    ]
    for f in payload.get("fixes_made") or []:
        lines.append(f"- {f}")
    lines.extend(["", "## Remaining blockers", ""])
    for b in payload.get("remaining_blockers") or []:
        lines.append(f"- {b}")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
