"""
validation-summary — concise latest validation lab status.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from src.backtest.validation_lab.common import REPORTS, find_latest_report, load_latest_backtest


def _load(prefix: str) -> Optional[Dict]:
    p = find_latest_report(prefix)
    if not p:
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def build_validation_summary() -> Dict[str, Any]:
    backtest = load_latest_backtest()
    walk = _load("walk_forward_validation")
    attr = _load("strategy_attribution")
    fail = _load("failure_analysis")
    edges = _load("edge_discovery")
    suggestions = _load("research_rule_improvement_suggestions")
    lab = _load("professional_validation_lab_report")

    warnings = []
    if backtest and backtest.get("sample_count", 0) < 30:
        warnings.append("Insufficient samples (<30) — accumulate more history")
    if walk and walk.get("robustness_label") in ("overfit", "unstable", "insufficient"):
        warnings.append(f"Walk-forward: {walk.get('robustness_label')}")
    for e in (edges or {}).get("edges_discovered") or []:
        if e.get("outlier_flag"):
            warnings.append(f"Outlier-driven: {e.get('combination')}")

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "research_board_backtest": {
            "samples": (backtest or {}).get("sample_count"),
            "missing_tickers": (backtest or {}).get("missing_tickers"),
            "data_stats": (backtest or {}).get("data_stats"),
            "no_lookahead": (backtest or {}).get("no_lookahead"),
        },
        "walk_forward": {
            "robustness_label": (walk or {}).get("robustness_label"),
            "oos_degradation": (walk or {}).get("oos_degradation"),
        },
        "attribution": {
            "most_predictive_desk": (attr or {}).get("most_predictive_desk"),
            "risk_gate_useful": ((attr or {}).get("risk_gate_analysis") or {}).get("risk_gate_useful"),
        },
        "failure_analysis": {
            "failure_rate_pct": (fail or {}).get("failure_rate_pct"),
            "top_causes": (fail or {}).get("top_causes"),
        },
        "edge_discovery": {
            "validated_count": len((edges or {}).get("validated_edges") or []),
            "top_edges": (edges or {}).get("validated_edges"),
        },
        "rule_suggestions_count": len((suggestions or {}).get("suggestions") or []),
        "requires_human_approval": True,
        "overfitting_warnings": warnings,
        "lab_report_ready": lab is not None,
        "disclaimer": "Research validation only — manual review required.",
    }


def format_validation_summary_console(payload: Dict[str, Any]) -> str:
    bt = payload.get("research_board_backtest") or {}
    lines = [
        "",
        "VALIDATION SUMMARY",
        "=" * 50,
        f"Backtest samples: {bt.get('samples')}",
        f"No lookahead: {bt.get('no_lookahead')}",
        f"Walk-forward: {(payload.get('walk_forward') or {}).get('robustness_label')}",
        f"Validated edges: {(payload.get('edge_discovery') or {}).get('validated_count')}",
        f"Rule suggestions: {payload.get('rule_suggestions_count')} (human approval required)",
    ]
    ds = bt.get("data_stats") or {}
    if ds:
        lines.append(
            f"Data: cache_hits={ds.get('cache_hits')} misses={ds.get('cache_misses')} "
            f"missing={ds.get('missing_tickers')}"
        )
    for w in payload.get("overfitting_warnings") or []:
        lines.append(f"  ⚠️  {w}")
    return "\n".join(lines)
