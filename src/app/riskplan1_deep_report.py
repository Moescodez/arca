"""RISKPLAN1-DEEP build report."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

REPORTS = Path(__file__).resolve().parents[2] / "reports"


def run_riskplan1_deep_build_report(*, tests_passed: int = 0) -> Dict[str, Any]:
    from src.research.diagnose_risk_plan import run_diagnose_risk_plan

    diag = run_diagnose_risk_plan(["PLTR", "AMD", "NVDA", "META", "TSLA"], latest=False)
    with_plan = diag.get("with_valid_plan", 0)
    payload = {
        "title": "RISKPLAN1-DEEP Build Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "before": "Risk plan only worked for long/short bias; watch bias got no levels",
        "target_methods": ["resistance", "swing_high", "pattern_measured_move", "atr_1x", "atr_2x"],
        "invalidation_methods": ["support", "swing_low", "ema_20/50/200", "atr_1x/1.5x"],
        "bias_handling": "watch+structure → watchlist_only provisional plan; avoid → diagnostic_only",
        "sample_results": diag.get("results"),
        "tickers_with_valid_plan": with_plan,
        "top5_still_strict": True,
        "tests_passed": tests_passed,
        "remaining_blockers": [
            "Top 5 still requires promotable plan + full evidence gates",
            "backtest INSUFFICIENT still blocks promotion",
        ],
    }
    paths = _write(payload)
    payload["report_paths"] = paths
    return payload


def _write(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"riskplan1_deep_report_{ts}.json"
    md_path = REPORTS / f"riskplan1_deep_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md = [
        f"# {payload.get('title')}",
        "",
        f"Valid plans: {payload.get('tickers_with_valid_plan')}/5 sample tickers",
        "",
        "## Methods",
        f"- Targets: {', '.join(payload.get('target_methods') or [])}",
        f"- Invalidation: {', '.join(payload.get('invalidation_methods') or [])}",
    ]
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
