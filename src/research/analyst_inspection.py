"""
Rules-only desk inspection — validates analyst desks across the research flow.

Research-only oversight; optional LLM hooks elsewhere — this module never requires API keys.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from src.research.ai_research_evaluator import _desk_quality, _score_dimension
from src.research.ticker_data import load_artifact, resolve_universe_tickers

DESK_KEYS = (
    "fundamentals",
    "technicals",
    "patterns",
    "risk_plan",
    "backtest",
    "news",
)

DESK_LABELS = {
    "fundamentals": "Fundamentals",
    "technicals": "Technicals",
    "patterns": "Patterns",
    "risk_plan": "Risk plan",
    "backtest": "Backtest",
    "news": "News",
}

DESK_FIX_COMMANDS = {
    "fundamentals": "python main.py refresh-fundamentals --tickers {ticker} --safe",
    "technicals": "python main.py chart-refresh --ticker {ticker} --timeframe 1D",
    "patterns": "python main.py chart-patterns --ticker {ticker}",
    "risk_plan": "python main.py ticker-risk-plan --ticker {ticker}",
    "backtest": "python main.py refresh-pattern-backtests --tickers {ticker} --safe",
    "news": "python main.py refresh-catalysts --tickers {ticker} --safe",
}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _score_desk(key: str, record: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    """Return (status, note) where status is present|weak|missing."""
    sym = str(record.get("ticker") or "").upper()
    reports = record.get("analyst_reports") or {}

    if key == "fundamentals":
        from src.research.ticker_data import resolve_instrument_type
        if resolve_instrument_type(sym) == "ETF":
            return "present", "Company fundamentals not applicable to ETF; review holdings separately"
        fund = reports.get("fundamentals") or load_artifact(sym, "fundamentals.json") or {}
        q = _desk_quality(fund, keys=("foundation_label", "fundamentals_summary", "company_label"))
        note = fund.get("foundation_label") or fund.get("fundamentals_summary", "")[:40] or None
        return q, note

    if key == "technicals":
        tech = reports.get("technical") or load_artifact(sym, "technicals.json") or {}
        q = _desk_quality(
            tech,
            keys=("technical_grade", "technical_summary", "technical_bias", "trend"),
        )
        note = tech.get("technical_grade") or tech.get("technical_bias") or None
        return q, note

    if key == "patterns":
        pat = load_artifact(sym, "patterns.json") or {}
        matches = pat.get("patterns") or pat.get("detected_patterns") or []
        manual = pat.get("manual_patterns") or []
        if matches or manual:
            return "present", f"{len(matches)} detected" if matches else f"{len(manual)} manual"
        if pat.get("scan_completed") is True and pat.get("chart_status") in ("DATA_OK", "ok"):
            return "present", "Completed scan: no patterns detected"
        if pat.get("status") == "partial" or pat.get("source_status") == "partial":
            return "weak", "partial pattern scan"
        return "missing", None

    if key == "risk_plan":
        rp = record.get("risk_plan") or load_artifact(sym, "risk_plan.json") or {}
        has_target = bool(rp.get("target_price") or rp.get("target"))
        has_inv = bool(rp.get("invalidation_price") or rp.get("invalidation_level"))
        if has_target and has_inv:
            return "present", rp.get("risk_label") or rp.get("risk_plan_type")
        if has_target or has_inv or rp.get("risk_label"):
            return "weak", "incomplete levels"
        return "missing", None

    if key == "backtest":
        bt = reports.get("backtest") or load_artifact(sym, "strategy_backtests.json") or {}
        label = str(bt.get("backtest_edge_label") or bt.get("dependability_label") or "INSUFFICIENT")
        sample = int(bt.get("sample_size") or bt.get("historical_sample_size") or 0)
        if label in ("INSUFFICIENT", "AVOID", ""):
            return "missing" if sample < 5 else "weak", f"{label} n={sample}"
        if label in ("DEVELOPING", "DEPENDABLE", "PROMISING", "WEAK"):
            return "present" if label in ("DEVELOPING", "DEPENDABLE") else "weak", f"{label} n={sample}"
        return "weak", label

    if key == "news":
        news = load_artifact(sym, "news.json") or {}
        items = news.get("items") or news.get("headlines") or []
        if len(items) >= 3:
            return "present", f"{len(items)} items"
        if items:
            return "weak", f"{len(items)} items"
        summary = news.get("summary") or news.get("news_summary")
        if summary and len(str(summary)) > 30:
            return "weak", "summary only"
        return "missing", None

    return "missing", None


def inspect_ticker_desks(record: Dict[str, Any]) -> Dict[str, Any]:
    """Per-desk checklist for one ticker record."""
    sym = str(record.get("ticker") or "").upper()
    desks: List[Dict[str, Any]] = []
    missing_actions: List[Dict[str, str]] = []
    score_total = 0
    max_score = len(DESK_KEYS) * 2

    for key in DESK_KEYS:
        status, note = _score_desk(key, record)
        score_total += _score_dimension(status)
        if status != "present":
            missing_actions.append(
                {
                    "desk": key,
                    "status": status,
                    "action": f"Refresh {DESK_LABELS[key]} desk",
                    "command": DESK_FIX_COMMANDS[key].format(ticker=sym),
                }
            )
        desks.append(
            {
                "key": key,
                "label": DESK_LABELS[key],
                "status": status,
                "note": note,
            }
        )

    present_count = sum(1 for d in desks if d["status"] == "present")
    weak_count = sum(1 for d in desks if d["status"] == "weak")
    missing_count = sum(1 for d in desks if d["status"] == "missing")

    if present_count == len(DESK_KEYS):
        overall = "complete"
    elif missing_count >= 3:
        overall = "incomplete"
    elif present_count >= len(DESK_KEYS) // 2:
        overall = "partial"
    else:
        overall = "needs_work"

    payload = {
        "ticker": sym,
        "desks": desks,
        "present_count": present_count,
        "weak_count": weak_count,
        "missing_count": missing_count,
        "score": score_total,
        "max_score": max_score,
        "overall_status": overall,
        "missing_actions": missing_actions[:8],
        "refresh_command": f"python main.py ticker-refresh --ticker {sym} --safe",
        "inspection_command": f"python main.py desk-inspection --ticker {sym}",
        "mode": "rules_only",
        "research_only": True,
        "generated_at": _now(),
    }
    from src.research.desk_analysis import attach_desk_details

    return attach_desk_details(payload, record)


def inspect_universe_desks(
    universe_key: str = "core_watchlist",
    *,
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    """Site-wide desk inspection summary for supervisor."""
    from src.app.ticker_terminal import load_ticker_record

    tickers = resolve_universe_tickers(universe_key)
    if limit:
        tickers = tickers[:limit]

    rows: List[Dict[str, Any]] = []
    for sym in tickers:
        rec = load_ticker_record(sym)
        if not rec:
            rows.append(
                {
                    "ticker": sym,
                    "overall_status": "no_record",
                    "present_count": 0,
                    "missing_count": len(DESK_KEYS),
                }
            )
            continue
        summary = inspect_ticker_desks(rec)
        rows.append(
            {
                "ticker": sym,
                "overall_status": summary["overall_status"],
                "present_count": summary["present_count"],
                "weak_count": summary["weak_count"],
                "missing_count": summary["missing_count"],
                "score": summary["score"],
                "top_gap": next(
                    (a["desk"] for a in summary["missing_actions"] if a["status"] == "missing"),
                    None,
                ),
            }
        )

    incomplete = [r for r in rows if r.get("overall_status") in ("incomplete", "needs_work", "no_record")]
    return {
        "title": f"Desk Inspection — {universe_key}",
        "universe": universe_key,
        "generated_at": _now(),
        "ticker_count": len(rows),
        "complete_count": sum(1 for r in rows if r.get("overall_status") == "complete"),
        "partial_count": sum(1 for r in rows if r.get("overall_status") == "partial"),
        "incomplete_count": len(incomplete),
        "tickers": rows,
        "incomplete_tickers": incomplete[:15],
        "next_command": f"python main.py desk-inspection --universe {universe_key}",
        "batch_fix_command": "python main.py backtest-watchlist --safe",
        "mode": "rules_only",
        "research_only": True,
    }
