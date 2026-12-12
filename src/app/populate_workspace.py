"""
Phase 12 — one-click populate workspace orchestrator.

Chains existing research pipelines without weakening gates or inventing data.
Per-ticker failures are isolated — the batch continues.
"""

from __future__ import annotations

import json
import subprocess
import sys
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

DEFAULT_POPULATE_TICKERS = ["PLTR", "AMD", "NVDA", "META", "TSLA", "COIN", "UNH"]

_FORBIDDEN = ("buy now", "sell now", "take trade", "trade now", "auto trade")


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _assert_research_language(text: str) -> None:
    lower = (text or "").lower()
    for token in _FORBIDDEN:
        if token in lower:
            raise ValueError(f"Populate output must stay research-only — found '{token}'")


def resolve_populate_tickers(
    *,
    tickers: Optional[List[str]] = None,
    watchlist: bool = False,
    all_saved: bool = False,
) -> List[str]:
    from src.research.freshness import list_saved_tickers, resolve_freshness_tickers

    if tickers:
        return [t.upper() for t in tickers if t]
    if all_saved:
        saved = list_saved_tickers()
        if saved:
            return saved
    if watchlist:
        return resolve_freshness_tickers(watchlist=True)
    return list(DEFAULT_POPULATE_TICKERS)


def _step_result(name: str, status: str, **extra: Any) -> Dict[str, Any]:
    return {"step": name, "status": status, **extra}


def _run_ticker_step(
    sym: str,
    name: str,
    fn: Callable[[], Any],
    *,
    steps: List[Dict[str, Any]],
) -> bool:
    try:
        fn()
        steps.append(_step_result(name, "ok", ticker=sym))
        return True
    except Exception as exc:
        steps.append(_step_result(name, "warn", ticker=sym, error=str(exc)[:200]))
        return False


def populate_one_ticker(
    sym: str,
    *,
    safe: bool = True,
    fast: bool = True,
    skip_backtests: bool = False,
) -> Dict[str, Any]:
    """Refresh charts, patterns, AI evidence/thesis, board record for one ticker."""
    sym = sym.upper().strip()
    steps: List[Dict[str, Any]] = []
    warnings = 0

    def _chart():
        from src.research.chart_timeframe_loader import refresh_timeframes

        tfs = ["1D"] if fast else None
        refresh_timeframes(sym, timeframes=tfs or ["1D"], all_timeframes=not fast, safe=safe)

    def _patterns():
        from src.research.pattern_engine import scan_patterns

        scan_patterns(sym, timeframe="1D", all_timeframes=not fast, safe=safe)

    def _evidence():
        from src.ai.evidence_compiler import compile_evidence_packet, save_evidence_packet

        packet = compile_evidence_packet(sym)
        save_evidence_packet(sym, packet)

    def _thesis():
        from src.ai.pipeline import run_ai_thesis_refresh

        run_ai_thesis_refresh(sym, mode="rules-only")

    def _weekly():
        from src.app.ticker_terminal import load_ticker_record
        from src.research.weekly_expectancy import compute_weekly_expectancy

        rec = load_ticker_record(sym)
        if not rec:
            raise ValueError("no board record — run full-cycle first")
        rp = rec.get("risk_plan") or {}
        compute_weekly_expectancy(sym, rec, risk_plan=rp)

    def _board():
        from src.research.board_sync import ensure_ticker_board_record

        ensure_ticker_board_record(sym, refresh_if_missing=True)

    if not skip_backtests:
        def _backtests():
            from src.data.datafill.refresh_pattern_backtests import refresh_pattern_backtests

            refresh_pattern_backtests([sym], safe=safe)

        if not _run_ticker_step(sym, "refresh-pattern-backtests", _backtests, steps=steps):
            warnings += 1

    for name, fn in (
        ("chart-refresh", _chart),
        ("pattern-scan", _patterns),
        ("ai-evidence-packet", _evidence),
        ("ai-thesis-refresh", _thesis),
        ("weekly-expectancy", _weekly),
        ("board-record", _board),
    ):
        if not _run_ticker_step(sym, name, fn, steps=steps):
            warnings += 1

    status = "ok" if warnings == 0 else "warn"
    return {"ticker": sym, "status": status, "warnings": warnings, "steps": steps}


