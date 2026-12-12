"""
FULL TERMINAL — universe list, refresh, and batch scan.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.ticker_data import (
    load_universes_config,
    list_universes,
    resolve_universe_tickers,
)

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
UNIVERSE_DATA = ROOT / "data" / "universes"


def universe_list_payload() -> Dict[str, Any]:
    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "universes": list_universes(),
        "research_only": True,
    }


def universe_refresh(universe_key: str, *, safe: bool = True) -> Dict[str, Any]:
    """Refresh universe ticker list — expands from config; optional yfinance sample when not safe."""
    tickers = resolve_universe_tickers(universe_key)
    sample_note = None

    if universe_key in ("nasdaq100", "nasdaq100_sample", "sp500", "sp500_sample") and not safe:
        expanded = _try_expand_index_universe(universe_key)
        if expanded:
            tickers = expanded
        else:
            sample_note = "Representative sample — run universe-refresh without --safe to attempt expansion."
    elif universe_key in ("nasdaq100", "nasdaq100_sample", "sp500", "sp500_sample"):
        sample_note = "Representative sample — run universe-refresh to expand when safe expansion is available."

    UNIVERSE_DATA.mkdir(parents=True, exist_ok=True)
    payload = {
        "universe": universe_key,
        "tickers": tickers,
        "ticker_count": len(tickers),
        "refreshed_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "safe_mode": safe,
        "sample_note": sample_note,
        "note": sample_note or "Universe metadata refreshed from configs/universes.yaml",
        "research_only": True,
    }
    out = UNIVERSE_DATA / f"{universe_key}.json"
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def _try_expand_index_universe(universe_key: str) -> List[str]:
    """Best-effort index expansion — capped, cache-friendly."""
    try:
        import yfinance as yf

        if "nasdaq" in universe_key.lower():
            # Wikipedia/NASDAQ-100 components via yfinance tickers module if available
            tickers = list(getattr(yf, "tickers_nasdaq100", lambda: [])() or [])
        else:
            tickers = list(getattr(yf, "tickers_sp500", lambda: [])() or [])
        return [str(t).upper().replace(".", "-") for t in tickers[:100] if t]
    except Exception:
        return []


def _source_health_summary() -> Dict[str, Any]:
    try:
        from src.data.source_health_check import run_source_health_check

        health = run_source_health_check()
        return {
            "overall_status": health.get("overall_status") or health.get("summary"),
            "providers": (health.get("providers") or health.get("sources") or [])[:10],
        }
    except Exception as exc:
        return {"overall_status": "unknown", "error": str(exc)[:120]}


def _save_partial_scan(universe_key: str, results: List[Dict[str, Any]], progress: str) -> None:
    UNIVERSE_DATA.mkdir(parents=True, exist_ok=True)
    partial = UNIVERSE_DATA / f"partial_{universe_key}.json"
    partial.write_text(
        json.dumps(
            {
                "universe": universe_key,
                "progress": progress,
                "updated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                "results": results,
            },
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )


def _batch_config() -> Dict[str, Any]:
    cfg = load_universes_config()
    return cfg.get("batching") or {}


def universe_scan(
    universe_key: str,
    *,
    safe: bool = True,
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    """Batch scan universe tickers with rate-limit aware delays."""
    tickers = resolve_universe_tickers(universe_key)
    batch_cfg = _batch_config()
    max_safe = int(batch_cfg.get("max_tickers_per_safe_scan") or 25)
    if safe and len(tickers) > max_safe:
        tickers = tickers[:max_safe]
    if limit:
        tickers = tickers[:limit]

    batch_size = int(batch_cfg.get("default_batch_size") or 5)
    delay = float(batch_cfg.get("delay_seconds_between_batches") or 1.5)

    from src.app.ticker_terminal import refresh_ticker_safe

    results: List[Dict[str, Any]] = []
    total = len(tickers)
    for i, sym in enumerate(tickers):
        try:
            row = refresh_ticker_safe(sym)
            results.append({"ticker": sym, "status": "ok", "summary": row.get("summary"), "progress": f"{i+1}/{total}"})
        except Exception as exc:
            results.append({"ticker": sym, "status": "error", "error": str(exc)[:160], "progress": f"{i+1}/{total}"})
        if (i + 1) % batch_size == 0 or i + 1 == total:
            _save_partial_scan(universe_key, results, f"{i+1}/{total}")
        if safe and (i + 1) % batch_size == 0 and i + 1 < len(tickers):
            time.sleep(delay)

    payload = {
        "title": f"Universe Scan — {universe_key}",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "universe": universe_key,
        "safe_mode": safe,
        "tickers_scanned": len(results),
        "ok_count": sum(1 for r in results if r.get("status") == "ok"),
        "progress": f"{len(results)}/{total}",
        "source_health": _source_health_summary(),
        "partial_path": str(UNIVERSE_DATA / f"partial_{universe_key}.json"),
        "results": results,
        "research_only": True,
    }
    paths = _write_universe_report(payload, prefix="universe_scan")
    payload["report_paths"] = paths
    return payload


def universe_strategy_scan(universe_key: str, *, safe: bool = True, limit: Optional[int] = None) -> Dict[str, Any]:
    scan = universe_scan(universe_key, safe=safe, limit=limit)
    from src.research.strategy_match_engine import evaluate_strategy_match
    from src.app.ticker_terminal import load_ticker_record

    matches = []
    for row in scan.get("results") or []:
        sym = row.get("ticker")
        if not sym:
            continue
        rec = load_ticker_record(sym)
        if rec:
            matches.append(evaluate_strategy_match(rec))

    matches.sort(key=lambda x: -x.get("strategy_match_score", 0))
    payload = {
        **scan,
        "title": f"Universe Strategy Match Scan — {universe_key}",
        "strategy_matches": matches,
        "strong_matches": [m for m in matches if m.get("strategy_confidence") == "STRONG_MATCH"],
    }
    paths = _write_universe_report(payload, prefix="universe_strategy_scan")
    payload["report_paths"] = paths
    return payload


def universe_top_research(universe_key: str, *, top: int = 25, safe: bool = True) -> Dict[str, Any]:
    from src.research.strategy_match_engine import rank_strategy_matches
    from src.app.ticker_terminal import load_ticker_record

    tickers = resolve_universe_tickers(universe_key)
    batch_cfg = _batch_config()
    if safe:
        tickers = tickers[: int(batch_cfg.get("max_tickers_per_safe_scan") or 25)]

    records = []
    for sym in tickers:
        rec = load_ticker_record(sym)
        if rec:
            records.append(rec)

    ranked = rank_strategy_matches(records)
    research = []
    watchlist = []
    blocked = []
    for row in ranked:
        sym = row.get("ticker")
        rec = next((r for r in records if r.get("ticker") == sym), {})
        classification = str(rec.get("research_classification") or "")
        if "Avoid" in classification or row.get("strategy_confidence") == "NO_MATCH":
            blocked.append(row)
        elif row.get("strategy_confidence") in ("STRONG_MATCH", "MODERATE_MATCH") and rec.get("trade_allowed"):
            research.append(row)
        else:
            watchlist.append(row)

    payload = {
        "title": f"Universe Top Research — {universe_key}",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "universe": universe_key,
        "top_n": top,
        "research_candidates": research[:top],
        "watchlist_candidates": watchlist[:top],
        "blocked_candidates": blocked[:top],
        "all_ranked": ranked[: top * 2],
        "research_only": True,
    }
    paths = _write_universe_report(payload, prefix="universe_top_research")
    payload["report_paths"] = paths
    return payload


def _write_universe_report(payload: Dict[str, Any], *, prefix: str) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"{prefix}_{ts}.json"
    md_path = REPORTS / f"{prefix}_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md = [f"# {payload.get('title')}", "", f"Generated: {payload.get('generated_at')}", ""]
    if payload.get("strategy_matches"):
        md.append("## Strategy matches")
        for m in (payload.get("strategy_matches") or [])[:15]:
            md.append(f"- **{m.get('ticker')}**: {m.get('strategy_match_score')} ({m.get('strategy_confidence')})")
    elif payload.get("research_candidates") is not None:
        md.append("## Research candidates")
        for m in payload.get("research_candidates") or []:
            md.append(f"- {m.get('ticker')}: score {m.get('strategy_match_score')}")
    else:
        md.append(f"Scanned: {payload.get('tickers_scanned')} · OK: {payload.get('ok_count')}")
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
