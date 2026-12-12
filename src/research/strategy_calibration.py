"""Phase 12B — compare strictness profiles and identify bottlenecks."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from src.research.gate_explain import _resolve_tickers, explain_gate
from src.research.strategy_gate_profiles import VALID_PROFILES

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

STATUS_BUCKETS = {
    "Research Candidate": "research_candidates",
    "Watchlist Candidate": "watchlist_candidates",
    "Study Candidate": "study_candidates",
    "Blocked Candidate": "blocked",
    "Data Missing / Not Evaluated": "data_missing",
    "Manual Review Required": "manual_review",
}


def _count_by_status(results: List[Dict[str, Any]]) -> Dict[str, int]:
    counts = {v: 0 for v in STATUS_BUCKETS.values()}
    for r in results:
        key = STATUS_BUCKETS.get(str(r.get("final_status") or ""), "manual_review")
        counts[key] = counts.get(key, 0) + 1
    return counts


def _top_blockers(results: List[Dict[str, Any]], limit: int = 5) -> List[Dict[str, Any]]:
    c: Counter[str] = Counter()
    for r in results:
        tb = r.get("top_blocker")
        if tb:
            c[str(tb)] += 1
        for g in r.get("missing_data_gates") or []:
            c[f"missing:{g}"] += 1
        for g in r.get("failed_gates") or []:
            c[f"failed:{g}"] += 1
    return [{"blocker": k, "count": v} for k, v in c.most_common(limit)]


def _bottleneck_verdict(profile_results: Dict[str, List[Dict[str, Any]]]) -> str:
    """Determine whether data or strategy strictness is the primary bottleneck."""
    strict_results = profile_results.get("strict") or []
    data_missing = sum(1 for r in strict_results if r.get("final_status") == "Data Missing / Not Evaluated")
    blocked = sum(1 for r in strict_results if r.get("final_status") == "Blocked Candidate")
    data_gates = sum(len(r.get("missing_data_gates") or []) for r in strict_results)
    strategy_gates = sum(len(r.get("failed_gates") or []) for r in strict_results)

    if data_missing >= blocked and data_gates >= strategy_gates:
        return "Data population is the bottleneck, not strategy strictness."
    if blocked > data_missing or strategy_gates > data_gates:
        return "Strategy strictness is the bottleneck."
    return "Mixed bottleneck — review both data population and strategy gates."


def run_strategy_calibration(
    *,
    ticker: Optional[str] = None,
    tickers: Optional[Sequence[str]] = None,
    watchlist: Optional[str] = None,
    profile: Optional[str] = None,
    save_report: bool = False,
) -> Dict[str, Any]:
    syms = _resolve_tickers(ticker=ticker, tickers=tickers, watchlist=watchlist)
    if not syms:
        syms = ["AMD", "PLTR", "NVDA", "META", "TSLA", "COIN", "UNH"]

    profiles_to_run = [profile] if profile and profile in VALID_PROFILES else list(VALID_PROFILES)

    profile_results: Dict[str, List[Dict[str, Any]]] = {}
    profile_summaries: Dict[str, Any] = {}

    for prof_name in profiles_to_run:
        results = [explain_gate(sym, profile=prof_name) for sym in syms]
        profile_results[prof_name] = results
        profile_summaries[prof_name] = {
            "counts": _count_by_status(results),
            "top_blockers": _top_blockers(results),
            "tickers": syms,
        }

    verdict = _bottleneck_verdict(profile_results) if "strict" in profile_results else ""

    payload = {
        "title": "Strategy Strictness Calibration",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": syms,
        "profiles_compared": profiles_to_run,
        "profile_summaries": profile_summaries,
        "profile_results": profile_results if len(profiles_to_run) == 1 else {k: profile_results[k] for k in profiles_to_run},
        "bottleneck_verdict": verdict,
        "research_only": True,
    }

    if save_report:
        paths = write_calibration_report(payload)
        payload["report_paths"] = paths
        final = write_phase12b_final_report(payload)
        payload["phase12b_report_paths"] = final

    return payload


def write_calibration_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"strategy_calibration_{ts}.json"
    md_path = REPORTS / f"strategy_calibration_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        f"# {payload.get('title')}",
        "",
        f"Tickers: {', '.join(payload.get('tickers') or [])}",
        "",
        f"**{payload.get('bottleneck_verdict')}**",
        "",
    ]
    for prof, summary in (payload.get("profile_summaries") or {}).items():
        counts = summary.get("counts") or {}
        lines.append(f"## Profile: {prof}")
        lines.append("")
        lines.append(
            f"- Research Candidates: {counts.get('research_candidates', 0)}"
        )
        lines.append(f"- Watchlist Candidates: {counts.get('watchlist_candidates', 0)}")
        lines.append(f"- Study Candidates: {counts.get('study_candidates', 0)}")
        lines.append(f"- Blocked: {counts.get('blocked', 0)}")
        lines.append(f"- Data Missing: {counts.get('data_missing', 0)}")
        lines.append("")
        lines.append("Top blockers:")
        for b in summary.get("top_blockers") or []:
            lines.append(f"- {b.get('blocker')} ({b.get('count')})")
        lines.append("")

    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def write_phase12b_final_report(calibration_payload: Dict[str, Any]) -> Dict[str, str]:
    from src.research.strategy_gate_audit import run_strategy_gate_audit

    audit = run_strategy_gate_audit(save_report=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    final = {
        "title": "Phase 12B Strategy Gate Transparency Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "rules_audited": audit.get("rule_count"),
        "audit_report": audit.get("report_paths"),
        "calibration": {
            "bottleneck_verdict": calibration_payload.get("bottleneck_verdict"),
            "profile_summaries": calibration_payload.get("profile_summaries"),
        },
        "commands_added": [
            "python main.py gate-explain --ticker SYM",
            "python main.py gate-explain --watchlist core --save-report",
            "python main.py strategy-calibration --tickers AMD PLTR --save-report",
            "python main.py strategy-gate-audit",
        ],
        "known_limitations": [
            "Calibration depends on populated local artifacts.",
            "Discovery mode is for research visibility, not entries.",
            "Missing data is not promoted.",
            "No broker execution.",
            "No financial advice.",
        ],
        "research_only": True,
    }

    json_path = REPORTS / f"phase12b_strategy_gate_transparency_report_{ts}.json"
    md_path = REPORTS / f"phase12b_strategy_gate_transparency_report_{ts}.md"
    json_path.write_text(json.dumps(final, indent=2, default=str), encoding="utf-8")

    md_lines = [
        f"# {final['title']}",
        "",
        f"Rules audited: {final.get('rules_audited')}",
        "",
        f"**{calibration_payload.get('bottleneck_verdict')}**",
        "",
        "## Commands added",
        "",
    ]
    for cmd in final["commands_added"]:
        md_lines.append(f"- `{cmd}`")
    md_lines.extend(["", "## Known limitations", ""])
    for lim in final["known_limitations"]:
        md_lines.append(f"- {lim}")

    md_path.write_text("\n".join(md_lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
