"""Phase 9 — CLI handlers for board sync, assistant, daily report, watchlist."""

from __future__ import annotations

import json
import sys
from typing import List, Optional


def _arg_value(flag: str) -> Optional[str]:
    if flag in sys.argv:
        i = sys.argv.index(flag)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return None


def _tickers_after(flag: str) -> List[str]:
    if flag not in sys.argv:
        return []
    i = sys.argv.index(flag)
    out = []
    for tok in sys.argv[i + 1 :]:
        if tok.startswith("-"):
            break
        out.append(tok.upper())
    return out


def run_board_record_cmd():
    from src.research.board_sync import ensure_ticker_board_record

    sym = (_arg_value("--ticker") or "AMD").upper()
    repair = "--repair" in sys.argv
    rec = ensure_ticker_board_record(sym, refresh_if_missing=repair)
    print(json.dumps(
        {
            "ticker": sym,
            "board_record_exists": rec.get("board_record_exists", False),
            "artifacts_found": len(rec.get("source_paths") or {}),
            "synthesized": rec.get("synthesized_from_artifacts", False),
            "missing_sections": rec.get("missing_sections") or [],
            "board_file_updated": rec.get("board_file_updated"),
            "source_paths": rec.get("source_paths") or {},
            "data_status": rec.get("data_status"),
        },
        indent=2,
    ))


def run_board_sync_cmd():
    from src.research.board_sync import board_sync

    tickers = _tickers_after("--tickers") or ["AMD", "PLTR"]
    repair = "--repair" in sys.argv or True
    result = board_sync(tickers, repair=repair)
    print(json.dumps(result, indent=2))


def run_board_health_cmd():
    from src.research.board_sync import board_health

    print(json.dumps(board_health(), indent=2))


def run_thesis_assistant_cmd():
    from src.assistant.answer_engine import ask
    from src.assistant.citations import format_answer_console
    from src.assistant.local_index import index_status
    from src.assistant.answer_engine import sources_for_ticker

    if "index-status" in sys.argv:
        print(json.dumps(index_status(), indent=2))
        return
    if "sources" in sys.argv:
        sym = (_arg_value("--ticker") or "AMD").upper()
        chunks = sources_for_ticker(sym)
        print(json.dumps([c.to_dict() for c in chunks], indent=2))
        return

    question = _arg_value("ask") or _arg_value("--question")
    if not question:
        # thesis-assistant ask "..."
        if "ask" in sys.argv:
            i = sys.argv.index("ask")
            if i + 1 < len(sys.argv):
                question = sys.argv[i + 1]
    if not question:
        print("Usage: python main.py thesis-assistant ask \"...\" [--ticker AMD] [--mode rules-only]")
        return

    mode = _arg_value("--mode") or "rules-only"
    ticker = _arg_value("--ticker")
    answer = ask(question, ticker=ticker, mode=mode)
    print(format_answer_console(answer))


def run_daily_report_cmd():
    from src.app.daily_report import generate_daily_report, save_daily_report, format_daily_report_md

    tickers = _tickers_after("--tickers") or None
    report = generate_daily_report(tickers=tickers)
    if "--save" in sys.argv:
        paths = save_daily_report(report)
        print(format_daily_report_md(report))
        print(f"\nSaved: {paths}")
    else:
        print(format_daily_report_md(report))


def run_watchlist_cmd():
    from src.app.watchlist_manager import (
        watchlist_add,
        watchlist_health,
        watchlist_list,
        watchlist_remove,
        watchlist_scan,
    )

    sub = sys.argv[2] if len(sys.argv) > 2 else "list"
    if sub == "list":
        groups = "--groups" in sys.argv
        print(json.dumps(watchlist_list(groups=groups), indent=2))
    elif sub == "add":
        sym = (_arg_value("--ticker") or sys.argv[3] if len(sys.argv) > 3 else "").upper()
        group = _arg_value("--group") or "user_watchlist"
        cfg = _arg_value("--config")
        from pathlib import Path
        print(json.dumps(watchlist_add(sym, group=group, config_path=Path(cfg) if cfg else None), indent=2))
    elif sub == "remove":
        sym = (_arg_value("--ticker") or sys.argv[3] if len(sys.argv) > 3 else "").upper()
        group = _arg_value("--group") or "user_watchlist"
        cfg = _arg_value("--config")
        from pathlib import Path
        print(json.dumps(watchlist_remove(sym, group=group, config_path=Path(cfg) if cfg else None), indent=2))
    elif sub == "scan":
        group = _arg_value("--group") or "semiconductors"
        safe = "--safe" in sys.argv or True
        print(json.dumps(watchlist_scan(group=group, safe=safe), indent=2))
    elif sub == "health":
        print(json.dumps(watchlist_health(), indent=2))
    elif sub == "import":
        from src.app.mac_integration_cli import run_import_watchlist_csv_cmd

        # Reuse import handler; argv already contains --path etc.
        run_import_watchlist_csv_cmd()
    else:
        print("Usage: watchlist list|add|remove|scan|health|import ...")


def run_phase9_report_cmd():
    from src.app.phase9_report import write_phase9_report

    path = write_phase9_report()
    print(f"Report: {path.get('markdown')}")
