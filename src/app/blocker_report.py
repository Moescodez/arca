"""
FULL-CYCLE1 — Blocker frequency report (expose gates, never weaken them).
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

BLOCKER_GROUPS = {
    "missing_target": [r"missing.?target", r"target price missing"],
    "missing_invalidation": [r"missing.?invalidation", r"invalidation level missing", r"invalidation missing"],
    "missing_rr": [r"missing.?rr", r"missing.?r/r", r"R/R", r"risk.?reward"],
    "BAD_RISK": [r"BAD_RISK", r"bad_risk"],
    "BAD_DATA": [r"BAD_DATA", r"bad_data", r"price_data_status_bad_data", r"data_status"],
    "backtest_insufficient": [r"backtest.?INSUFFICIENT", r"INSUFFICIENT", r"backtest insufficient"],
    "source_conflict": [r"source.?conflict", r"Conflict", r"single.?source"],
    "data_coverage_missing": [r"coverage.?missing", r"missing.?field", r"coverage_missing"],
    "stale_fundamentals": [r"stale.?fundamental", r"fundamentals.?weak"],
    "missing_options_data": [r"options.?chain", r"manual.?contract", r"options.?missing"],
    "missing_catalyst_evidence": [r"catalyst.?missing", r"earnings.?missing", r"catalyst.?weak"],
    "poor_technical_structure": [r"technical.?weak", r"setup grade", r"bias watch", r"not actionable"],
    "poor_fundamentals": [r"fundamentals.?weak", r"foundation.?weak", r"Avoid"],
    "market_regime_conflict": [r"market.?regime", r"VIX", r"macro.?conflict"],
}


def _classify_reason(reason: str) -> str:
    text = str(reason or "")
    for group, patterns in BLOCKER_GROUPS.items():
        for pat in patterns:
            if re.search(pat, text, re.I):
                return group
    return "other"


def _load_latest_records() -> tuple[List[Dict[str, Any]], Optional[str]]:
    from src.app.research_dashboard import load_latest_research_records

    records, source, _ = load_latest_research_records()
    return list(records), source


def run_blocker_report(*, latest: bool = True) -> Dict[str, Any]:
    records, source = _load_latest_records()
    from src.data.datafill.enrichment_bridge import enrich_records_if_needed, top_blocker_summary

    enriched = enrich_records_if_needed(records)
    summary = top_blocker_summary(enriched)

    all_reasons: List[str] = []
    per_ticker: List[Dict[str, Any]] = []

    for rec in enriched:
        sym = str(rec.get("ticker") or "").upper()
        reasons = list(rec.get("top5_block_reasons") or [])
        reasons.extend(rec.get("risk_plan", {}).get("block_reasons") or [])
        reasons.extend(rec.get("block_reasons") or [])
        hard = []
        for r in reasons:
            if r and r not in hard:
                hard.append(r)
        groups = [_classify_reason(r) for r in hard]
        per_ticker.append({"ticker": sym, "block_reasons": hard, "groups": sorted(set(groups))})
        all_reasons.extend(hard)

    for b in summary.get("blocked_candidates") or []:
        for r in b.get("block_reasons") or []:
            all_reasons.append(r)

    grouped = Counter(_classify_reason(r) for r in all_reasons)
    ranked = grouped.most_common()

    payload = {
        "title": "Blocker Report (FULL-CYCLE1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_path": source,
        "latest": latest,
        "ticker_count": len(enriched),
        "top5_qualified": summary.get("top5_qualified", 0),
        "top5_blocked": summary.get("top5_blocked", 0),
        "defensive_mode": summary.get("defensive_mode"),
        "no_candidates_message": summary.get("no_candidates_message"),
        "blocker_groups": [{"group": g, "count": c} for g, c in ranked],
        "raw_reason_counts": dict(Counter(all_reasons).most_common(30)),
        "per_ticker": per_ticker,
        "question": "What exactly prevents this system from promoting legitimate research candidates?",
        "answer_summary": (
            f"Top blockers: {', '.join(f'{g}({c})' for g, c in ranked[:5]) or 'none recorded'}. "
            "Gates are defensive by design — fix data/risk evidence before expecting Top 5 promotion."
        ),
    }
    paths = write_blocker_report(payload)
    payload["report_paths"] = paths
    return payload


def write_blocker_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"blocker_report_{ts}.json"
    md_path = REPORTS / f"blocker_report_{ts}.md"
    latest_path = REPORTS / "blocker_report_latest.json"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    latest_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        f"# Blocker Report — {payload.get('generated_at')}",
        "",
        payload.get("answer_summary", ""),
        "",
        f"**Tickers:** {payload.get('ticker_count')} · **Top 5 qualified:** {payload.get('top5_qualified')} · **Blocked:** {payload.get('top5_blocked')}",
        "",
        "## Blocker groups (frequency)",
        "",
    ]
    for row in payload.get("blocker_groups") or []:
        lines.append(f"- **{row.get('group')}**: {row.get('count')}")
    lines.extend(["", "## Per ticker (sample)", ""])
    for row in (payload.get("per_ticker") or [])[:15]:
        lines.append(f"- **{row.get('ticker')}**: {', '.join(row.get('groups') or []) or '—'}")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "latest": str(latest_path)}


def format_blocker_report_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        "BLOCKER REPORT",
        "=" * 50,
        payload.get("answer_summary", ""),
        "",
        "Top groups:",
    ]
    for row in (payload.get("blocker_groups") or [])[:10]:
        lines.append(f"  · {row.get('group')}: {row.get('count')}")
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"\nReport: {paths['markdown']}")
    return "\n".join(lines)
