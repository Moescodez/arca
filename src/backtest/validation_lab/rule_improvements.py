"""
Phase BT6 — Rule improvement suggestions (recommendations only, human approval required).
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List

from src.backtest.validation_lab.edge_discovery import run_edge_discovery
from src.backtest.validation_lab.failure_analysis import run_failure_analysis
from src.backtest.validation_lab.strategy_attribution import run_strategy_attribution


def run_rule_improvement_suggestions() -> Dict[str, Any]:
    from src.backtest.validation_lab.common import find_latest_report, load_latest_backtest

    backtest = load_latest_backtest() or {}
    data_conf = backtest.get("source_confidence_score") or 0
    if backtest.get("sample_count", 0) < 30 or data_conf < 40:
        return {
            "generated_at": datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
            "suggestions": [
                {
                    "recommendation": "Do not change rules until data confidence and sample size are sufficient",
                    "evidence": f"sample_count={backtest.get('sample_count')} source_confidence={data_conf}",
                    "sample_size": backtest.get("sample_count"),
                    "affected_rule_desk": "all",
                    "expected_benefit": "Avoid overfitting on weak or single-source data",
                    "overfitting_risk": "high",
                    "confidence": "high",
                    "requires_human_approval": True,
                }
            ],
            "no_auto_apply": True,
            "requires_human_approval": True,
            "data_confidence_gate": True,
        }

    attr = run_strategy_attribution()
    fail = run_failure_analysis()
    walk_forward = None
    walk_forward_path = find_latest_report("walk_forward_validation")
    if walk_forward_path:
        try:
            loaded = json.loads(walk_forward_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                walk_forward = loaded
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            walk_forward = None
    edge = run_edge_discovery(backtest, walk_forward=walk_forward)
    suggestions: List[Dict[str, Any]] = []

    if fail.get("top_causes"):
        for cause, count in fail["top_causes"][:5]:
            suggestions.append(
                {
                    "recommendation": f"Add manual confirmation when failure cause is: {cause}",
                    "evidence": f"Observed in {count} weak outcomes",
                    "sample_size": fail.get("failure_count"),
                    "affected_rule_desk": "risk" if "risk" in cause else "technical",
                    "expected_benefit": "Reduce false positives in weak regimes",
                    "overfitting_risk": "medium" if count < 15 else "low",
                    "confidence": "medium",
                    "requires_human_approval": True,
                }
            )

    rg = (attr.get("risk_gate_analysis") or {})
    sample_n = attr.get("sample_count") or 0
    if sample_n >= 15 and rg.get("risk_gate_useful") is False:
        suggestions.append(
            {
                "recommendation": "Review whether risk gate is too strict — BAD_RISK names did not underperform",
                "evidence": f"OK avg {rg.get('ok_avg_return')} vs BAD_RISK {rg.get('bad_risk_avg_return')}",
                "sample_size": attr.get("sample_count"),
                "affected_rule_desk": "risk",
                "expected_benefit": "Reduce false negatives on watchlist",
                "overfitting_risk": "high",
                "confidence": "low",
                "requires_human_approval": True,
            }
        )
    elif sample_n >= 15 and rg.get("risk_gate_useful"):
        suggestions.append(
            {
                "recommendation": "Keep risk gate — OK setups outperformed BAD_RISK historically",
                "evidence": str(rg),
                "sample_size": attr.get("sample_count"),
                "affected_rule_desk": "risk",
                "expected_benefit": "Maintain protection from weak outcomes",
                "overfitting_risk": "low",
                "confidence": "medium",
                "requires_human_approval": True,
            }
        )

    for e in (edge.get("weakest_combinations") or [])[:3]:
        suggestions.append(
            {
                "recommendation": f"Require extra confirmation for combination: {e.get('combination')}",
                "evidence": f"Avg return {e.get('avg_return')}% over {e.get('sample_size')} samples",
                "sample_size": e.get("sample_size"),
                "affected_rule_desk": "research_board",
                "expected_benefit": "Downgrade weak historical combinations",
                "overfitting_risk": "high" if e.get("sample_size", 0) < 30 else "medium",
                "confidence": "medium" if e.get("sample_size", 0) >= 15 else "low",
                "requires_human_approval": True,
            }
        )

    for e in (edge.get("validated_edges") or [])[:2]:
        suggestions.append(
            {
                "recommendation": f"Monitor combination for research focus: {e.get('combination')}",
                "evidence": f"Validated edge avg {e.get('avg_return')}% n={e.get('sample_size')}",
                "sample_size": e.get("sample_size"),
                "affected_rule_desk": "research_board",
                "expected_benefit": "Prioritize manual review on historically stronger setups",
                "overfitting_risk": "low" if e.get("sample_size", 0) >= 30 else "medium",
                "confidence": "medium",
                "requires_human_approval": True,
            }
        )

    if not suggestions:
        suggestions.append(
            {
                "recommendation": "Run longer backtest with more tickers before rule changes",
                "evidence": "Insufficient validation data",
                "sample_size": 0,
                "affected_rule_desk": "all",
                "expected_benefit": "Better evidence base",
                "overfitting_risk": "low",
                "confidence": "high",
                "requires_human_approval": True,
            }
        )

    return {
        "generated_at": datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "suggestions": suggestions,
        "no_auto_apply": True,
        "requires_human_approval": True,
    }


def write_rule_improvement_reports(payload: Dict[str, Any]) -> Dict[str, str]:
    from src.backtest.validation_lab.common import REPORTS, timestamp_slug

    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = timestamp_slug()
    json_path = REPORTS / f"research_rule_improvement_suggestions_{ts}.json"
    md_path = REPORTS / f"research_rule_improvement_suggestions_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = ["# Rule Improvement Suggestions", "", "**All suggestions require human approval.**", ""]
    for s in payload.get("suggestions") or []:
        lines.append(f"- [{s.get('affected_rule_desk')}] {s.get('recommendation')}")
        lines.append(f"  - Evidence: {s.get('evidence')} (n={s.get('sample_size')})")
        lines.append(f"  - Overfitting risk: {s.get('overfitting_risk')}")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def format_suggestions_console(payload: Dict[str, Any]) -> str:
    lines = ["\nRULE IMPROVEMENT SUGGESTIONS (human approval required)"]
    for s in payload.get("suggestions") or []:
        lines.append(f"  · {s.get('recommendation')[:100]}")
    return "\n".join(lines)
