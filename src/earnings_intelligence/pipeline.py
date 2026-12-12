"""Earnings Intelligence batch pipeline."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from configs.earnings_intelligence import EARNINGS_INTEL_CACHE_DIR
from src.data.datafill.report_utils import write_report
from src.earnings_intelligence.engine import build_earnings_document


def refresh_earnings_intelligence(tickers: Sequence[str], *, safe: bool = True) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    for raw in tickers:
        sym = str(raw).upper().strip()
        if not sym:
            continue
        try:
            doc = build_earnings_document(sym, use_cache=False)
            rows.append(
                {
                    "ticker": sym,
                    "status": "ok" if doc.available else "empty",
                    "confidence": doc.confidence,
                    "transcript_confidence": doc.transcript_confidence,
                    "sources": doc.sources_used,
                    "quarter": doc.quarter,
                    "earnings_date": doc.earnings_date,
                }
            )
        except Exception as exc:
            rows.append({"ticker": sym, "status": "ERROR", "error": str(exc)[:120]})
    ok = sum(1 for r in rows if r.get("status") == "ok")
    return {
        "title": "Earnings Intelligence Refresh",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "safe_mode": safe,
        "tickers": rows,
        "summary": f"{ok}/{len(rows)} tickers with earnings documents in {EARNINGS_INTEL_CACHE_DIR}",
        "research_only": True,
    }


def run_earnings_intelligence_pipeline(
    tickers: Sequence[str],
    *,
    safe: bool = True,
    rebuild_desks: bool = False,
) -> Dict[str, Any]:
    steps: List[Dict[str, Any]] = []

    def _step(name: str, fn):
        try:
            result = fn()
            steps.append({"step": name, "status": "ok", "detail": str(result.get("summary", result))[:200]})
            return result
        except Exception as exc:
            steps.append({"step": name, "status": "ERROR", "detail": str(exc)[:200]})
            return None

    refresh = _step("refresh-earnings-intelligence", lambda: refresh_earnings_intelligence(tickers, safe=safe))

    _step(
        "refresh-earnings-history",
        lambda: __import__("src.data.earnings_history", fromlist=["refresh_earnings_history"]).refresh_earnings_history(
            list(tickers), force=False
        ),
    )

    if safe:
        _step(
            "refresh-sec-filings",
            lambda: __import__(
                "src.data.sec_edgar_provider", fromlist=["run_refresh_sec_filings"]
            ).run_refresh_sec_filings(list(tickers), safe=True),
        )

    if rebuild_desks:
        try:
            from src.research.sync_research_board import sync_research_board

            sync = sync_research_board(list(tickers), rebuild_risk_plans=False, rebuild_desks=True)
            steps.append({"step": "sync-board-rebuild-desks", "status": sync.get("status", "ok")})
        except Exception as exc:
            steps.append({"step": "sync-board-rebuild-desks", "status": "ERROR", "detail": str(exc)[:160]})

    payload = {
        "title": "Earnings Intelligence Pipeline (Quartr Replacement)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": [str(t).upper() for t in tickers],
        "steps": steps,
        "refresh_summary": refresh.get("summary") if isinstance(refresh, dict) else None,
        "research_only": True,
    }
    md = [
        f"# {payload['title']}",
        "",
        f"Generated: {payload['generated_at']}",
        "",
        "## Steps",
    ]
    for s in steps:
        md.append(f"- {s.get('step')}: **{s.get('status')}** — {s.get('detail', '')[:120]}")
    paths = write_report("earnings_intelligence_run", payload, md_lines=md)
    payload["report_paths"] = paths
    return payload
