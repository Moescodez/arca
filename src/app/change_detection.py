"""
Phase V3D — Session-to-session change detection.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.app.watchlist_loader import list_watchlist_paths, load_watchlist_json, records_from_watchlist_data


def _index_records(records: List[Dict]) -> Dict[str, Dict]:
    return {str(r.get("ticker", "")).upper(): r for r in records if r.get("ticker")}


def detect_changes(
    *,
    current_path: Optional[str] = None,
    previous_path: Optional[str] = None,
) -> Dict[str, Any]:
    paths = list_watchlist_paths(limit=10)
    if len(paths) < 1:
        return {"error": "No watchlist files found — run a scan first."}

    curr_path = Path(current_path) if current_path else paths[0]
    prev_path: Optional[Path] = None
    if previous_path:
        prev_path = Path(previous_path)
    elif len(paths) > 1:
        prev_path = paths[1]

    curr_data = load_watchlist_json(curr_path)
    curr_recs = _index_records(records_from_watchlist_data(curr_data))

    if not prev_path or not prev_path.exists():
        return {
            "current": str(curr_path),
            "previous": None,
            "message": "No previous watchlist to compare — this is the first session.",
            "changes": [],
        }

    prev_data = load_watchlist_json(prev_path)
    prev_recs = _index_records(records_from_watchlist_data(prev_data))

    changes: List[Dict[str, Any]] = []
    all_tickers = set(curr_recs) | set(prev_recs)

    for ticker in sorted(all_tickers):
        c = curr_recs.get(ticker)
        p = prev_recs.get(ticker)
        if not p:
            changes.append({"ticker": ticker, "change": "new_in_watchlist"})
            continue
        if not c:
            changes.append({"ticker": ticker, "change": "removed_from_watchlist"})
            continue

        entry: Dict[str, Any] = {"ticker": ticker}
        flags: List[str] = []

        for field, label in (
            ("research_classification", "classification"),
            ("opportunity_tier", "tier"),
            ("risk_status", "risk_gate"),
            ("setup_label", "technical_grade"),
            ("company_evaluation_label", "fundamentals_label"),
            ("catalyst_type", "catalyst"),
        ):
            if c.get(field) != p.get(field):
                flags.append(label)
                entry[f"{label}_from"] = p.get(field)
                entry[f"{label}_to"] = c.get(field)

        cs = float(c.get("research_board_confidence_score") or 0)
        ps = float(p.get("research_board_confidence_score") or 0)
        if abs(cs - ps) >= 5:
            flags.append("confidence")
            entry["confidence_from"] = ps
            entry["confidence_to"] = cs

        if c.get("next_manual_check") != p.get("next_manual_check"):
            flags.append("manual_check")
            entry["new_manual_check"] = c.get("next_manual_check")

        if flags:
            entry["changes"] = flags
            if cs > ps + 5:
                entry["direction"] = "improved"
            elif cs < ps - 5:
                entry["direction"] = "worsened"
            changes.append(entry)

    improved = [c for c in changes if c.get("direction") == "improved"]
    worsened = [c for c in changes if c.get("direction") == "worsened"]

    return {
        "current": str(curr_path),
        "previous": str(prev_path),
        "total_changes": len(changes),
        "improved_tickers": [c["ticker"] for c in improved],
        "worsened_tickers": [c["ticker"] for c in worsened],
        "changes": changes,
    }


def format_what_changed_console(payload: Dict[str, Any]) -> str:
    if payload.get("error"):
        return f"❌ {payload['error']}"
    lines = ["", "WHAT CHANGED (research session diff)", "=" * 50]
    if payload.get("message"):
        lines.append(payload["message"])
        return "\n".join(lines)
    lines.append(f"Current:  {payload.get('current')}")
    lines.append(f"Previous: {payload.get('previous')}")
    lines.append(f"Changes:  {payload.get('total_changes')}")
    if payload.get("improved_tickers"):
        lines.append(f"Improved: {', '.join(payload['improved_tickers'][:10])}")
    if payload.get("worsened_tickers"):
        lines.append(f"Worsened: {', '.join(payload['worsened_tickers'][:10])}")
    for ch in (payload.get("changes") or [])[:15]:
        flags = ", ".join(ch.get("changes") or [ch.get("change", "")])
        lines.append(f"  · {ch.get('ticker')}: {flags}")
    return "\n".join(lines)
