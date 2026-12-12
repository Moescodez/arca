"""
Phase BT8 — Validation dashboard JSON (no UI).
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from src.backtest.validation_lab.common import REPORTS, find_latest_report


def _load_if_exists(prefix: str) -> Optional[Dict]:
    p = find_latest_report(prefix)
    if not p:
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def build_validation_dashboard() -> Dict[str, Any]:
    backtest = _load_if_exists("research_board_backtest")
    walk_forward = _load_if_exists("walk_forward_validation")
    attribution = _load_if_exists("strategy_attribution")
    failure = _load_if_exists("failure_analysis")
    edges = _load_if_exists("edge_discovery")
    suggestions = _load_if_exists("research_rule_improvement_suggestions")

    overfitting_warnings = []
    if walk_forward and walk_forward.get("robustness_label") in ("overfit", "unstable"):
        overfitting_warnings.append(f"Walk-forward: {walk_forward.get('robustness_label')}")
    for e in (edges or {}).get("edges_discovered") or []:
        if e.get("outlier_flag"):
            overfitting_warnings.append(f"Outlier-driven: {e.get('combination')}")

    return {
        "generated_at": datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "schema_version": "1.0",
        "backtest_summary": {
            "samples": (backtest or {}).get("sample_count"),
            "generated_at": (backtest or {}).get("generated_at"),
        },
        "walk_forward_summary": {
            "robustness_label": (walk_forward or {}).get("robustness_label"),
            "oos_degradation": (walk_forward or {}).get("oos_degradation"),
        },
        "attribution_summary": {
            "most_predictive_desk": (attribution or {}).get("most_predictive_desk"),
            "risk_gate_useful": ((attribution or {}).get("risk_gate_analysis") or {}).get("risk_gate_useful"),
        },
        "failure_analysis_summary": {
            "failure_rate_pct": (failure or {}).get("failure_rate_pct"),
            "top_causes": (failure or {}).get("top_causes"),
        },
        "edge_discovery_summary": {
            "validated_count": len((edges or {}).get("validated_edges") or []),
            "top_edges": (edges or {}).get("validated_edges"),
        },
        "rule_suggestions_count": len((suggestions or {}).get("suggestions") or []),
        "overfitting_warnings": overfitting_warnings,
        "robustness_labels": {
            "walk_forward": (walk_forward or {}).get("robustness_label"),
        },
    }


def write_validation_dashboard() -> str:
    payload = build_validation_dashboard()
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / "validation_dashboard_latest.json"
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return str(path)