def run_populate_workspace(
    *,
    tickers: Optional[List[str]] = None,
    watchlist: bool = False,
    all_saved: bool = False,
    safe: bool = True,
    fast: bool = True,
    open_browser: bool = False,
    skip_backtests: bool = False,
    save_report: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    syms = resolve_populate_tickers(tickers=tickers, watchlist=watchlist, all_saved=all_saved)
    result: Dict[str, Any] = {
        "title": "Populate Workspace",
        "generated_at": _now_iso(),
        "tickers": syms,
        "flags": {
            "safe": safe,
            "fast": fast,
            "open_browser": open_browser,
            "skip_backtests": skip_backtests,
            "dry_run": dry_run,
        },
        "steps": [],
        "ticker_results": [],
        "pipeline_status": "POPULATE_FAILED",
        "research_only": True,
    }

    if dry_run:
        result["pipeline_status"] = "POPULATE_READY"
        result["steps"].append(_step_result("dry-run", "ok", ticker_count=len(syms)))
        if save_report:
            result["report_paths"] = write_populate_report(result)
        return result

    # Batch full-cycle-run (primary data pipeline)
    try:
        from src.app.full_cycle import run_full_cycle

        fc_argv = [
            "main.py",
            "full-cycle-run",
            "--tickers",
            *syms,
        ]
        if safe:
            fc_argv.append("--safe")
        if fast:
            fc_argv.append("--fast")
        fc = run_full_cycle(fc_argv)
        result["full_cycle_status"] = fc.get("pipeline_status")
        result["steps"].append(
            _step_result(
                "full-cycle-run",
                "ok" if fc.get("pipeline_status") in ("PASS", "WARNING") else "error",
                detail=fc.get("pipeline_status"),
            )
        )
    except Exception as exc:
        result["steps"].append(_step_result("full-cycle-run", "error", error=str(exc)[:200]))

    # Per-ticker glue (isolated failures)
    ticker_warn = 0
    ticker_fail = 0
    for sym in syms:
        tr = populate_one_ticker(sym, safe=safe, fast=fast, skip_backtests=skip_backtests)
        result["ticker_results"].append(tr)
        if tr.get("status") == "warn":
            ticker_warn += 1
        elif tr.get("status") == "error":
            ticker_fail += 1

    # Board sync batch
    try:
        from src.research.board_sync import board_sync

        bs = board_sync(syms, repair=True)
        result["steps"].append(_step_result("board-sync", "ok", synced=len(bs.get("results") or syms)))
        result["board_sync"] = bs
    except Exception as exc:
        result["steps"].append(_step_result("board-sync", "warn", error=str(exc)[:200]))
        ticker_warn += 1

    # Daily report
    try:
        from src.app.daily_report import generate_daily_report

        result["daily_report"] = generate_daily_report(tickers=syms)
        result["steps"].append(_step_result("daily-report", "ok"))
    except Exception as exc:
        result["steps"].append(_step_result("daily-report", "warn", error=str(exc)[:200]))
        ticker_warn += 1

    # Screenshot readiness
    try:
        from src.app.screenshot_readiness_check import run_screenshot_readiness_check

        sr = run_screenshot_readiness_check()
        result["screenshot_readiness"] = sr.get("readiness_label")
        result["steps"].append(_step_result("screenshot-readiness-check", "ok", label=sr.get("readiness_label")))
    except Exception as exc:
        result["steps"].append(_step_result("screenshot-readiness-check", "warn", error=str(exc)[:200]))
        ticker_warn += 1

    # Freshness snapshot
    try:
        from src.research.freshness import workspace_freshness

        result["freshness"] = workspace_freshness(syms)
    except Exception as exc:
        result["freshness"] = {"error": str(exc)[:200]}

    fc_status = result.get("full_cycle_status") or ""
    if fc_status == "FAIL" and ticker_fail == len(syms):
        result["pipeline_status"] = "POPULATE_FAILED"
    elif ticker_warn or fc_status == "WARNING" or fc_status == "FAIL":
        result["pipeline_status"] = "POPULATE_READY_WITH_WARNINGS"
    else:
        result["pipeline_status"] = "POPULATE_READY"

    if open_browser:
        try:
            port = 8000
            _ensure_server(port)
            webbrowser.open(f"http://127.0.0.1:{port}/research")
            result["steps"].append(_step_result("open-browser", "ok", url=f"http://127.0.0.1:{port}/research"))
        except Exception as exc:
            result["steps"].append(_step_result("open-browser", "warn", error=str(exc)[:200]))

    if save_report:
        result["report_paths"] = write_populate_report(result)

    _assert_research_language(json.dumps(result, default=str)[:8000])
    return result


def _ensure_server(port: int) -> None:
    import urllib.request

    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1)
        return
    except Exception:
        pass
    subprocess.Popen(
        [sys.executable, str(ROOT / "main.py"), "server"],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    for _ in range(40):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1)
            return
        except Exception:
            import time

            time.sleep(0.25)


