"""OPTIONSCHAIN1 — diagnose options chain coverage per ticker."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
OPTIONS_CACHE = ROOT / "data" / "cache" / "options"
MANUAL_OPTIONS = ROOT / "data" / "manual" / "options"


def _load_options_cache(ticker: str) -> Optional[Dict[str, Any]]:
    path = OPTIONS_CACHE / f"{ticker.upper()}_options_chain_normalized.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def diagnose_options_chain_for_ticker(ticker: str, record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    if record is None:
        from src.app.research_dashboard import load_latest_research_records

        records, _, _ = load_latest_research_records()
        record = next((r for r in records if str(r.get("ticker", "")).upper() == sym), {"ticker": sym})

    cache = _load_options_cache(sym)
    manual_path = MANUAL_OPTIONS / f"{sym}_manual_chain_checklist.md"
    opts = (record.get("analyst_reports") or {}).get("options") or {}
    chain_available = bool(
        (cache or {}).get("chain_available")
        or record.get("options_chain_available")
        or opts.get("options_chain_data_available")
    )
    status = (cache or {}).get("options_data_status") or (
        "PARTIAL_CHAIN" if chain_available else "MANUAL_REVIEW_REQUIRED"
    )
    expirations = (cache or {}).get("expirations") or []
    reasons: List[str] = []
    if not chain_available:
        reasons.append("no live chain cached — manual checklist required")
    if status == "MANUAL_REVIEW_REQUIRED":
        reasons.append("options API unavailable or empty expirations")
    if opts.get("options_realism_label") == "Insufficient chain data":
        reasons.append("options desk reports insufficient chain data")

    return {
        "ticker": sym,
        "options_data_status": status,
        "chain_available": chain_available,
        "expiration_count": (cache or {}).get("expiration_count") or len(expirations),
        "nearest_expiration": (cache or {}).get("nearest_expiration") or (expirations[0] if expirations else None),
        "liquidity_label": (cache or {}).get("liquidity_label"),
        "manual_contract_review_required": (cache or {}).get("manual_contract_review_required", True),
        "manual_checklist_path": str(manual_path) if manual_path.exists() else (cache or {}).get("manual_checklist_path"),
        "cache_path": str(OPTIONS_CACHE / f"{sym}_options_chain_normalized.json")
        if (OPTIONS_CACHE / f"{sym}_options_chain_normalized.json").exists()
        else None,
        "options_realism_label": opts.get("options_realism_label") or record.get("options_label"),
        "unavailable_reason": "; ".join(reasons) if reasons else "",
        "next_command": f"python main.py refresh-options-data --tickers {sym} --safe"
        if not chain_available
        else f"python main.py diagnose-options-chain --tickers {sym} --latest",
    }


def run_diagnose_options_chain(
    tickers: Optional[List[str]] = None,
    *,
    latest: bool = False,
) -> Dict[str, Any]:
    from src.app.research_dashboard import load_latest_research_records
    from src.data.datafill.enrichment_bridge import enrich_records_if_needed

    if tickers:
        syms = [t.upper().strip() for t in tickers if t.strip()]
    elif latest:
        records, source, generated_at = load_latest_research_records()
        syms = [str(r.get("ticker") or "").upper() for r in records if r.get("ticker")][:20]
    else:
        syms = []

    records, source, generated_at = load_latest_research_records()
    records = enrich_records_if_needed(list(records))
    by_ticker = {str(r.get("ticker", "")).upper(): r for r in records}
    results = [diagnose_options_chain_for_ticker(t, by_ticker.get(t)) for t in syms]
    with_chain = sum(1 for r in results if r.get("chain_available"))

    payload = {
        "title": "Options Chain Diagnostics (OPTIONSCHAIN1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_path": source,
        "research_generated_at": generated_at,
        "with_chain": with_chain,
        "results": results,
        "summary": f"{with_chain}/{len(results)} tickers with partial chain data",
    }
    paths = _write_report(payload)
    payload["report_paths"] = paths
    return payload


def _write_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"options_chain_diagnostics_{ts}.json"
    md_path = REPORTS / f"options_chain_diagnostics_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [f"# {payload.get('title')}", "", payload.get("summary", ""), ""]
    for r in payload.get("results") or []:
        lines.extend(
            [
                f"## {r.get('ticker')}",
                f"- Status: {r.get('options_data_status')}",
                f"- Chain: {r.get('chain_available')} · expirations: {r.get('expiration_count')}",
                f"- Realism: {r.get('options_realism_label') or '—'}",
                f"- Reason: {r.get('unavailable_reason') or '—'}",
                f"- Next: `{r.get('next_command')}`",
                "",
            ]
        )
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
