"""
Phase V3B — Single-ticker deep dive report (research only).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
_FORBIDDEN = ("buy", "sell", "take trade", "trade now", "guaranteed setup")


def _find_ticker_record(ticker: str) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    from src.app.watchlist_loader import list_watchlist_paths, load_watchlist_json, records_from_watchlist_data

    t = ticker.upper()
    for path in list_watchlist_paths():
        try:
            data = load_watchlist_json(path)
            for rec in records_from_watchlist_data(data):
                if str(rec.get("ticker", "")).upper() == t:
                    return rec, str(path)
        except Exception:
            continue
    return None, None


def build_deep_dive_payload(ticker: str) -> Dict[str, Any]:
    t = ticker.upper()
    record, source = _find_ticker_record(t)
    if not record:
        return {
            "ticker": t,
            "error": f"No recent scan data for {t}. Run: python3 main.py scan-universe custom --tickers {t}",
            "suggested_command": f"python3 main.py scan-universe custom --tickers {t}",
        }

    from src.opportunity.analyst_reports import enrich_analyst_reports

    rec = enrich_analyst_reports(dict(record))
    reports = rec.get("analyst_reports") or {}
    board = rec.get("research_board_summary") or reports.get("research_board") or {}

    pltr_context = None
    if t == "PLTR":
        from src.app.watchlist_loader import load_universe_records

        driver_recs, _ = load_universe_records("pltr_drivers")
        if driver_recs:
            from src.opportunity.pltr_driver_summary import build_pltr_driver_summary

            pltr_context = build_pltr_driver_summary(driver_recs)

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "ticker": t,
        "source_watchlist": source,
        "research_board_summary": board,
        "fundamentals_desk": reports.get("fundamentals") or {},
        "technical_desk": reports.get("technical") or {},
        "catalyst_desk": reports.get("catalyst_quartr") or {},
        "backtest_desk": reports.get("backtest") or {},
        "options_desk": reports.get("options") or {},
        "risk_desk": reports.get("risk") or {},
        "watch_reason": rec.get("watch_reason"),
        "what_would_improve_setup": rec.get("what_would_improve_setup"),
        "what_would_invalidate_interest": rec.get("what_would_invalidate_interest"),
        "next_manual_check": rec.get("next_manual_check"),
        "analyst_questions": rec.get("analyst_questions"),
        "confidence": {
            "fundamentals": rec.get("fundamentals_confidence_label"),
            "technical": rec.get("technical_confidence_label"),
            "catalyst": rec.get("catalyst_confidence_label"),
            "research_board": rec.get("research_board_confidence_label"),
        },
        "options_chain_checklist": {
            "required": rec.get("option_chain_check_required"),
            "notes": rec.get("suggested_contract_research_notes"),
        },
        "pltr_driver_context": pltr_context,
    }


def format_deep_dive_markdown(payload: Dict[str, Any]) -> str:
    if payload.get("error"):
        return (
            f"# Deep Dive — {payload.get('ticker')}\n\n"
            f"**Error:** {payload['error']}\n\n"
            f"Suggested: `{payload.get('suggested_command')}`\n"
        )
    t = payload["ticker"]
    lines = [
        f"# Deep Dive — {t}",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**Source:** {payload.get('source_watchlist')}",
        "",
        "## Research Board Summary",
        "",
        json.dumps(payload.get("research_board_summary") or {}, indent=2, default=str)[:3000],
        "",
        "## Watchlist Reason",
        "",
        f"- **Reason:** {payload.get('watch_reason') or 'n/a'}",
        f"- **Improve:** {payload.get('what_would_improve_setup') or 'n/a'}",
        f"- **Invalidate interest:** {payload.get('what_would_invalidate_interest') or 'n/a'}",
        f"- **Next manual check:** {payload.get('next_manual_check') or 'n/a'}",
        "",
        "## Confidence (context only)",
        "",
        json.dumps(payload.get("confidence") or {}, indent=2),
        "",
        "## Manual Questions",
        "",
        str(payload.get("analyst_questions") or "Manual review required."),
        "",
        "## Options Readiness",
        "",
        json.dumps(payload.get("options_chain_checklist") or {}, indent=2),
    ]
    if payload.get("pltr_driver_context"):
        lines.extend(["", "## PLTR Driver Context", "", json.dumps(payload["pltr_driver_context"], indent=2, default=str)[:2000]])
    lines.extend(["", "---", "*Research only — manual review required.*"])
    text = "\n".join(lines)
    for w in _FORBIDDEN:
        if w in text.lower():
            raise ValueError(f"Forbidden wording: {w}")
    return text


def write_deep_dive_report(ticker: str) -> Tuple[str, str, Dict[str, Any]]:
    payload = build_deep_dive_payload(ticker)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    t = ticker.upper()
    out = ROOT / "reports"
    out.mkdir(parents=True, exist_ok=True)
    md = out / f"deep_dive_{t}_{ts}.md"
    js = out / f"deep_dive_{t}_{ts}.json"
    md.write_text(format_deep_dive_markdown(payload), encoding="utf-8")
    js.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return str(md), str(js), payload
