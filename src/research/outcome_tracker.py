"""
JOURNAL1 — Outcome update engine (price comparison, benchmark-relative returns).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from src.research.outcome_journal import (
    JOURNAL_JSONL,
    _latest_by_id,
    _append_jsonl,
    _utc_now,
    save_outcome_file,
)


def _safe_float(val: Any) -> Optional[float]:
    try:
        if val is None:
            return None
        f = float(val)
        return f if f == f else None
    except (TypeError, ValueError):
        return None


def _fetch_price(ticker: str, *, safe: bool = True) -> Tuple[Optional[float], Optional[str]]:
    try:
        from src.data_fetchers.yahoo_fetcher import YahooDataFetcher

        fetcher = YahooDataFetcher()
        quote = fetcher.get_live_quote(ticker.upper())
        price = _safe_float(quote.get("price"))
        if price:
            return price, "yahoo"
        df = fetcher.get_data(ticker.upper(), period="5d", interval="1d")
        if df is not None and not df.empty:
            close = _safe_float(df["Close"].iloc[-1])
            return close, "yahoo_ohlcv"
    except Exception as exc:
        if not safe:
            raise
        return None, str(exc)[:80]
    return None, "missing"


def _fetch_historical_close(ticker: str, days_back: int) -> Optional[float]:
    try:
        from src.data_fetchers.yahoo_fetcher import YahooDataFetcher

        period = "1mo" if days_back <= 30 else "3mo"
        df = YahooDataFetcher().get_data(ticker.upper(), period=period, interval="1d")
        if df is None or df.empty or len(df) <= days_back:
            return None
        return _safe_float(df["Close"].iloc[-(days_back + 1)])
    except Exception:
        return None


def _return_pct(from_price: Optional[float], to_price: Optional[float]) -> Optional[float]:
    if from_price is None or to_price is None or from_price == 0:
        return None
    return round((to_price - from_price) / from_price * 100.0, 2)


def _compute_outcome_label(
    *,
    target_hit: bool,
    invalidation_hit: bool,
    rel_spy: Optional[float],
    data_missing: bool,
) -> str:
    if data_missing:
        return "Data Missing"
    if target_hit:
        return "Target Hit"
    if invalidation_hit:
        return "Invalidation Hit"
    if rel_spy is not None:
        if rel_spy > 1.0:
            return "Outperformed Benchmark"
        if rel_spy < -1.0:
            return "Underperformed Benchmark"
    return "Mixed"


def update_single_entry(entry: Dict[str, Any], *, safe: bool = True) -> Dict[str, Any]:
    updated = dict(entry)
    sym = str(updated.get("ticker") or "").upper()
    entry_px = _safe_float(updated.get("entry_price_reference"))
    target = _safe_float(updated.get("target_price"))
    invalidation = _safe_float(updated.get("invalidation_price"))

    current, source = _fetch_price(sym, safe=safe)
    outcome = dict(updated.get("outcome") or {})
    notes = list(outcome.get("notes") or [])

    if current is None:
        outcome["outcome_label"] = "Data Missing"
        notes.append(f"Price unavailable ({source})")
        outcome["notes"] = notes
        outcome["updated_at"] = _utc_now()
        updated["outcome"] = outcome
        updated["status"] = "review_needed"
        return updated

    current_return = _return_pct(entry_px, current)
    spy_entry = _fetch_historical_close("SPY", 0) if entry_px else None
    qqq_entry = _fetch_historical_close("QQQ", 0) if entry_px else None
    spy_now, _ = _fetch_price("SPY", safe=safe)
    qqq_now, _ = _fetch_price("QQQ", safe=safe)
    spy_ret = _return_pct(spy_entry or entry_px, spy_now) if spy_now else None
    qqq_ret = _return_pct(qqq_entry or entry_px, qqq_now) if qqq_now else None
    rel_spy = round(current_return - spy_ret, 2) if current_return is not None and spy_ret is not None else None
    rel_qqq = round(current_return - qqq_ret, 2) if current_return is not None and qqq_ret is not None else None

    target_hit = bool(target and current >= target) if sym else False
    invalidation_hit = bool(invalidation and current <= invalidation) if sym else False

    if target and entry_px:
        favorable = max(0.0, (max(current, target) - entry_px) / entry_px * 100)
        adverse = max(0.0, (entry_px - min(current, invalidation or current)) / entry_px * 100)
    else:
        favorable = _return_pct(entry_px, current)
        adverse = abs(_return_pct(entry_px, current) or 0) if current_return and current_return < 0 else 0

    created = updated.get("created_at")
    windows = list(outcome.get("windows") or [])
    review = updated.get("review_dates") or {}
    now = datetime.now(timezone.utc)

    for label, days in (("plus_1d", 1), ("plus_5d", 5), ("plus_10d", 10), ("plus_30d", 30)):
        due_s = review.get(label)
        if not due_s:
            continue
        try:
            due = datetime.fromisoformat(due_s.replace("Z", "+00:00"))
        except ValueError:
            continue
        if now >= due and not any(w.get("window_days") == days for w in windows):
            hist = _fetch_historical_close(sym, days)
            win_ret = _return_pct(entry_px, hist or current)
            windows.append(
                {
                    "window_days": days,
                    "due_at": due_s,
                    "checked_at": _utc_now(),
                    "current_price": hist or current,
                    "current_return_pct": win_ret,
                    "spy_return_pct": spy_ret,
                    "qqq_return_pct": qqq_ret,
                    "relative_return_vs_spy": rel_spy,
                    "relative_return_vs_qqq": rel_qqq,
                }
            )

    outcome.update(
        {
            "current_price": current,
            "current_return_pct": current_return,
            "spy_return_same_window_pct": spy_ret,
            "qqq_return_same_window_pct": qqq_ret,
            "relative_return_vs_spy": rel_spy,
            "relative_return_vs_qqq": rel_qqq,
            "target_hit": target_hit,
            "invalidation_hit": invalidation_hit,
            "target_hit_date": _utc_now() if target_hit and not outcome.get("target_hit_date") else outcome.get("target_hit_date"),
            "invalidation_hit_date": _utc_now()
            if invalidation_hit and not outcome.get("invalidation_hit_date")
            else outcome.get("invalidation_hit_date"),
            "max_favorable_move_pct": favorable,
            "max_adverse_move_pct": adverse,
            "outcome_label": _compute_outcome_label(
                target_hit=target_hit,
                invalidation_hit=invalidation_hit,
                rel_spy=rel_spy,
                data_missing=False,
            ),
            "windows": windows,
            "price_source": source,
            "updated_at": _utc_now(),
            "notes": notes,
        }
    )
    updated["outcome"] = outcome

    if target_hit:
        updated["status"] = "target_hit"
    elif invalidation_hit:
        updated["status"] = "invalidation_hit"
    elif updated.get("status") == "open":
        updated["status"] = "open"

    return updated


def update_outcomes(*, safe: bool = True) -> Dict[str, Any]:
    latest = _latest_by_id()
    open_entries = [e for e in latest.values() if e.get("status") == "open"]
    updated_rows: List[Dict[str, Any]] = []
    for entry in open_entries:
        new_entry = update_single_entry(entry, safe=safe)
        updated_rows.append(new_entry)
        save_outcome_file(new_entry)
        _append_jsonl(new_entry)

    return {
        "generated_at": _utc_now(),
        "open_processed": len(open_entries),
        "updated": len(updated_rows),
        "entries": updated_rows,
        "research_only": True,
    }


def run_earnings_outcome_review(ticker: str) -> Dict[str, Any]:
    from src.research.earnings_runup_study import load_latest_earnings_runup_study
    from src.research.outcome_journal import list_entries, REPORTS

    sym = ticker.upper().strip()
    entries = [e for e in list_entries(ticker=sym) if e.get("earnings_tied")]
    study = load_latest_earnings_runup_study(sym) or {}
    current, _ = _fetch_price(sym, safe=True)

    payload = {
        "title": f"Earnings Outcome Review — {sym}",
        "generated_at": _utc_now(),
        "ticker": sym,
        "journal_entries": len(entries),
        "current_price": current,
        "runup_study_available": bool(study),
        "runup_conclusion": (study.get("hypothesis_evaluation") or {}).get("conclusion"),
        "condition_filter_supported": (study.get("conditional_evaluation") or {}).get("conclusion"),
        "entries_review": [],
        "research_only": True,
    }
    for e in entries[:5]:
        ev = e.get("ai_label") or e.get("final_research_label")
        out = e.get("outcome") or {}
        payload["entries_review"].append(
            {
                "journal_id": e.get("journal_id"),
                "ai_label": ev,
                "outcome_label": out.get("outcome_label"),
                "label_matched": ev and out.get("outcome_label") not in ("Data Missing",),
            }
        )

    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"earnings_outcome_review_{sym}_{ts}.json"
    md_path = REPORTS / f"earnings_outcome_review_{sym}_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(
        f"# Earnings Outcome Review — {sym}\n\nGenerated: {payload['generated_at']}\n\n"
        f"Run-up study: {payload.get('runup_conclusion') or '—'}\n\n*Research only.*\n",
        encoding="utf-8",
    )
    payload["report_paths"] = {"json": str(json_path), "markdown": str(md_path)}
    return payload
