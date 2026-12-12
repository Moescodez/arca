"""
EXEC1B — Controlled research pipeline runner (research-only, no auto live Notion sync).
"""

from __future__ import annotations

import sys
from typing import Any, Dict, List, Optional

DEFAULT_TICKERS = ["AMD", "NVDA", "PLTR", "UNH", "COIN", "TSLA"]

_FORBIDDEN_OUTPUT = ("buy now", "sell now", "take trade", "trade now", "auto trade")


def _parse_tickers(argv: List[str]) -> List[str]:
    if "--tickers" in argv:
        idx = argv.index("--tickers")
        tickers: List[str] = []
        for arg in argv[idx + 1 :]:
            if arg.startswith("-"):
                break
            if arg.strip():
                tickers.append(arg.upper())
        if tickers:
            return tickers
    return list(DEFAULT_TICKERS)


def _assert_research_language(text: str) -> None:
    lower = (text or "").lower()
    for token in _FORBIDDEN_OUTPUT:
        if token in lower:
            raise ValueError(f"Pipeline output must stay research-only — found '{token}'")


def run_research_pipeline(argv: Optional[List[str]] = None) -> Dict[str, Any]:
    argv = argv or sys.argv
    tickers = _parse_tickers(argv)
    fast = "--fast" in argv
    no_news = "--no-news" in argv or fast
    dry_run = "--dry-run" in argv
    sync_notion = "--sync-notion" in argv

    result: Dict[str, Any] = {
        "tickers": tickers,
        "fast": fast,
        "no_news": no_news,
        "dry_run": dry_run,
        "notion_live_sync": sync_notion and not dry_run,
        "steps": [],
        "scan_status": "pending",
        "export_status": "pending",
        "audit_status": "pending",
        "research_session_path": None,
        "notion_sync_status": "skipped",
        "next_manual_steps": [],
        "pipeline_status": "FAIL",
    }

    def _record_step(name: str, status: str, **extra):
        entry = {"step": name, "status": status, **extra}
        result["steps"].append(entry)
        return status == "ok"

    # 1. system-check --quick
    try:
        from src.app.system_health import run_system_check as _health

        health = _health(
            live_data_probe=False,
            live_scan_smoke=False,
            run_unit_tests=False,
            quick=True,
        )
        ok = health.get("overall_status") == "PASS"
        _record_step("system-check", "ok" if ok else "warn", overall=health.get("overall_status"))
    except Exception as exc:
        _record_step("system-check", "error", error=str(exc))

    # 2. scan-universe custom
    try:
        from src.app.opportunity_scan import scan_opportunity_universe

        scan_result = scan_opportunity_universe(
            "custom",
            custom_tickers=tickers,
            verbose_console=False,
            skip_news=no_news,
            fast_mode=fast,
        )
        scan_error = (scan_result or {}).get("error") if isinstance(scan_result, dict) else None
        scan_ok = not scan_error
        result["scan_status"] = "PASS" if scan_ok else "FAIL"
        _record_step("scan-universe", "ok" if scan_ok else "error", tickers=tickers)
        if not scan_ok:
            result["pipeline_status"] = "FAIL"
            result["next_manual_steps"] = [
                "Fix scan failure — check system-check and data sources.",
                "Re-run: python3 main.py scan-universe custom --tickers "
                + " ".join(tickers)
                + (" --fast" if fast else ""),
            ]
            return result
    except Exception as exc:
        result["scan_status"] = "FAIL"
        _record_step("scan-universe", "error", error=str(exc))
        result["pipeline_status"] = "FAIL"
        result["next_manual_steps"] = [f"Scan failed: {exc}"]
        return result

    # 3. export-research-board --latest (direct — no sys.exit from CLI)
    try:
        from src.opportunity.research_board_export import export_research_board_from_latest_watchlist

        csv_path, source, json_path = export_research_board_from_latest_watchlist()
        result["research_board_csv"] = str(csv_path)
        result["research_board_json"] = str(json_path)
        result["watchlist_source"] = str(source)
        result["export_status"] = "PASS"
        _record_step("export-research-board", "ok")
    except Exception as exc:
        result["export_status"] = "FAIL"
        _record_step("export-research-board", "error", error=str(exc))
        result["pipeline_status"] = "FAIL"
        result["next_manual_steps"] = [f"Export failed: {exc}"]
        return result

    # 4. analyst-audit --latest
    try:
        from src.analyst import analyst_execution_audit as _audit_mod

        md_path, json_path, audit = _audit_mod.write_analyst_execution_audit()
        result["analyst_audit_md"] = md_path
        result["analyst_audit_json"] = json_path
        result["audit_status"] = audit.analyst_pipeline_status
        _record_step("analyst-audit", "ok", audit_status=audit.analyst_pipeline_status)
    except Exception as exc:
        result["audit_status"] = "FAIL"
        _record_step("analyst-audit", "error", error=str(exc))

    # 5. research-session --latest
    try:
        from src.app.research_session import write_research_session_report

        md_path, json_path, payload = write_research_session_report()
        if payload.get("error"):
            raise RuntimeError(payload["error"])
        result["research_session_path"] = str(md_path)
        _record_step("research-session", "ok")
    except Exception as exc:
        _record_step("research-session", "error", error=str(exc))

    # 6. optional Notion sync
    if sync_notion or dry_run:
        try:
            from src.integrations.notion_research_board_sync import (
                NotionSyncConfigError,
                find_latest_research_board_csv,
                format_sync_console,
                sync_research_board_csv,
            )
            from src.integrations.notion_sync_status import write_notion_sync_log

            csv = find_latest_research_board_csv()
            if csv:
                sync_result = sync_research_board_csv(
                    csv,
                    dry_run=dry_run or not sync_notion,
                    dedupe_ticker=True,
                )
                write_notion_sync_log(sync_result.to_dict())
                result["notion_sync_status"] = "dry_run" if (dry_run or not sync_notion) else (
                    "PASS" if not sync_result.failed else "FAIL"
                )
                result["notion_sync_console"] = format_sync_console(sync_result)
                _record_step(
                    "sync-research-board",
                    "ok" if sync_result.failed == 0 else "warn",
                    dry_run=dry_run or not sync_notion,
                )
            else:
                result["notion_sync_status"] = "skipped"
        except NotionSyncConfigError as exc:
            result["notion_sync_status"] = f"skipped ({exc})"
            _record_step("sync-research-board", "skipped", reason=str(exc))
        except Exception as exc:
            result["notion_sync_status"] = "FAIL"
            _record_step("sync-research-board", "error", error=str(exc))

        if sync_notion and not dry_run:
            try:
                from src.integrations.notion_ticker_research_pages import (
                    format_ticker_pages_console,
                    sync_ticker_research_pages,
                )

                dossier_result = sync_ticker_research_pages(dry_run=False, limit=None)
                result["notion_dossier_sync"] = dossier_result.to_dict()
                result["notion_dossier_console"] = format_ticker_pages_console(dossier_result)
                _record_step(
                    "sync-ticker-research-pages",
                    "ok" if all(not r.errors for r in dossier_result.results) else "warn",
                    total=dossier_result.total,
                )
            except Exception as exc:
                _record_step("sync-ticker-research-pages", "error", error=str(exc))

    audit_status = result.get("audit_status")
    export_status = result.get("export_status")
    if audit_status == "FAIL" or export_status == "FAIL":
        result["pipeline_status"] = "FAIL"
    elif audit_status == "WARNING":
        result["pipeline_status"] = "WARNING"
    else:
        result["pipeline_status"] = "PASS"

    result["next_manual_steps"] = [
        "Review research session report and analyst audit warnings.",
        "Run deep-dive on high-priority tickers if manual review priority is High.",
        "Import Quartr notes if catalyst desk shows missing inputs.",
        "Optional: python3 main.py sync-ticker-research-pages --latest --dry-run",
    ]
    if sync_notion and not dry_run:
        result["next_manual_steps"].insert(
            0,
            "Verify Notion dashboard rows show ticker title and dossier handle links.",
        )
    if not sync_notion:
        result["next_manual_steps"].append(
            "Notion live sync skipped — add --sync-notion when ready."
        )

    return result