def write_populate_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"populate_workspace_{ts}.json"
    md_path = REPORTS / f"populate_workspace_{ts}.md"
    latest = REPORTS / "populate_workspace_latest.json"

    body = json.dumps(payload, indent=2, default=str)
    json_path.write_text(body, encoding="utf-8")
    latest.write_text(body, encoding="utf-8")

    lines = [
        f"# Populate Workspace — {payload.get('pipeline_status')}",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**Tickers:** {', '.join(payload.get('tickers') or [])}",
        "",
        "## Summary",
        "",
        f"- Status: **{payload.get('pipeline_status')}**",
        f"- Full cycle: {payload.get('full_cycle_status', '—')}",
        f"- Screenshot readiness: {payload.get('screenshot_readiness', '—')}",
        "",
        "## Steps",
        "",
    ]
    for step in payload.get("steps") or []:
        lines.append(f"- {step.get('step')}: {step.get('status')} {step.get('error') or step.get('detail') or ''}".rstrip())
    lines.extend(["", "## Per-ticker", ""])
    for tr in payload.get("ticker_results") or []:
        lines.append(f"- **{tr.get('ticker')}** — {tr.get('status')} ({tr.get('warnings', 0)} warnings)")
    fresh = payload.get("freshness") or {}
    totals = fresh.get("desk_status_totals") or {}
    if totals:
        lines.extend(
            [
                "",
                "## Freshness",
                "",
                f"FRESH {totals.get('FRESH', 0)} · STALE {totals.get('STALE', 0)} · "
                f"MISSING {totals.get('MISSING', 0)}",
            ]
        )
    lines.extend(["", "*Research only — not financial advice. No automatic execution.*", ""])
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "latest": str(latest)}


def format_populate_console(payload: Dict[str, Any]) -> str:
    status = payload.get("pipeline_status") or "UNKNOWN"
    icon = "✅" if status == "POPULATE_READY" else "⚠️" if status == "POPULATE_READY_WITH_WARNINGS" else "❌"
    lines = [
        f"\n{icon} POPULATE WORKSPACE — {status}",
        f"   Tickers: {', '.join(payload.get('tickers') or [])}",
        f"   Full cycle: {payload.get('full_cycle_status', '—')}",
        f"   Screenshot: {payload.get('screenshot_readiness', '—')}",
        "",
    ]
    for tr in payload.get("ticker_results") or []:
        mark = "✅" if tr.get("status") == "ok" else "⚠️"
        lines.append(f"   {mark} {tr.get('ticker')} — {tr.get('warnings', 0)} warnings")
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"\n   Report: {paths['markdown']}")
    lines.append("\n   Research-only — manual review required.\n")
    return "\n".join(lines)
