"""
JOURNAL1 — System accuracy report from research journal outcomes.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from typing import Any, Dict, List, Optional

from src.research.outcome_journal import _latest_by_id, list_entries

REPORTS = Path(__file__).resolve().parents[2] / "reports"


def _avg(values: List[float]) -> Optional[float]:
    return round(mean(values), 2) if values else None


def run_system_accuracy_report() -> Dict[str, Any]:
    entries = list(_latest_by_id().values())
    if not entries:
        entries = list_entries()

    target_hits = 0
    inv_hits = 0
    returns: List[float] = []
    rel_spy: List[float] = []
    fav: List[float] = []
    adv: List[float] = []

    by_type: Dict[str, List[Dict]] = defaultdict(list)
    by_ai: Dict[str, List[Dict]] = defaultdict(list)
    by_blocked: Dict[str, int] = Counter()

    for e in entries:
        out = e.get("outcome") or {}
        if out.get("target_hit"):
            target_hits += 1
        if out.get("invalidation_hit"):
            inv_hits += 1
        if out.get("current_return_pct") is not None:
            returns.append(float(out["current_return_pct"]))
        if out.get("relative_return_vs_spy") is not None:
            rel_spy.append(float(out["relative_return_vs_spy"]))
        if out.get("max_favorable_move_pct") is not None:
            fav.append(float(out["max_favorable_move_pct"]))
        if out.get("max_adverse_move_pct") is not None:
            adv.append(float(out["max_adverse_move_pct"]))
        rtype = str(e.get("research_type") or "unknown")
        by_type[rtype].append(e)
        ai = str(e.get("ai_label") or e.get("final_research_label") or "none")
        by_ai[ai].append(e)
        for b in e.get("blocked_reasons") or []:
            by_blocked[str(b)] += 1

    def _type_stats(rows: List[Dict]) -> Dict[str, Any]:
        outs = [r.get("outcome") or {} for r in rows]
        th = sum(1 for o in outs if o.get("target_hit"))
        ih = sum(1 for o in outs if o.get("invalidation_hit"))
        rets = [o["current_return_pct"] for o in outs if o.get("current_return_pct") is not None]
        return {"count": len(rows), "target_hits": th, "invalidation_hits": ih, "avg_return": _avg(rets)}

    outcome_labels = Counter(str((e.get("outcome") or {}).get("outcome_label") or "Data Missing") for e in entries)

    payload = {
        "title": "System Accuracy Report (JOURNAL1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "journaled_records": len(entries),
        "target_hit_rate": round(target_hits / len(entries), 3) if entries else 0,
        "invalidation_hit_rate": round(inv_hits / len(entries), 3) if entries else 0,
        "average_theoretical_return_pct": _avg(returns),
        "average_benchmark_relative_return_pct": _avg(rel_spy),
        "average_max_favorable_move_pct": _avg(fav),
        "average_max_adverse_move_pct": _avg(adv),
        "top5_candidate_stats": _type_stats(by_type.get("Top 5 Candidate", [])),
        "blocked_candidate_stats": _type_stats(by_type.get("Blocked Candidate", [])),
        "ai_label_stats": {k: _type_stats(v) for k, v in sorted(by_ai.items())},
        "research_type_stats": {k: _type_stats(v) for k, v in sorted(by_type.items())},
        "outcome_label_counts": dict(outcome_labels),
        "blocker_frequency_in_journal": dict(by_blocked.most_common(15)),
        "most_useful_evidence_note": "Review blockers with high journal count + favorable outcomes manually.",
        "false_positive_note": "Promoted labels with Invalidation Hit — manual strategy review.",
        "false_negative_note": "Blocked labels with Target Hit / Outperformed Benchmark — manual gate review.",
        "does_not_auto_optimize": True,
        "research_only": True,
    }
    paths = _write_report(payload)
    payload["report_paths"] = paths
    return payload


def _write_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"system_accuracy_{ts}.json"
    md_path = REPORTS / f"system_accuracy_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [
        f"# System Accuracy Report — {payload.get('generated_at')}",
        "",
        f"**Journaled records:** {payload.get('journaled_records')}",
        f"**Target hit rate:** {payload.get('target_hit_rate')}",
        f"**Invalidation hit rate:** {payload.get('invalidation_hit_rate')}",
        f"**Avg theoretical return:** {payload.get('average_theoretical_return_pct')}%",
        f"**Avg vs SPY:** {payload.get('average_benchmark_relative_return_pct')}%",
        "",
        "*Evidence for manual strategy review — does not auto-change rules.*",
    ]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def format_accuracy_console(payload: Dict[str, Any]) -> str:
    return (
        f"\nSYSTEM ACCURACY — records={payload.get('journaled_records')} "
        f"target_hit_rate={payload.get('target_hit_rate')} "
        f"invalidation_hit_rate={payload.get('invalidation_hit_rate')}\n"
        f"Report: {(payload.get('report_paths') or {}).get('markdown')}\n"
    )
