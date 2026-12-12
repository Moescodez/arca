"""Mac integration CLI — watchlist import, morning workflow helpers."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def _arg_value(flag: str) -> str | None:
    if flag in sys.argv:
        i = sys.argv.index(flag)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return None


def run_import_watchlist_csv_cmd() -> None:
    from src.app.apple_watchlist_import import format_import_console, import_watchlist_csv

    path = _arg_value("--path") or _arg_value("-p")
    if not path:
        print("Usage: python main.py import-watchlist-csv --path ~/Desktop/watchlist.csv [--group user_watchlist] [--replace] [--dry-run]")
        print("")
        print("Supports Apple Stocks export CSV (Symbol column) and generic ticker lists.")
        print("Example (after stocks-export): stocks-export -o ~/Desktop/watchlist.csv")
        raise SystemExit(1)

    group = _arg_value("--group") or "user_watchlist"
    merge = "--replace" not in sys.argv
    dry_run = "--dry-run" in sys.argv
    cfg = _arg_value("--config")
    result = import_watchlist_csv(
        Path(path).expanduser(),
        group=group,
        merge=merge,
        dry_run=dry_run,
        config_path=Path(cfg) if cfg else None,
    )
    print(format_import_console(result))
    if "--json" in sys.argv:
        print(json.dumps(result, indent=2))
    if not result.get("ok"):
        raise SystemExit(1)


def run_mac_workflow_status_cmd() -> None:
    """Print paths Shortcuts / Numbers scripts should use."""
    from src.app.apple_watchlist_import import IMPORT_AUDIT_PATH, latest_research_board_csv

    board = latest_research_board_csv()
    payload = {
        "research_board_csv": str(board) if board else None,
        "apple_import_audit": str(IMPORT_AUDIT_PATH) if IMPORT_AUDIT_PATH.exists() else None,
        "inbox_dir": "inbox/",
        "morning_script": "scripts/mac/thesisiq_morning_research.sh",
        "calendar_morning_script": "scripts/mac/thesisiq_calendar_morning.sh",
        "folder_import_script": "scripts/mac/thesisiq_folder_import_csv.sh",
        "folder_numbers_script": "scripts/mac/thesisiq_folder_refresh_numbers.sh",
        "open_ticker_script": "scripts/mac/thesisiq_open_ticker.sh",
        "weekly_validation_script": "scripts/mac/thesisiq_weekly_validation.sh",
        "health_check_script": "scripts/mac/thesisiq_health_check.sh",
        "evening_review_script": "scripts/mac/thesisiq_evening_review.sh",
        "automator_router": "scripts/mac/thesisiq_automator.sh",
        "automator_install": "scripts/mac/thesisiq_automator_install.sh",
        "automator_workflows": "scripts/mac/automator/workflows/",
        "numbers_refresh_script": "scripts/mac/refresh_numbers_board.applescript",
        "docs": "docs/MAC_SHORTCUTS.md",
        "automator_docs": "docs/MAC_AUTOMATOR.md",
        "research_only": True,
    }
    print(json.dumps(payload, indent=2))
