"""
DATAEDGE1 — Data coverage audit per ticker and analyst desk.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from configs.analyst_data_requirements import DESK_REQUIREMENTS, FieldRequirement
from configs.source_registry import build_source_registry_entries

try:
    from src.data.datafill.enrichment_bridge import cache_field_value
except ImportError:
    def cache_field_value(ticker: str, field_name: str):  # type: ignore
        return None

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

COVERAGE_LABELS = ("Complete", "Usable", "Partial", "Weak", "Missing")


def _field_available(record: Dict[str, Any], req: FieldRequirement) -> Tuple[bool, str, str]:
    """Return (available, source_checked, status_note)."""
    ticker = str(record.get("ticker") or "").upper()
    fname = req.field_name
    desk = (record.get("analyst_reports") or {}).get(req.analyst_desk) or {}

    mapping = {
        "revenue": (record.get("fundamentals_snapshot") or {}).get("revenue"),
        "revenue_growth": (record.get("fundamentals_snapshot") or {}).get("revenue_growth") or record.get("revenue_growth"),
        "free_cash_flow": (record.get("fundamentals_snapshot") or {}).get("free_cashflow"),
        "ohlcv_history": record.get("ohlcv_source") or record.get("data_status") == "OK",
        "current_price": record.get("current_price") or record.get("last_price") or record.get("price"),
        "support_levels": (record.get("key_levels") or {}).get("support"),
        "resistance_levels": (record.get("key_levels") or {}).get("resistance"),
        "detected_patterns": record.get("patterns") or record.get("matched_patterns"),
        "invalidation_level": (record.get("risk_plan") or {}).get("invalidation_level"),
        "target_level": (record.get("risk_plan") or {}).get("target_price"),
        "risk_reward": (record.get("risk_plan") or {}).get("risk_reward_ratio") or record.get("risk_reward_ratio"),
        "historical_sample_size": record.get("historical_sample_size"),
        "pattern_dependability_label": record.get("historical_dependability_label"),
        "earnings_calendar": record.get("next_earnings_date") or desk.get("next_earnings_date"),
        "options_chain": desk.get("options_chain_data_available") or record.get("options_chain_available"),
        "daily_risk_gate_status": record.get("trade_allowed") is not None,
        "data_quality": record.get("data_status"),
    }
    val = mapping.get(fname)
    if val is None or val in ("", [], {}):
        cached = cache_field_value(ticker, fname)
        if cached is not None and cached not in ("", [], {}):
            return True, "datafill_cache", "from DATAFILL cache"
    if val is None:
        ev_missing = False
        for row in desk.get("fundamentals_evidence") or desk.get("technical_evidence") or []:
            if row.get("category_key") == fname or row.get("category", "").lower().replace(" ", "_") == fname:
                ev_missing = row.get("missing_data")
                if not ev_missing and row.get("score") is not None:
                    return True, req.preferred_source, "from evidence table"
        if desk.get(f"{fname}") or record.get(fname):
            return True, req.preferred_source, "on record"
        return False, req.preferred_source, "missing — not scored"

    if val in (None, "", [], {}):
        return False, req.preferred_source, "empty on record"
    return True, str(record.get("ohlcv_source") or record.get("price_source") or req.preferred_source), "present"


def audit_desk_coverage(record: Dict[str, Any], desk: str) -> Dict[str, Any]:
    reqs = DESK_REQUIREMENTS.get(desk, ())
    available: List[str] = []
    missing: List[str] = []
    stale: List[str] = []
    source_checked: List[str] = []
    source_success: List[str] = []
    source_failed: List[str] = []
    actions: List[str] = []

    registry = {e.source_name: e for e in build_source_registry_entries()}

    for req in reqs:
        ok, src, note = _field_available(record, req)
        source_checked.append(req.preferred_source)
        if ok:
            available.append(req.field_name)
            source_success.append(req.preferred_source)
        else:
            missing.append(req.field_name)
            source_failed.append(req.preferred_source)
            backup = req.backup_sources[0] if req.backup_sources else ""
            reg = registry.get(req.preferred_source.replace("_", " ").title())
            if reg and reg.enabled_status == "KEY_MISSING":
                actions.append(f"{req.field_name}: API key missing for {req.preferred_source} — try {backup or 'manual review'}")
            elif backup:
                actions.append(f"{req.field_name}: fetch via {backup} or refresh cache")
            else:
                actions.append(f"{req.field_name}: manual research required — {req.notes or req.missing_behavior}")

    total = len(reqs) or 1
    score = round(len(available) / total * 100.0, 1)
    if score >= 90:
        label = "Complete"
    elif score >= 70:
        label = "Usable"
    elif score >= 50:
        label = "Partial"
    elif score >= 25:
        label = "Weak"
    else:
        label = "Missing"

    return {
        "desk": desk,
        "required_fields": [r.field_name for r in reqs],
        "available_fields": available,
        "missing_fields": missing,
        "stale_fields": stale,
        "source_checked": sorted(set(source_checked)),
        "source_success": sorted(set(source_success)),
        "source_failed": sorted(set(source_failed)),
        "backup_source_available": any(r.backup_sources for r in reqs),
        "recommended_fetch_action": actions[:8],
        "coverage_score": score,
        "coverage_label": label,
    }


def audit_ticker_coverage(record: Dict[str, Any]) -> Dict[str, Any]:
    rec = dict(record)
    desks = {}
    for desk in DESK_REQUIREMENTS:
        desks[desk] = audit_desk_coverage(rec, desk)

    scores = [d["coverage_score"] for d in desks.values()]
    avg = sum(scores) / len(scores) if scores else 0.0
    if avg >= 85:
        overall = "Complete"
    elif avg >= 65:
        overall = "Usable"
    elif avg >= 45:
        overall = "Partial"
    elif avg >= 20:
        overall = "Weak"
    else:
        overall = "Missing"

    return {
        "ticker": rec.get("ticker"),
        "data_coverage_label": overall,
        "data_coverage_score": round(avg, 1),
        "desks": desks,
        "pipeline_bug_suspected": bool(
            rec.get("data_status") == "OK"
            and desks.get("technical", {}).get("coverage_label") == "Missing"
        ),
        "manual_research_needed": overall in ("Partial", "Weak", "Missing"),
    }


def run_data_coverage_audit(
    *,
    ticker: Optional[str] = None,
    latest: bool = False,
    top: Optional[int] = None,
) -> Dict[str, Any]:
    from src.verification.common import resolve_records

    records, source = resolve_records(ticker=ticker, latest=latest, top=top)
    audits = [audit_ticker_coverage(r) for r in records]
    return {
        "title": "Data Coverage Audit (DATAEDGE1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_path": source,
        "tickers": audits,
        "summary": f"Audited {len(audits)} ticker(s)",
    }


def write_data_coverage_audit(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    import json

    js = REPORTS / f"data_coverage_audit_{ts}.json"
    md = REPORTS / f"data_coverage_audit_{ts}.md"
    js.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [f"# {payload.get('title')}", "", f"**Generated:** {payload.get('generated_at')}", ""]
    for t in payload.get("tickers") or []:
        lines.append(f"## {t.get('ticker')} — {t.get('data_coverage_label')} ({t.get('data_coverage_score')})")
        for desk, info in (t.get("desks") or {}).items():
            lines.append(f"- **{desk}:** {info.get('coverage_label')} — missing: {', '.join(info.get('missing_fields') or [])[:120]}")
        lines.append("")
    md.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(js), "markdown": str(md)}


def format_data_coverage_console(payload: Dict[str, Any]) -> str:
    lines = ["", "DATA COVERAGE AUDIT", "=" * 50]
    for t in payload.get("tickers") or []:
        lines.append(f"  {t.get('ticker')} — {t.get('data_coverage_label')} ({t.get('data_coverage_score')})")
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"\nReport: {paths['markdown']}")
    return "\n".join(lines)