def format_pipeline_console(result: Dict[str, Any]) -> str:
    lines = [
        "",
        "RESEARCH PIPELINE",
        "=" * 50,
        f"Tickers: {', '.join(result.get('tickers') or [])}",
        f"Pipeline status: {result.get('pipeline_status')}",
        f"Scan: {result.get('scan_status')}",
        f"Export: {result.get('export_status')}",
        f"Analyst audit: {result.get('audit_status')}",
        "",
        "Steps:",
    ]
    for step in result.get("steps") or []:
        mark = "✅" if step.get("status") == "ok" else ("⚠️" if step.get("status") == "warn" else "❌")
        lines.append(f"  {mark} {step.get('step')}")

    if result.get("research_board_csv"):
        lines.append(f"\n  Research Board CSV: {result['research_board_csv']}")
    if result.get("analyst_audit_md"):
        lines.append(f"  Analyst audit: {result['analyst_audit_md']}")
    if result.get("research_session_path"):
        lines.append(f"  Research session: {result['research_session_path']}")
    lines.append(f"  Notion sync: {result.get('notion_sync_status')}")

    lines.append("\nNext manual review:")
    for item in result.get("next_manual_steps") or []:
        lines.append(f"  · {item}")

    text = "\n".join(lines)
    _assert_research_language(text)
    return text
