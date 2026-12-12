"""TERMINAL-3 — options universe scan (safe, batch-limited)."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.options_chain import run_options_research, _write_report
from src.research.ticker_data import load_universes_config, resolve_universe_tickers

ROOT = Path(__file__).resolve().parents[2]
UNIVERSE_DATA = ROOT / "data" / "universes"


def options_universe_scan(
    universe_key: str,
    *,
    min_dte: int = 90,
    max_dte: int = 180,
    safe: bool = True,
) -> Dict[str, Any]:
    tickers = resolve_universe_tickers(universe_key)
    cfg = load_universes_config()
    batch_cfg = cfg.get("batching") or {}
    max_safe = int(batch_cfg.get("max_tickers_per_safe_scan") or 25)
    if safe:
        tickers = tickers[:max_safe]
    batch_size = int(batch_cfg.get("default_batch_size") or 5)
    delay = float(batch_cfg.get("delay_seconds_between_batches") or 1.5)

    from src.app.ticker_terminal import load_ticker_record

    results: List[Dict[str, Any]] = []
    total = len(tickers)
    for i, sym in enumerate(tickers):
        try:
            rec = load_ticker_record(sym)
            research = run_options_research(sym, min_dte=min_dte, max_dte=max_dte, record=rec, persist=True)
            sm = research.get("strategy_match") or load_strategy(sym)
            results.append(
                {
                    "ticker": sym,
                    "status": research.get("status"),
                    "underlying_research_status": (rec or {}).get("research_classification"),
                    "strategy_label": sm.get("strategy_label"),
                    "match_score": sm.get("options_strategy_match_score"),
                    "best_dte": _best_dte(research),
                    "liquidity_status": _liq_status(research),
                    "blocker_reason": sm.get("blocker_reason"),
                    "manual_review_required": sm.get("manual_review_required", True),
                    "progress": f"{i+1}/{total}",
                }
            )
        except Exception as exc:
            results.append({"ticker": sym, "status": "error", "error": str(exc)[:120], "progress": f"{i+1}/{total}"})
        if safe and (i + 1) % batch_size == 0 and i + 1 < total:
            time.sleep(delay)
        _save_partial(universe_key, results, f"{i+1}/{total}")

    payload = {
        "title": f"Options Universe Scan — {universe_key}",
        "universe": universe_key,
        "safe_mode": safe,
        "min_dte": min_dte,
        "max_dte": max_dte,
        "tickers_scanned": len(results),
        "progress": f"{len(results)}/{total}",
        "results": results,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "research_only": True,
    }
    paths = _write_report(payload, "options_universe_scan")
    payload["report_paths"] = paths
    return payload


def options_top_research(universe_key: str, *, top: int = 10, min_dte: int = 90, max_dte: int = 180, safe: bool = True) -> Dict[str, Any]:
    scan = options_universe_scan(universe_key, min_dte=min_dte, max_dte=max_dte, safe=safe)
    ranked = sorted(
        [r for r in scan.get("results") or [] if r.get("match_score")],
        key=lambda x: -float(x.get("match_score") or 0),
    )
    candidates = [r for r in ranked if r.get("strategy_label") in ("STRONG_RESEARCH_MATCH", "MODERATE_RESEARCH_MATCH")]
    blocked = [r for r in scan.get("results") or [] if r.get("blocker_reason")]
    payload = {
        **scan,
        "title": f"Options Top Research — {universe_key}",
        "options_research_candidates": candidates[:top],
        "options_blocked": blocked[:top],
        "options_watchlist": [r for r in ranked if r.get("strategy_label") == "WEAK_RESEARCH_MATCH"][:top],
    }
    paths = _write_report(payload, "options_top_research")
    payload["report_paths"] = paths
    return payload


def load_strategy(sym: str) -> Dict[str, Any]:
    from src.research.ticker_data import load_artifact

    return load_artifact(sym, "options_strategy_match.json") or {}


def _best_dte(research: Dict[str, Any]) -> Optional[int]:
    best = research.get("best_research_contracts") or []
    if best:
        return best[0].get("days_to_expiration")
    return None


def _liq_status(research: Dict[str, Any]) -> str:
    ls = research.get("liquidity_summary") or {}
    if ls.get("high"):
        return "HIGH_LIQUIDITY"
    if ls.get("acceptable"):
        return "ACCEPTABLE_LIQUIDITY"
    return "INSUFFICIENT_DATA"


def _save_partial(universe_key: str, results: List[Dict[str, Any]], progress: str) -> None:
    UNIVERSE_DATA.mkdir(parents=True, exist_ok=True)
    path = UNIVERSE_DATA / f"partial_options_{universe_key}.json"
    path.write_text(
        json.dumps(
            {"universe": universe_key, "progress": progress, "results": results, "updated_at": datetime.now(timezone.utc).isoformat()},
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
