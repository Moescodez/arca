"""TERMINAL-4 — confluence reports and universe scans."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.confluence_engine import evaluate_confluence
from src.research.ticker_data import load_universes_config, resolve_universe_tickers

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
UNIVERSE_DATA = ROOT / "data" / "universes"


def confluence_report(tickers: List[str], *, persist_artifacts: bool = True) -> Dict[str, Any]:
    rows = []
    for sym in tickers:
        try:
            c = evaluate_confluence(sym, persist=persist_artifacts)
            sq = c.get("setup_quality") or {}
            rows.append(
                {
                    "ticker": sym.upper(),
                    "confluence_score": c.get("confluence_score"),
                    "confluence_label": c.get("confluence_label"),
                    "setup_quality_label": sq.get("setup_quality_label"),
                    "strategy_match_score": c.get("strategy_match_score"),
                    "options_research_label": c.get("options_research_label"),
                    "earnings_options_status": (c.get("earnings_options") or {}).get("earnings_options_status"),
                    "top_blocker": (c.get("blockers") or [None])[0],
                    "next_action": c.get("next_research_action"),
                    "manual_review_required": c.get("manual_review_required"),
                }
            )
        except Exception as exc:
            rows.append({"ticker": sym.upper(), "error": str(exc)[:120]})
    payload = {
        "title": "Confluence Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": rows,
        "research_only": True,
    }
    paths = _write(payload, "confluence_report")
    payload["report_paths"] = paths
    return payload


def confluence_scan(universe_key: str, *, safe: bool = True) -> Dict[str, Any]:
    tickers = resolve_universe_tickers(universe_key)
    cfg = load_universes_config()
    batch_cfg = cfg.get("batching") or {}
    if safe:
        tickers = tickers[: int(batch_cfg.get("max_tickers_per_safe_scan") or 25)]
    batch_size = int(batch_cfg.get("default_batch_size") or 5)
    delay = float(batch_cfg.get("delay_seconds_between_batches") or 1.5)

    results: List[Dict[str, Any]] = []
    total = len(tickers)
    for i, sym in enumerate(tickers):
        try:
            c = evaluate_confluence(sym, persist=True)
            sq = c.get("setup_quality") or {}
            results.append(
                {
                    "ticker": sym,
                    "confluence_score": c.get("confluence_score"),
                    "confluence_label": c.get("confluence_label"),
                    "setup_quality_label": sq.get("setup_quality_label"),
                    "progress": f"{i+1}/{total}",
                }
            )
        except Exception as exc:
            results.append({"ticker": sym, "status": "error", "error": str(exc)[:120], "progress": f"{i+1}/{total}"})
        if (i + 1) % batch_size == 0 or i + 1 == total:
            _save_partial(universe_key, results, f"{i+1}/{total}")
        if safe and (i + 1) % batch_size == 0 and i + 1 < total:
            time.sleep(delay)

    payload = {
        "title": f"Confluence Scan — {universe_key}",
        "universe": universe_key,
        "safe_mode": safe,
        "tickers_scanned": len(results),
        "progress": f"{len(results)}/{total}",
        "results": results,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "research_only": True,
    }
    paths = _write(payload, "confluence_scan")
    payload["report_paths"] = paths
    return payload


def confluence_top(universe_key: str, *, top: int = 10, safe: bool = True) -> Dict[str, Any]:
    scan = confluence_scan(universe_key, safe=safe)
    ranked = sorted(
        [r for r in scan.get("results") or [] if r.get("confluence_score") is not None],
        key=lambda x: -float(x.get("confluence_score") or 0),
    )
    high = [r for r in ranked if r.get("confluence_label") == "HIGH_CONFLUENCE_RESEARCH"]
    moderate = [r for r in ranked if r.get("confluence_label") == "MODERATE_CONFLUENCE_RESEARCH"]
    blocked = [r for r in scan.get("results") or [] if r.get("confluence_label") == "BLOCKED_CONFLUENCE"]
    payload = {
        **scan,
        "title": f"Confluence Top — {universe_key}",
        "highest_confluence_candidates": high[:top],
        "confluence_watchlist": moderate[:top],
        "confluence_blocked": blocked[:top],
    }
    paths = _write(payload, "confluence_top")
    payload["report_paths"] = paths
    return payload


def earnings_options_confluence_report(tickers: List[str]) -> Dict[str, Any]:
    from src.app.ticker_terminal import load_ticker_record
    from src.research.earnings_options_confluence import evaluate_earnings_options_confluence
    from src.research.ticker_data import load_artifact

    rows = []
    for sym in tickers:
        rec = load_ticker_record(sym) or {"ticker": sym.upper()}
        om = load_artifact(sym, "options_strategy_match.json") or {}
        orc = load_artifact(sym, "options_research.json") or {}
        row = evaluate_earnings_options_confluence(rec, options_match=om, options_research=orc)
        rows.append(row)
    return {
        "title": "Earnings + Options Confluence",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": rows,
        "research_only": True,
    }


def setup_quality_report(tickers: List[str]) -> Dict[str, Any]:
    rows = []
    for sym in tickers:
        c = evaluate_confluence(sym, persist=False)
        sq = c.get("setup_quality") or {}
        rows.append({"ticker": sym.upper(), **sq})
    return {
        "title": "Setup Quality Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": rows,
        "research_only": True,
    }


def _write(payload: Dict[str, Any], prefix: str) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"{prefix}_{ts}.json"
    md_path = REPORTS / f"{prefix}_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [f"# {payload.get('title')}", ""]
    for key in ("tickers", "results", "highest_confluence_candidates"):
        for row in payload.get(key) or []:
            if row.get("confluence_score") is not None:
                lines.append(f"- **{row.get('ticker')}**: {row.get('confluence_score')} ({row.get('confluence_label')})")
            elif row.get("ticker"):
                lines.append(f"- **{row.get('ticker')}**: {row.get('earnings_options_status') or row.get('setup_quality_label')}")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def _save_partial(universe_key: str, results: List[Dict[str, Any]], progress: str) -> None:
    UNIVERSE_DATA.mkdir(parents=True, exist_ok=True)
    path = UNIVERSE_DATA / f"partial_confluence_{universe_key}.json"
    path.write_text(
        json.dumps({"universe": universe_key, "progress": progress, "results": results, "updated_at": datetime.now(timezone.utc).isoformat()}, indent=2),
        encoding="utf-8",
    )
