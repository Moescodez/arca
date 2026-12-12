"""DATAFILL1 — unified data fill pipeline orchestrator."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.data.datafill.report_utils import write_report


DEFAULT_TICKERS = [
    "AMD", "NVDA", "PLTR", "UNH", "COIN", "TSLA", "META", "NEM",
    "MSFT", "AMZN", "GOOGL", "ORCL", "AVGO",
]

MARKET_ETFS = ["SPY", "QQQ", "SMH", "SOXX"]


def run_datafill(
    tickers: Optional[List[str]] = None,
    *,
    safe: bool = True,
    fast: bool = False,
    dry_run: bool = False,
    skip_options: bool = False,
    skip_sec: bool = False,
    skip_news: bool = False,
) -> Dict[str, Any]:
    """Run full DATAFILL1 enrichment pipeline."""
    symbols = [t.upper() for t in (tickers or DEFAULT_TICKERS)]
    steps: List[Dict[str, Any]] = []
    coverage_before = None
    coverage_after = None

    def _step(name: str, fn, *args, **kwargs):
        if dry_run:
            steps.append({"step": name, "status": "dry_run_skipped"})
            return None
        try:
            result = fn(*args, **kwargs)
            steps.append({"step": name, "status": "ok", "summary": (result or {}).get("summary")})
            return result
        except Exception as exc:
            steps.append({"step": name, "status": "error", "error": str(exc)[:160]})
            return None

    from src.data.source_health_check import run_source_health_check, write_source_health_check
    from src.data.data_coverage_audit import run_data_coverage_audit, write_data_coverage_audit
    from src.data.fetch_gap_planner import run_fetch_gap_plan, write_fetch_gap_plan
    from src.data.data_edge_verification import run_verify_data_edge

    coverage_before = run_data_coverage_audit(latest=True, top=len(symbols))
    health = _step("source-health-check", run_source_health_check)
    if health and not dry_run:
        write_source_health_check(health)

    from src.data.datafill.refresh_prices import refresh_prices, write_price_corroboration_report
    from src.data.datafill.refresh_market_context import refresh_market_context, write_market_context_report
    from src.data.datafill.refresh_fundamentals import refresh_fundamentals, write_fundamentals_report
    from src.data.datafill.refresh_catalysts import refresh_catalysts, write_catalyst_report
    from src.data.datafill.refresh_options import refresh_options_data, write_options_report
    from src.data.datafill.refresh_pattern_backtests import refresh_pattern_backtests, write_pattern_backtest_report
    from src.data.sec_edgar_provider import run_refresh_sec_filings, write_sec_filings_report

    price_payload = _step("refresh-prices", refresh_prices, symbols, safe=safe)
    if price_payload:
        write_price_corroboration_report(price_payload)

    ctx_payload = _step("refresh-market-context", refresh_market_context, safe=safe)
    if ctx_payload:
        write_market_context_report(ctx_payload)

    if not dry_run and not fast:
        try:
            from src.app.cache_ohlcv_cmd import run_cache_ohlcv

            run_cache_ohlcv(tickers=list(dict.fromkeys(symbols + MARKET_ETFS)), period="2y")
            steps.append({"step": "cache-ohlcv", "status": "ok"})
        except Exception as exc:
            steps.append({"step": "cache-ohlcv", "status": "error", "error": str(exc)[:120]})

    fund_payload = _step("refresh-fundamentals", refresh_fundamentals, symbols, safe=safe)
    if fund_payload:
        write_fundamentals_report(fund_payload)

    if not skip_sec:
        sec_payload = _step("refresh-sec-filings", run_refresh_sec_filings, symbols, safe=safe)
        if sec_payload:
            write_sec_filings_report(sec_payload)

    from src.data.earnings_history import refresh_earnings_history

    eh_payload = _step("refresh-earnings-history", refresh_earnings_history, symbols)
    if eh_payload:
        steps[-1]["backtest_ready"] = sum(1 for r in (eh_payload.get("tickers") or []) if r.get("backtest_ready"))

    if not skip_news:
        cat_payload = _step("refresh-catalysts", refresh_catalysts, symbols, safe=safe)
        if cat_payload:
            write_catalyst_report(cat_payload)

    if not skip_options:
        opt_payload = _step("refresh-options-data", refresh_options_data, symbols, safe=safe)
        if opt_payload:
            write_options_report(opt_payload)

    pat_period = "3mo" if fast else "6mo"
    pat_payload = _step(
        "refresh-pattern-backtests",
        refresh_pattern_backtests,
        symbols,
        safe=safe,
        period=pat_period,
    )
    if pat_payload:
        write_pattern_backtest_report(pat_payload)

    if not dry_run:
        try:
            from src.data.multi_source_fetcher import refresh_multi_source_data_safe

            refresh_multi_source_data_safe(symbols[:10] if fast else symbols)
            steps.append({"step": "source-agreement-refresh", "status": "ok"})
        except Exception as exc:
            steps.append({"step": "source-agreement-refresh", "status": "error", "error": str(exc)[:120]})

        cov = run_data_coverage_audit(latest=True, top=len(symbols))
        coverage_after = cov
        write_data_coverage_audit(cov)
        gap = run_fetch_gap_plan(latest=True, top=len(symbols))
        write_fetch_gap_plan(gap)
        edge = run_verify_data_edge(latest=True)
        steps.append({"step": "verify-data-edge", "status": "ok", "verdict": edge.get("DATA_EDGE_VERIFIED")})

        try:
            from src.verification.evidence_report import run_evidence_report

            run_evidence_report(latest=True, top=5)
            steps.append({"step": "evidence-report", "status": "ok"})
        except Exception as exc:
            steps.append({"step": "evidence-report", "status": "error", "error": str(exc)[:120]})

        try:
            from src.pro_dashboard.top5_dashboard import write_top5_dashboard

            write_top5_dashboard()
            steps.append({"step": "top5-dashboard", "status": "ok"})
        except Exception as exc:
            steps.append({"step": "top5-dashboard", "status": "error", "error": str(exc)[:120]})

        try:
            from src.pro_dashboard.market_summary import write_market_summary

            write_market_summary(tickers=symbols[:5] + ["SPY", "QQQ"])
            steps.append({"step": "market-summary", "status": "ok"})
        except Exception as exc:
            steps.append({"step": "market-summary", "status": "error", "error": str(exc)[:120]})

    gap_before = len(coverage_before.get("tickers") or []) if coverage_before else 0
    gap_after = len(coverage_after.get("tickers") or []) if coverage_after else gap_before

    payload = {
        "title": "DATAFILL1 Run Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "branch": "cursor/datafill1-real-data-coverage",
        "tickers": symbols,
        "flags": {"safe": safe, "fast": fast, "dry_run": dry_run, "skip_options": skip_options, "skip_sec": skip_sec, "skip_news": skip_news},
        "steps": steps,
        "coverage_before_tickers": gap_before,
        "coverage_after_tickers": gap_after,
        "summary": f"DATAFILL1 completed {sum(1 for s in steps if s.get('status') == 'ok')} ok / {len(steps)} steps",
    }
    md = [
        f"# {payload['title']}",
        "",
        f"**Generated:** {payload['generated_at']}",
        f"**Tickers:** {', '.join(symbols)}",
        "",
        "## Steps",
    ]
    for s in steps:
        md.append(f"- {s.get('step')}: {s.get('status')} {s.get('summary') or s.get('error') or ''}")
    paths = write_report("datafill_run", payload, md_lines=md)
    payload["report_paths"] = paths
    return payload
