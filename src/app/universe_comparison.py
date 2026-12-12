"""
Phase V3A — Universe comparison engine (research-only, no scoring changes).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.app.watchlist_loader import load_universe_records


def _avg_score(records: List[Dict], field: str) -> Optional[float]:
    vals = []
    for r in records:
        v = r.get(field)
        if v is not None:
            try:
                vals.append(float(v))
            except (TypeError, ValueError):
                pass
    return round(sum(vals) / len(vals), 1) if vals else None


def _best_ticker(records: List[Dict], field: str) -> Optional[str]:
    best = None
    best_v = -1.0
    for r in records:
        v = r.get(field)
        if v is None:
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if fv > best_v:
            best_v = fv
            best = r.get("ticker")
    return best


def compare_universes(universe_keys: List[str]) -> Dict[str, Any]:
    if len(universe_keys) < 2:
        return {"error": "Provide at least two universe keys to compare."}

    universes: Dict[str, Dict[str, Any]] = {}
    for key in universe_keys:
        records, source = load_universe_records(key)
        if not records:
            universes[key] = {
                "source": source,
                "record_count": 0,
                "error": f"No records for universe '{key}' — run scan-universe {key} first.",
            }
            continue
        universes[key] = {
            "source": source,
            "record_count": len(records),
            "avg_fundamentals_confidence": _avg_score(records, "fundamentals_confidence_score"),
            "avg_technical_confidence": _avg_score(records, "technical_confidence_score"),
            "avg_catalyst_confidence": _avg_score(records, "catalyst_confidence_score"),
            "avg_research_board_confidence": _avg_score(records, "research_board_confidence_score"),
            "risk_problem_count": sum(1 for r in records if r.get("risk_status") == "BAD_RISK"),
            "best_fundamentals": _best_ticker(records, "fundamentals_confidence_score"),
            "best_technical": _best_ticker(records, "technical_confidence_score"),
            "best_catalyst": _best_ticker(records, "catalyst_confidence_score"),
            "manual_review": [
                r.get("ticker") for r in records if r.get("manual_review_priority") in ("high", "medium-high")
            ][:8],
        }

    valid = {k: v for k, v in universes.items() if v.get("record_count", 0) > 0}
    strongest = weakest = None
    if valid:
        ranked = sorted(
            valid.items(),
            key=lambda kv: kv[1].get("avg_research_board_confidence") or 0,
            reverse=True,
        )
        strongest = ranked[0][0]
        weakest = ranked[-1][0]

    return {
        "universe_keys": universe_keys,
        "universes": universes,
        "strongest_universe": strongest,
        "weakest_universe": weakest,
        "summary_table": [
            {
                "universe": k,
                "records": v.get("record_count"),
                "avg_confidence": v.get("avg_research_board_confidence"),
                "risk_problems": v.get("risk_problem_count"),
            }
            for k, v in universes.items()
        ],
    }


def format_compare_console(payload: Dict[str, Any]) -> str:
    if payload.get("error"):
        return f"❌ {payload['error']}"
    lines = ["", "UNIVERSE COMPARISON (research only)", "=" * 50]
    lines.append(f"Strongest universe: {payload.get('strongest_universe') or 'n/a'}")
    lines.append(f"Weakest universe: {payload.get('weakest_universe') or 'n/a'}")
    lines.append("")
    for row in payload.get("summary_table") or []:
        lines.append(
            f"  · {row.get('universe')}: {row.get('records')} records, "
            f"avg confidence {row.get('avg_confidence') or 'n/a'}, "
            f"risk problems {row.get('risk_problems')}"
        )
    for key, info in (payload.get("universes") or {}).items():
        if info.get("error"):
            lines.append(f"\n  ⚠️  {key}: {info['error']}")
        elif info.get("manual_review"):
            lines.append(f"\n  Manual review ({key}): {', '.join(info['manual_review'][:6])}")
    return "\n".join(lines)
