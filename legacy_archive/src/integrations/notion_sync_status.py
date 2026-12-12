"""
Phase V3E — Notion sync status and logging.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
NOTION_LOG_DIR = ROOT / "logs" / "notion_sync"


def _ensure_log_dir() -> Path:
    NOTION_LOG_DIR.mkdir(parents=True, exist_ok=True)
    return NOTION_LOG_DIR


def write_notion_sync_log(result: Dict[str, Any]) -> str:
    _ensure_log_dir()
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = NOTION_LOG_DIR / f"sync_{ts}.json"
    path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    latest = NOTION_LOG_DIR / "latest_sync.json"
    latest.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    return str(path)


def build_notion_status() -> Dict[str, Any]:
    from src.integrations.notion_research_board_sync import (
        NotionSyncConfigError,
        _notion_error_message,
        diagnose_notion_token,
        find_latest_research_board_csv,
        mask_database_id,
        resolve_notion_sync_target,
    )

    log_dir = _ensure_log_dir()
    latest_log = log_dir / "latest_sync.json"
    last_sync = None
    if latest_log.exists():
        try:
            last_sync = json.loads(latest_log.read_text(encoding="utf-8"))
        except Exception:
            pass

    notion_key = "NOT_SET"
    token_hints: List[str] = []
    configured_id_masked = "NOT_SET"
    token_validation = "not_checked"
    resource_validation = "not_checked"
    sync_parent_label = None
    id_kind = None
    data_source_reachable = False
    database_reachable = False

    try:
        from src.config.settings import get_settings
        from src.integrations.notion_research_board_sync import _create_notion_client

        s = get_settings()
        notion_key = (
            "SET"
            if s.notion_api_key and not s.notion_api_key.lower().startswith("your_")
            else "NOT_SET"
        )
        db_raw = (s.notion_research_database_id or "").strip()
        if db_raw:
            configured_id_masked = mask_database_id(db_raw.replace("-", ""))

        token_hints = diagnose_notion_token(s.notion_api_key or "")
        if s.notion_api_key and db_raw:
            client = _create_notion_client(s.notion_api_key)
            try:
                client.users.me()
                token_validation = "valid"
            except Exception as exc:
                token_validation = f"invalid: {_notion_error_message(exc)}"

            if token_validation == "valid":
                try:
                    target = resolve_notion_sync_target(client, db_raw)
                    resource_validation = "reachable"
                    sync_parent_label = target.sync_parent_label()
                    id_kind = target.id_kind
                    data_source_reachable = target.query_kind == "data_source"
                    database_reachable = target.database_id is not None or target.id_kind.startswith(
                        "database"
                    )
                except NotionSyncConfigError as exc:
                    resource_validation = f"failed: {exc}"
                except Exception as exc:
                    resource_validation = f"failed: {exc}"
    except Exception as exc:
        resource_validation = f"failed: {exc}"

    csv_path = find_latest_research_board_csv()

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "notion_api_key": notion_key,
        "token_hints": token_hints,
        "database_id_masked": configured_id_masked,
        "token_validation": token_validation,
        "resource_validation": resource_validation,
        "id_kind": id_kind,
        "sync_parent_used": sync_parent_label,
        "data_source_reachable": data_source_reachable,
        "database_reachable": database_reachable,
        "database_validation": resource_validation,
        "latest_research_board_csv": str(csv_path) if csv_path else None,
        "last_sync": last_sync,
        "last_dry_run": (last_sync or {}).get("dry_run") if last_sync else None,
        "sync_log_dir": str(log_dir),
    }


def format_notion_status_console(status: Dict[str, Any]) -> str:
    lines = [
        "",
        "NOTION SYNC STATUS",
        "=" * 50,
        f"API key: {status.get('notion_api_key')}",
        f"Token: {status.get('token_validation')}",
    ]
    for hint in status.get("token_hints") or []:
        lines.append(f"  ⚠️  {hint}")
    if str(status.get("token_validation", "")).startswith("invalid"):
        lines.extend(
            [
                "  Fix:",
                "    1. https://www.notion.so/my-integrations → your integration → Secrets",
                "    2. Copy Internal Integration Secret (ntn_…)",
                "    3. Update ~/soxl_ultimate/.env → NOTION_API_KEY=ntn_... (no quotes)",
                "    4. Restart terminal; run: python3 main.py notion-status",
            ]
        )
    lines.extend(
        [
            f"Configured ID: {status.get('database_id_masked')}",
        ]
    )
    id_kind = status.get("id_kind")
    if id_kind:
        display_kind = id_kind.replace("_resolved_data_source", "").replace("_legacy", "")
        lines.append(f"ID kind: {display_kind}")
    resource = status.get("resource_validation") or "unknown"
    if str(resource).startswith("reachable"):
        lines.append("Resource: reachable")
    elif str(resource).startswith("failed"):
        lines.append(f"Resource: {resource}")
    else:
        lines.append(f"Resource: {resource}")
    if status.get("sync_parent_used"):
        lines.append(f"Sync parent used: {status.get('sync_parent_used')}")
    if status.get("data_source_reachable"):
        lines.append("Data source: reachable")
    if status.get("database_reachable"):
        lines.append("Database: reachable (or resolved from database ID)")
    lines.extend(
        [
            f"Latest CSV: {status.get('latest_research_board_csv') or 'none'}",
            f"Sync logs: {status.get('sync_log_dir')}",
        ]
    )
    last = status.get("last_sync")
    if last:
        lines.append(f"Last sync: {last.get('created', 0)} created, {last.get('skipped', 0)} skipped")
        lines.append(f"  CSV: {last.get('csv_path')}")
        lines.append(f"  Dry run: {last.get('dry_run')}")
        if last.get("sync_parent_label"):
            lines.append(f"  Sync parent: {last.get('sync_parent_label')}")
    else:
        lines.append("Last sync: none logged yet")
    return "\n".join(lines)


def filter_rows_only_active(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep watchlist / trade-ready / blocked — exclude avoid tier."""
    active_classifications = (
        "Trade-Ready",
        "Watchlist",
        "Blocked",
        "Needs More Confirmation",
        "Strong Watchlist",
        "High-Quality",
    )
    out = []
    for row in rows:
        rc = str(row.get("research_classification") or "")
        if any(k.lower() in rc.lower() for k in active_classifications):
            out.append(row)
            continue
        if "Avoid" not in rc and "Poor Evidence" not in rc:
            out.append(row)
    return out
