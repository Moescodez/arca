"""
Professional Validation Lab — consolidated report.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict

from src.backtest.validation_lab.common import REPORTS, find_latest_report, load_latest_backtest, timestamp_slug
from src.backtest.validation_lab.edge_discovery import run_edge_discovery
from src.backtest.validation_lab.failure_analysis import run_failure_analysis
from src.backtest.validation_lab.rule_improvements import run_rule_improvement_suggestions
from src.backtest.validation_lab.strategy_attribution import run_strategy_attribution
from src.backtest.validation_lab.validation_dashboard import build_validation_dashboard


LAB_REPORT_SCHEMA_VERSION = "professional_validation_lab_report_v2"


def build_validation_lab_report() -> Dict[str, Any]:
    backtest = load_latest_backtest()
    wf_path = find_latest_report("walk_forward_validation")
    walk_forward = None
    walk_forward_load_error = None
    if wf_path:
        try:
            loaded = json.loads(wf_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                walk_forward = loaded
            else:
                walk_forward_load_error = "walk_forward_report_not_an_object"
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            walk_forward_load_error = "walk_forward_report_unreadable"

    attr = run_strategy_attribution(backtest)
    fail = run_failure_analysis(backtest)
    edges = run_edge_discovery(backtest, walk_forward=walk_forward)
    suggestions = run_rule_improvement_suggestions()
    dashboard = build_validation_dashboard()

    edge_gate = edges.get("edge_validation_gate") or {}
    receipt = edges.get("walk_forward_receipt") or {}
    edge_gate_passed = edge_gate.get("passed") is True
    validated = (edges.get("validated_edges") or []) if edge_gate_passed else []
    weak = edges.get("weakest_combinations") or []
    backtest_sample_count = int((backtest or {}).get("sample_count") or 0)
    readiness_failures = list(edge_gate.get("failure_reasons") or [])
    if walk_forward_load_error:
        readiness_failures.append(walk_forward_load_error)
    if backtest_sample_count < 30:
        readiness_failures.append(f"backtest_sample_floor:{backtest_sample_count}<30")
    if not validated:
        readiness_failures.append("no_verified_costed_edge")
    readiness_failures = list(dict.fromkeys(readiness_failures))
    ready_for_serious_use = bool(
        edge_gate_passed
        and receipt.get("valid") is True
        and backtest_sample_count >= 30
        and validated
        and not readiness_failures
    )

    return {
        "schema_version": LAB_REPORT_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "backtest_status": "available" if backtest else "missing — run backtest-research-board",
        "walk_forward_status": (
            walk_forward.get("robustness_label")
            if walk_forward and receipt.get("valid") is True
            else "insufficient_evidence"
        ),
        "walk_forward_receipt": receipt,
        "readiness_gate": {
            "passed": ready_for_serious_use,
            "failure_reasons": readiness_failures,
            "edge_validation_gate": edge_gate,
        },
        "strategy_attribution": attr,
        "failure_analysis": fail,
        "edge_discovery": {
            "status": edges.get("edge_discovery_status", "insufficient_evidence"),
            "validated": validated[:5],
            "weakest": weak[:5],
            "validation_gate": edge_gate,
        },
        "rule_suggestions": suggestions,
        "dashboard": dashboard,
        "what_worked_historically": validated[:5],
        "what_failed_historically": fail.get("top_causes"),
        "overfitting_risks": dashboard.get("overfitting_warnings"),
        "requires_human_approval": True,
        "ready_for_serious_use": ready_for_serious_use,
        "next_recommended_action": (
            "Review verified costed edges and rule suggestions manually"
            if ready_for_serious_use
            else "Repair the bound walk-forward, cost, confidence, or sample evidence before review"
        ),
        "disclaimer": "Research validation only — not profitability claims.",
    }


def write_validation_lab_report() -> Dict[str, str]:
    payload = build_validation_lab_report()
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = timestamp_slug()
    json_path = REPORTS / f"professional_validation_lab_report_{ts}.json"
    md_path = REPORTS / f"professional_validation_lab_report_{ts}.md"

    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        "# Professional Validation Lab Report",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**Backtest status:** {payload.get('backtest_status')}",
        f"**Walk-forward:** {payload.get('walk_forward_status')}",
        f"**Ready for serious use:** {payload.get('ready_for_serious_use')}",
        "",
        f"*{payload.get('disclaimer')}*",
        "",
        "## What Worked (candidate edges)",
        "",
    ]
    for e in payload.get("what_worked_historically") or []:
        lines.append(f"- {e.get('combination')}: avg {e.get('avg_return')}% [{e.get('edge_label')}]")
    lines.extend(["", "## What Failed", ""])
    for cause, count in payload.get("what_failed_historically") or []:
        lines.append(f"- {cause}: {count}")
    lines.extend(["", "## Overfitting Warnings", ""])
    for w in payload.get("overfitting_risks") or ["none"]:
        lines.append(f"- {w}")
    lines.append(f"\n**Next:** {payload.get('next_recommended_action')}")
    md_path.write_text("\n".join(lines), encoding="utf-8")

    return {"json": str(json_path), "markdown": str(md_path)}


def format_lab_report_console(payload: Dict[str, Any]) -> str:
    lines = [
        "\nVALIDATION LAB REPORT",
        f"Backtest: {payload.get('backtest_status')}",
        f"Walk-forward: {payload.get('walk_forward_status')}",
        f"Ready: {payload.get('ready_for_serious_use')}",
    ]
    for e in (payload.get("what_worked_historically") or [])[:3]:
        lines.append(f"  · Edge: {e.get('combination')} avg={e.get('avg_return')}%")
    return "\n".join(lines)
