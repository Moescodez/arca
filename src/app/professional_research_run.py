"""
PD1H — Professional research run (backtest-first, research-only).
"""

from __future__ import annotations

import sys
from typing import Any, Dict, List, Optional

DEFAULT_TICKERS = ["AMD", "NVDA", "PLTR", "UNH", "COIN", "TSLA"]
_FORBIDDEN = ("buy now", "sell now", "trade now", "take trade")


def _parse_tickers(argv: List[str]) -> List[str]:
    if "--tickers" in argv:
        idx = argv.index("--tickers")
        tickers = []
        for arg in argv[idx + 1 :]:
            if arg.startswith("-"):
                break
            if arg.strip():
                tickers.append(arg.upper())
        if tickers:
            return tickers
    return list(DEFAULT_TICKERS)


def _parse_top_n(argv: List[str]) -> int:
    if "--top" in argv:
        idx = argv.index("--top")
        if idx + 1 < len(argv):
            try:
                return max(1, int(argv[idx + 1]))
            except ValueError:
                pass
    return 5


def run_professional_research_run(argv: Optional[List[str]] = None) -> Dict[str, Any]:
    argv = argv or sys.argv
    tickers = _parse_tickers(argv)
    fast = "--fast" in argv
    no_news = "--no-news" in argv or fast
    dry_run = "--dry-run" in argv
    sync_notion = "--sync-notion" in argv
    top_n = _parse_top_n(argv)

    result: Dict[str, Any] = {
        "tickers": tickers,
        "fast": fast,
        "top_n": top_n,
        "dry_run": dry_run,
        "notion_live_sync": sync_notion and not dry_run,
        "steps": [],
        "pipeline_status": "FAIL",
        "report_paths": {},
    }

    def _step(name: str, status: str, **extra) -> bool:
        result["steps"].append({"step": name, "status": status, **extra})
        return status == "ok"

    # 1. system-check --quick
    try:
        from src.app.system_health import run_system_check

        health = run_system_check(quick=True, live_data_probe=False, live_scan_smoke=False, run_unit_tests=False)
        if not _step("system-check", "ok" if health.get("overall_status") == "PASS" else "warn"):
            pass
    except Exception as exc:
        _step("system-check", "error", error=str(exc))

    # 2. source-health-check (non-blocking)
    try:
        from src.data.source_health_check import run_source_health_check, write_source_health_check

        health = run_source_health_check()
        paths = write_source_health_check(health)
        result["report_paths"]["source_health"] = paths.get("markdown")
        _step("source-health-check", "ok" if health.get("overall_status") != "NOT_CONFIGURED" else "warn")
    except Exception as exc:
        _step("source-health-check", "warn", error=str(exc))

    # 3. scan-universe custom
    try:
        from src.app.opportunity_scan import scan_opportunity_universe

        scan_opportunity_universe(
            "custom",
            custom_tickers=tickers,
            skip_news=no_news,
            fast_mode=fast,
        )
        _step("scan", "ok")
        result["scan_status"] = "ok"
    except Exception as exc:
        _step("scan", "error", error=str(exc))
        result["scan_status"] = "error"
        result["pipeline_status"] = "FAIL"
        return result

    # 4. export-research-board
    try:
        from src.opportunity.research_board_export import export_research_board_from_latest_watchlist

        csv_path, source, json_path = export_research_board_from_latest_watchlist()
        result["report_paths"]["research_board_csv"] = str(csv_path)
        result["report_paths"]["research_board_json"] = str(json_path)
        _step("export", "ok", source=str(source))
        result["export_status"] = "ok"
    except Exception as exc:
        _step("export", "error", error=str(exc))
        result["export_status"] = "error"
        result["pipeline_status"] = "FAIL"
        return result

    # 4b. DATAEDGE1 checks (non-blocking)
    try:
        from src.data.data_coverage_audit import run_data_coverage_audit, write_data_coverage_audit

        cov = run_data_coverage_audit(latest=True, top=10)
        paths = write_data_coverage_audit(cov)
        result["report_paths"]["data_coverage_audit"] = paths.get("markdown")
        _step("data-coverage-audit", "ok")
    except Exception as exc:
        _step("data-coverage-audit", "warn", error=str(exc))

    try:
        from src.data.fetch_gap_planner import run_fetch_gap_plan, write_fetch_gap_plan

        gap = run_fetch_gap_plan(latest=True, top=10)
        paths = write_fetch_gap_plan(gap)
        result["report_paths"]["fetch_gap_plan"] = paths.get("markdown")
        _step("fetch-gap-plan", "ok")
    except Exception as exc:
        _step("fetch-gap-plan", "warn", error=str(exc))

    try:
        from src.data.data_edge_verification import run_verify_data_edge

        edge = run_verify_data_edge(latest=True)
        result["report_paths"]["data_edge_verification"] = (edge.get("report_paths") or {}).get("markdown")
        _step("verify-data-edge", "ok" if edge.get("DATA_EDGE_VERIFIED") != "NO" else "warn")
    except Exception as exc:
        _step("verify-data-edge", "warn", error=str(exc))

    # 5. analyst-audit
    try:
        from src.analyst.analyst_execution_audit import write_analyst_execution_audit

        md_path, json_path, audit = write_analyst_execution_audit()
        result["report_paths"]["analyst_audit_md"] = md_path
        result["report_paths"]["analyst_audit_json"] = json_path
        result["audit_status"] = audit.analyst_pipeline_status
        if audit.analyst_pipeline_status == "FAIL":
            _step("analyst-audit", "fail", audit_status=audit.analyst_pipeline_status)
            result["pipeline_status"] = "FAIL"
            return result
        step_status = "warn" if audit.analyst_pipeline_status == "WARNING" else "ok"
        _step("analyst-audit", step_status, audit_status=audit.analyst_pipeline_status)
    except Exception as exc:
        _step("analyst-audit", "error", error=str(exc))
        result["pipeline_status"] = "FAIL"
        return result

    # 5. rank-top-candidates
    try:
        from src.opportunity.backtest_first_ranker import rank_top_candidates_from_latest

        ranking = rank_top_candidates_from_latest(top_n=top_n)
        result["ranking"] = ranking
        _step("rank-top-candidates", "ok", count=len(ranking.get("candidates") or []))
    except Exception as exc:
        _step("rank-top-candidates", "error", error=str(exc))

    # 6. top5-dashboard
    try:
        from src.pro_dashboard.top5_dashboard import write_top5_dashboard

        top5 = write_top5_dashboard(top_n=top_n)
        result["report_paths"]["top5_md"] = top5.get("md_path")
        result["report_paths"]["top5_json"] = top5.get("json_path")
        _step("top5-dashboard", "ok")
    except Exception as exc:
        _step("top5-dashboard", "error", error=str(exc))

    # 7. market-summary
    try:
        from src.pro_dashboard.market_summary import write_market_summary

        ms = write_market_summary(tickers=tickers + ["SPY", "QQQ"])
        result["report_paths"]["market_summary_md"] = ms.get("md_path")
        _step("market-summary", "ok")
    except Exception as exc:
        _step("market-summary", "error", error=str(exc))

    # 8. build-research-dossiers
    try:
        from src.pro_dashboard.research_dossiers import build_research_dossiers_from_latest

        dossiers = build_research_dossiers_from_latest(dry_run=dry_run, limit=None)
        _step("build-research-dossiers", "ok", total=dossiers.get("total"))
    except Exception as exc:
        _step("build-research-dossiers", "error", error=str(exc))

    # 9. sync-research-board dry-run by default
    try:
        from src.integrations.notion_research_board_sync import (
            find_latest_research_board_csv,
            sync_research_board_csv,
        )

        csv = find_latest_research_board_csv()
        if csv:
            sync_result = sync_research_board_csv(
                csv,
                dry_run=not sync_notion or dry_run,
                dedupe_ticker=True,
                limit=3 if dry_run else None,
            )
            result["notion_row_sync"] = sync_result.to_dict()
            _step(
                "sync-research-board",
                "ok",
                dry_run=sync_result.dry_run,
                created=sync_result.created,
            )
    except Exception as exc:
        _step("sync-research-board", "error", error=str(exc))

    # 10-11. optional Notion top5 + dossiers
    if sync_notion and not dry_run:
        try:
            from src.integrations.notion_top5_dashboard import sync_top5_dashboard_to_notion
            from src.integrations.notion_ticker_research_pages import sync_ticker_research_pages

            top5_notion = sync_top5_dashboard_to_notion(dry_run=False, top_n=top_n)
            result["notion_top5_sync"] = top5_notion.to_dict()
            _step("sync-top5-dashboard", "ok" if not top5_notion.errors else "warn")

            dossier_notion = sync_ticker_research_pages(dry_run=False, limit=None)
            result["notion_dossier_sync"] = dossier_notion.to_dict()
            _step("sync-research-dossiers", "ok")
        except Exception as exc:
            _step("sync-notion-pages", "error", error=str(exc))
    else:
        try:
            from src.integrations.notion_top5_dashboard import sync_top5_dashboard_to_notion
            from src.integrations.notion_ticker_research_pages import sync_ticker_research_pages

            sync_top5_dashboard_to_notion(dry_run=True, top_n=top_n)
            sync_ticker_research_pages(dry_run=True, limit=1)
            _step("sync-notion-dry-run", "ok")
        except Exception as exc:
            _step("sync-notion-dry-run", "warn", error=str(exc))

    audit_status = result.get("audit_status")
    if audit_status == "WARNING":
        result["pipeline_status"] = "WARNING"
    else:
        result["pipeline_status"] = "PASS"
    result["next_manual_steps"] = [
        "Review Top 5 report — confirm backtest evidence and manual contract checklist.",
        "Run sync-ticker-research-pages --latest when ready for live dossier pages.",
        "Import Quartr notes CSV if transcript-level catalyst detail needed.",
    ]
    return result


def format_professional_run_console(result: Dict[str, Any]) -> str:
    lines = [
        "",
        "PROFESSIONAL RESEARCH RUN",
        "=" * 50,
        f"Status: {result.get('pipeline_status')}",
        f"Scan: {result.get('scan_status', '—')} | Export: {result.get('export_status', '—')} | Audit: {result.get('audit_status', '—')}",
    ]
    for key, path in (result.get("report_paths") or {}).items():
        if path:
            lines.append(f"  {key}: {path}")
    for step in result.get("steps") or []:
        if step.get("status") not in ("ok",):
            err = step.get("error") or step.get("audit_status") or ""
            suffix = f" — {err}" if err else ""
            lines.append(f"  · {step.get('step')}: {step.get('status')}{suffix}")
    lines.append("")
    lines.append("Research only — not financial advice. No automatic execution.")
    return "\n".join(lines)
