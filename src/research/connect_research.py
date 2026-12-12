"""
Connect all research data sources and rebuild analyst desks + board export.

Run: python main.py connect-research --tickers PLTR AMD NVDA META TSLA
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

DEFAULT_TICKERS = ["PLTR", "AMD", "NVDA", "META", "TSLA"]

# Env keys → human label → unlocks which evidence categories
CONNECTION_SPEC: List[Dict[str, Any]] = [
    {
        "env": "FINNHUB_API_KEY",
        "label": "Finnhub",
        "unlocks": ["Earnings Date Context", "Earnings Reaction", "Finnhub EPS", "earnings calendar"],
        "required": True,
    },
    {
        "env": "NEWS_API_KEY",
        "label": "NewsAPI",
        "unlocks": ["News Catalyst (headlines)", "sentiment backup"],
        "required": False,
    },
    {
        "env": "POLYGON_API_KEY",
        "label": "Polygon.io",
        "unlocks": ["Second price source (fixes critical single-source: current_price)"],
        "required": False,
    },
    {
        "env": "MASSIVE_API_KEY",
        "label": "Massive (Polygon rebrand)",
        "unlocks": ["Live quotes backup to Polygon"],
        "required": False,
    },
    {
        "env": "ALPHA_VANTAGE_API_KEY",
        "label": "Alpha Vantage",
        "unlocks": ["Fundamentals depth", "data coverage score"],
        "required": False,
    },
    {
        "env": "SEC_EDGAR_USER_AGENT",
        "label": "SEC EDGAR User-Agent",
        "unlocks": ["SEC filings", "Guidance context from filings"],
        "required": False,
    },
    {
        "env": "NOTION_API_KEY",
        "label": "Notion",
        "unlocks": ["Research board sync only — not catalyst fields"],
        "required": False,
    },
]

QUARTR_PATH = ROOT / "logs" / "research" / "quartr_notes" / "quartr_notes_store.json"
TV_CACHE = ROOT / "data" / "cache" / "tv_equivalent"


def _env_set(name: str) -> bool:
    return bool((os.getenv(name) or "").strip())


def audit_connections() -> Dict[str, Any]:
    """Return connection checklist without exposing secret values."""
    items = []
    for spec in CONNECTION_SPEC:
        ok = _env_set(spec["env"])
        items.append(
            {
                "env": spec["env"],
                "label": spec["label"],
                "connected": ok,
                "required": spec.get("required", False),
                "unlocks": spec["unlocks"],
            }
        )

    quartr_rows = 0
    if QUARTR_PATH.exists():
        try:
            import json

            data = json.loads(QUARTR_PATH.read_text(encoding="utf-8"))
            quartr_rows = len(data.get("notes") or data) if isinstance(data, dict) else 0
        except Exception:
            quartr_rows = 0

    yahoo_ok = True  # no key required
    price_multi = _env_set("POLYGON_API_KEY") or _env_set("MASSIVE_API_KEY")

    gaps_if_missing = []
    if not _env_set("FINNHUB_API_KEY"):
        gaps_if_missing.extend(
            ["Earnings Date Context", "Earnings Reaction", "Finnhub earnings calendar"]
        )
    if not price_multi:
        gaps_if_missing.append("critical single-source: current_price (need Polygon or Massive)")
    if quartr_rows == 0:
        gaps_if_missing.append(
            "Guidance Quality uses TV-MIRROR1 estimates proxy (Quartr optional — run refresh-tv-equivalent-data)"
        )
    if not _env_set("NEWS_API_KEY") and not _env_set("FINNHUB_API_KEY"):
        gaps_if_missing.append("News Catalyst (need Finnhub news or NEWS_API_KEY + scan without --no-news)")

    ready = _env_set("FINNHUB_API_KEY") and yahoo_ok
    tv_cache_files = len(list(TV_CACHE.glob("*.json"))) if TV_CACHE.exists() else 0
    eh_cache = ROOT / "data" / "cache" / "earnings_history"
    eh_cache_files = len(list(eh_cache.glob("*.json"))) if eh_cache.exists() else 0
    if eh_cache_files == 0:
        gaps_if_missing.append(
            "Future earnings dates missing — run: python main.py refresh-earnings-history --tickers TICKER"
        )

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "yahoo_finance": {"connected": yahoo_ok, "unlocks": ["OHLCV", "primary price", "partial fundamentals"]},
        "price_multi_source": {"connected": price_multi, "unlocks": ["Price agreement / removes single-source warning"]},
        "tv_mirror1": {
            "connected": tv_cache_files > 0,
            "cache_files": tv_cache_files,
            "unlocks": [
                "TradingView-equivalent earnings calendar",
                "Analyst estimates / guidance proxy (replaces Quartr)",
                "Fundamentals parity panels on /research",
                "News + SEC catalyst context",
            ],
            "refresh_command": "python main.py refresh-tv-equivalent-data --tickers TICKER --safe",
            "policy": "No TradingView scraping — official APIs only (Finnhub, Alpha Vantage, Yahoo, SEC)",
        },
        "earnings_history_cache": {
            "connected": eh_cache_files > 0,
            "cache_files": eh_cache_files,
            "unlocks": [
                "Persistent quarterly earnings dates (past + future)",
                "Earnings runup backtests (EARNINGS-RUNUP1/2)",
                "Trade timing window (earnings-timing CLI)",
                "next_earnings_date on research board records",
            ],
            "refresh_command": "python main.py refresh-earnings-history --tickers TICKER",
            "timing_command": "python main.py earnings-timing --ticker TICKER",
        },
        "tradingview_webhooks": {
            "connected": True,
            "endpoint": "/webhook/tradingview",
            "unlocks": ["Alert observation lane (does not auto-promote trades)"],
        },
        "quartr_manual": {
            "connected": quartr_rows > 0,
            "note_count": quartr_rows,
            "optional": True,
            "unlocks": ["Transcript-level Guidance override when CSV imported"],
            "import_command": "python main.py import-quartr-notes path/to/quartr_notes.csv",
        },
        "api_keys": items,
        "research_ready_minimum": ready,
        "gaps_if_missing": gaps_if_missing,
        "tradingview_note": (
            "TradingView login/scraping is disabled. TV-MIRROR1 mirrors TV categories via "
            "Finnhub/Alpha Vantage/Yahoo/SEC — run refresh-tv-equivalent-data to connect."
        ),
    }


def rebuild_analyst_pipeline(records: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Re-run rank pipeline so catalyst/technical desks reflect enriched caches."""
    from src.data.datafill.enrichment_bridge import rebuild_analyst_pipeline as _rebuild

    return _rebuild(list(records))


