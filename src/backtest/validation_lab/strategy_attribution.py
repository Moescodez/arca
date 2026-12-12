"""
Phase BT3 — Strategy component attribution from backtest samples.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from src.backtest.validation_lab.common import load_latest_backtest, timestamp_slug


def _desk_contribution(
    samples: List[Dict],
    field: str,
    positive_values: Optional[List[str]] = None,
    horizon_key: str = "return_5d",
) -> Dict[str, Any]:
    pos, neg = [], []
    for s in samples:
        ret = s.get(horizon_key)
        if ret is None:
            continue
        val = str(s.get(field) or "")
        is_pos = val in (positive_values or ["A", "B", "OK", "DEPENDABLE", "DEVELOPING"])
        if is_pos:
            pos.append(float(ret))
        else:
            neg.append(float(ret))
    if not pos and not neg:
        return {"field": field, "predictive": "insufficient data"}
    avg_pos = sum(pos) / len(pos) if pos else 0
    avg_neg = sum(neg) / len(neg) if neg else 0
    lift = round(avg_pos - avg_neg, 3)
    return {
        "field": field,
        "positive_count": len(pos),
        "negative_count": len(neg),
        "avg_return_positive": round(avg_pos, 3),
        "avg_return_negative": round(avg_neg, 3),
        "lift": lift,
        "predictive": "helpful" if lift > 0.5 else "weak" if lift > 0 else "harmful",
    }


def run_strategy_attribution(backtest: Optional[Dict] = None) -> Dict[str, Any]:
    data = backtest or load_latest_backtest()
    if not data:
        return {"error": "No research_board_backtest report — run backtest-research-board first."}
    samples = data.get("samples") or []
    h = f"return_{data.get('primary_horizon', 5)}d"

    desks = [
        _desk_contribution(samples, "setup_label", ["A", "B"], h),
        _desk_contribution(samples, "risk_status", ["OK", "WARNING"], h),
        _desk_contribution(samples, "backtest_edge_label", ["DEPENDABLE", "DEVELOPING", "PROMISING"], h),
        _desk_contribution(samples, "research_classification", None, h),
    ]

    risk_ok = [s for s in samples if s.get("risk_status") == "OK" and s.get(h) is not None]
    risk_bad = [s for s in samples if s.get("risk_status") == "BAD_RISK" and s.get(h) is not None]
    risk_gate = {
        "ok_avg_return": round(sum(float(s[h]) for s in risk_ok) / len(risk_ok), 3) if risk_ok else None,
        "bad_risk_avg_return": round(sum(float(s[h]) for s in risk_bad) / len(risk_bad), 3) if risk_bad else None,
        "risk_gate_useful": bool(risk_ok and risk_bad and sum(float(s[h]) for s in risk_ok) / len(risk_ok) > sum(float(s[h]) for s in risk_bad) / len(risk_bad)),
    }

    best = max(desks, key=lambda d: d.get("lift") or -999) if desks else {}

    return {
        "generated_at": datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "source_backtest": data.get("generated_at"),
        "sample_count": len(samples),
        "desk_contributions": desks,
        "risk_gate_analysis": risk_gate,
        "most_predictive_desk": best.get("field"),
        "questions_answered": {
            "fundamentals_improved_outcomes": "partial — use fundamentals_label when available in full scan",
            "technical_grade_mattered": desks[0].get("predictive") if desks else "unknown",
            "risk_gate_protected": risk_gate.get("risk_gate_useful"),
            "backtest_avoid_useful": desks[2].get("predictive") if len(desks) > 2 else "unknown",
        },
    }


def write_strategy_attribution_reports(payload: Dict[str, Any]) -> Dict[str, str]:
    from src.backtest.validation_lab.common import REPORTS

    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = timestamp_slug()
    json_path = REPORTS / f"strategy_attribution_{ts}.json"
    md_path = REPORTS / f"strategy_attribution_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = ["# Strategy Attribution", "", f"Samples: {payload.get('sample_count')}", ""]
    for d in payload.get("desk_contributions") or []:
        lines.append(f"- **{d.get('field')}**: lift {d.get('lift')} ({d.get('predictive')})")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def format_attribution_console(payload: Dict[str, Any]) -> str:
    if payload.get("error"):
        return f"❌ {payload['error']}"
    lines = ["\nSTRATEGY ATTRIBUTION (research only)"]
    for d in payload.get("desk_contributions") or []:
        lines.append(f"  · {d.get('field')}: lift {d.get('lift')} — {d.get('predictive')}")
    rg = payload.get("risk_gate_analysis") or {}
    lines.append(f"  · Risk gate useful: {rg.get('risk_gate_useful')}")
    return "\n".join(lines)