def run_connect_research(
    tickers: Optional[Sequence[str]] = None,
    *,
    skip_news: bool = False,
    skip_scan: bool = False,
    fast: bool = True,
) -> Dict[str, Any]:
    """
    Full connect: datafill → scan (with news) → rank desks → export board → sync.
    """
    syms = [str(t).upper() for t in (tickers or DEFAULT_TICKERS) if str(t).strip()]
    audit = audit_connections()
    steps: List[Dict[str, Any]] = []

    def _record(name: str, status: str, **extra: Any) -> None:
        steps.append({"step": name, "status": status, **extra})

    # 1 — market context
    try:
        from src.data.datafill.refresh_market_context import refresh_market_context

        refresh_market_context(safe=True)
        _record("refresh-market-context", "ok")
    except Exception as exc:
        _record("refresh-market-context", "error", error=str(exc)[:160])

    # 2 — multi-source prices (needs Polygon/Massive for agreement)
    try:
        from src.data.datafill.refresh_prices import refresh_prices

        refresh_prices(syms, safe=True)
        _record("refresh-prices", "ok")
    except Exception as exc:
        _record("refresh-prices", "error", error=str(exc)[:160])

    # 3 — fundamentals
    try:
        from src.data.datafill.refresh_fundamentals import refresh_fundamentals

        refresh_fundamentals(syms, safe=True)
        _record("refresh-fundamentals", "ok")
    except Exception as exc:
        _record("refresh-fundamentals", "error", error=str(exc)[:160])

    # 4 — catalysts + news cache
    try:
        from src.data.datafill.refresh_catalysts import refresh_catalysts

        refresh_catalysts(syms, safe=True)
        _record("refresh-catalysts", "ok")
    except Exception as exc:
        _record("refresh-catalysts", "error", error=str(exc)[:160])

    # 4b — persistent earnings history (backtest + catalyst dates)
    try:
        from src.data.earnings_history import refresh_earnings_history

        eh = refresh_earnings_history(syms)
        _record("refresh-earnings-history", "ok", summary=eh.get("summary"))
    except Exception as exc:
        _record("refresh-earnings-history", "error", error=str(exc)[:160])

    # 5 — pattern backtests
    try:
        from src.data.datafill.refresh_pattern_backtests import refresh_pattern_backtests

        refresh_pattern_backtests(syms, safe=True)
        _record("refresh-pattern-backtests", "ok")
    except Exception as exc:
        _record("refresh-pattern-backtests", "error", error=str(exc)[:160])

    # 5b — SEC filings (before Earnings Intelligence so guidance/8-K context is available)
    try:
        from src.data.sec_edgar_provider import run_refresh_sec_filings

        sec = run_refresh_sec_filings(syms, safe=True)
        _record("refresh-sec-filings", "ok", summary=sec.get("summary"))
    except Exception as exc:
        _record("refresh-sec-filings", "error", error=str(exc)[:160])

    # 5c — TradingView-equivalent mirror (replaces Quartr for guidance/earnings)
    try:
        from src.data.tv_equivalent.run import refresh_tv_equivalent_data

        tv = refresh_tv_equivalent_data(syms, safe=True)
        _record("refresh-tv-equivalent-data", "ok", summary=tv.get("summary"))
    except Exception as exc:
        _record("refresh-tv-equivalent-data", "error", error=str(exc)[:160])

    # 5d — Earnings Intelligence (automated Quartr replacement)
    try:
        from src.earnings_intelligence.pipeline import refresh_earnings_intelligence

        ei = refresh_earnings_intelligence(syms, safe=True)
        _record("refresh-earnings-intelligence", "ok", summary=ei.get("summary"))
    except Exception as exc:
        _record("refresh-earnings-intelligence", "error", error=str(exc)[:160])

    # 6 — unified datafill (respect skip_news flag)
    try:
        from src.data.datafill.run import run_datafill

        run_datafill(syms, safe=True, fast=fast, skip_news=skip_news)
        _record("datafill-run", "ok", skip_news=skip_news)
    except Exception as exc:
        _record("datafill-run", "error", error=str(exc)[:160])

    scan_path: Optional[str] = None
    board_path: Optional[str] = None

    if not skip_scan:
        try:
            from src.app.opportunity_scan import scan_opportunity_universe

            result = scan_opportunity_universe(
                "custom",
                custom_tickers=syms,
                skip_news=skip_news,
                fast_mode=fast,
            )
            scan_path = str(result.get("watchlist_path") or "")
            _record("scan-universe", "ok", watchlist=scan_path, skip_news=skip_news)
        except Exception as exc:
            _record("scan-universe", "error", error=str(exc)[:160])

        try:
            from src.opportunity.research_board_export import export_research_board_from_latest_watchlist

            _, src, json_path = export_research_board_from_latest_watchlist()
            board_path = json_path
            _record("export-research-board", "ok", source=src, board=json_path)
        except Exception as exc:
            _record("export-research-board", "error", error=str(exc)[:160])

    try:
        from src.research.sync_research_board import sync_research_board

        sync = sync_research_board(syms, rebuild_risk_plans=True, rebuild_desks=True)
        if sync.get("status") == "ok":
            board_path = sync.get("board_path") or board_path
        _record("sync-board-enrichment", sync.get("status", "ok"), **{k: sync.get(k) for k in ("tickers_synced", "with_rr")})
    except Exception as exc:
        _record("sync-board-enrichment", "error", error=str(exc)[:160])

    # Post-connect evidence sample
    sample_gaps: Dict[str, List[str]] = {}
    try:
        from src.app.research_dashboard import load_latest_research_records
        from src.opportunity.evidence_completeness_gate import evaluate_evidence_completeness

        records, _, _ = load_latest_research_records()
        for rec in records:
            sym = str(rec.get("ticker") or "").upper()
            if sym not in syms:
                continue
            ev = evaluate_evidence_completeness(rec)
            cat = (rec.get("analyst_reports") or {}).get("catalyst_quartr") or {}
            sample_gaps[sym] = {
                "evidence_issues": ev.get("evidence_issues") or [],
                "missing_catalyst_inputs": cat.get("missing_catalyst_inputs") or [],
                "data_coverage_label": ev.get("data_coverage_label"),
                "critical_single_source_fields": ev.get("critical_single_source_fields") or [],
                "next_earnings_date": rec.get("next_earnings_date"),
                "earnings_timing_phase": rec.get("earnings_timing_phase"),
                "in_earnings_thesis_window": rec.get("in_earnings_thesis_window"),
                "earnings_history_backtest_ready": (rec.get("datafill_enrichment") or {}).get(
                    "earnings_history_backtest_ready"
                ),
            }
    except Exception:
        pass

    report = {
        "title": "Connect Research Pipeline",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": syms,
        "connections": audit,
        "steps": steps,
        "watchlist_path": scan_path,
        "board_path": board_path,
        "post_connect_gaps": sample_gaps,
        "next_manual": _manual_next_steps(audit, skip_news),
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_out = REPORTS / f"connect_research_{ts}.json"
    md_out = REPORTS / f"connect_research_{ts}.md"
    import json

    json_out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    latest = REPORTS / "connect_research_latest.json"
    latest.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    md_out.write_text(_format_connect_markdown(report), encoding="utf-8")
    report["report_paths"] = {"json": str(json_out), "markdown": str(md_out), "latest": str(latest)}
    return report


def _manual_next_steps(audit: Dict[str, Any], skip_news: bool) -> List[str]:
    steps = []
    if not audit.get("research_ready_minimum"):
        steps.append("Add FINNHUB_API_KEY to .env (copy from .env.example) — required for earnings context.")
    if not audit.get("price_multi_source", {}).get("connected"):
        steps.append("Add POLYGON_API_KEY or MASSIVE_API_KEY to .env for multi-source price agreement.")
    if not audit.get("quartr_manual", {}).get("connected"):
        tv = audit.get("tv_mirror1") or {}
        if not tv.get("connected"):
            steps.append(
                "Run TV-MIRROR1 (Quartr substitute): "
                "python main.py refresh-tv-equivalent-data --tickers PLTR AMD NVDA META TSLA --safe"
            )
        else:
            steps.append(
                "Quartr optional — TV-MIRROR1 connected. "
                "Import Quartr CSV only if you want transcript-level override."
            )
    if skip_news:
        steps.append("Re-run without --skip-news: python main.py connect-research --tickers ...")
    else:
        steps.append("Open http://localhost:8000/research after: python main.py server")
    return steps


def _format_connect_markdown(report: Dict[str, Any]) -> str:
    lines = [
        "# Connect Research Pipeline",
        "",
        f"Generated: {report.get('generated_at')}",
        f"Tickers: {', '.join(report.get('tickers') or [])}",
        "",
        "## Connection checklist",
        "",
    ]
    conn = report.get("connections") or {}
    for item in conn.get("api_keys") or []:
        mark = "✅" if item.get("connected") else "❌"
        req = " (required)" if item.get("required") else ""
        lines.append(f"- {mark} **{item.get('label')}** `{item.get('env')}`{req}")
        for u in item.get("unlocks") or []:
            lines.append(f"  - {u}")
    q = conn.get("quartr_manual") or {}
    lines.append(
        f"- {'✅' if q.get('connected') else '⭕'} **Quartr manual notes (optional)** ({q.get('note_count', 0)} rows)"
    )
    tv = conn.get("tv_mirror1") or {}
    lines.append(
        f"- {'✅' if tv.get('connected') else '❌'} **TV-MIRROR1 (TradingView-equivalent)** "
        f"({tv.get('cache_files', 0)} cache files)"
    )
    wh = conn.get("tradingview_webhooks") or {}
    lines.append(f"- ✅ **TradingView webhooks** `{wh.get('endpoint', '/webhook/tradingview')}` (alerts only)")
    lines.append(f"- {'✅' if conn.get('price_multi_source', {}).get('connected') else '❌'} **Multi-source price**")
    if conn.get("gaps_if_missing"):
        lines.append("")
        lines.append("### Still missing until connected")
        for g in conn["gaps_if_missing"]:
            lines.append(f"- {g}")
    lines.append("")
    lines.append("## Pipeline steps")
    for s in report.get("steps") or []:
        lines.append(f"- {s.get('step')}: **{s.get('status')}**")
    lines.append("")
    lines.append("## Post-connect evidence gaps (per ticker)")
    for sym, gaps in (report.get("post_connect_gaps") or {}).items():
        lines.append(f"### {sym}")
        for k, v in gaps.items():
            lines.append(f"- {k}: {v}")
    lines.append("")
    lines.append("## Next manual steps")
    for step in report.get("next_manual") or []:
        lines.append(f"- {step}")
    return "\n".join(lines)
