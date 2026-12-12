"""
Notion connection health snapshot — same token/config path as live sync.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.integrations.notion_dashboard_organizer import (
    _load_dashboard_page_id,
    _list_child_blocks,
    list_notion_dashboard_inventory,
)
from src.integrations.notion_research_board_sync import (
    NotionSyncConfigError,
    _create_notion_client,
    _notion_error_message,
    diagnose_notion_token,
    load_notion_config,
    mask_database_id,
    resolve_notion_target,
)
from src.integrations.notion_sync_schema import validate_notion_sync_schema


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _mask_id(raw: Optional[str]) -> str:
    if not raw:
        return "NOT_SET"
    return mask_database_id(str(raw).replace("-", ""))


def build_notion_health_report(*, canary_write: bool = False) -> Dict[str, Any]:
    """Single snapshot of Notion connectivity used by the engine."""
    from src.config.settings import _DOTENV_PATH, get_settings

    settings = get_settings()
    report: Dict[str, Any] = {
        "token_source": {
            "env_vars_checked": ["NOTION_API_KEY", "NOTION_RESEARCH_DATABASE_ID", "NOTION_DASHBOARD_PAGE_ID"],
            "config_loader": "src.config.settings.get_settings()",
            "dotenv_path": str(_DOTENV_PATH),
            "dotenv_exists": _DOTENV_PATH.is_file(),
            "profile_switching": "none (single .env, no dev/prod profiles)",
        },
        "token_valid": False,
        "token_error": None,
        "token_hints": [],
        "integration_user": None,
        "dashboard_page_id": None,
        "dashboard_page_id_source": None,
        "sync_target": {},
        "permissions": {},
        "schema": {},
        "canary_write": {"enabled": canary_write, "attempted": False, "ok": False, "detail": None},
        "errors": [],
    }

    api_key = (settings.notion_api_key or "").strip()
    db_id = (settings.notion_research_database_id or "").strip()
    report["token_hints"] = diagnose_notion_token(api_key)

    dash_env = (os.getenv("NOTION_DASHBOARD_PAGE_ID") or "").strip()
    dash_id = _load_dashboard_page_id()
    report["dashboard_page_id"] = dash_id
    if dash_env:
        report["dashboard_page_id_source"] = "NOTION_DASHBOARD_PAGE_ID"
    else:
        report["dashboard_page_id_source"] = "default (Research Analyst Network page id in code)"

    if not api_key or api_key.lower().startswith("your_"):
        report["token_error"] = "NOTION_API_KEY missing or placeholder"
        return report

    client = _create_notion_client(api_key)
    try:
        me = client.users.me()
        report["token_valid"] = True
        report["integration_user"] = {
            "id_masked": _mask_id(me.get("id")),
            "name": me.get("name"),
            "type": me.get("type"),
            "bot_owner": (me.get("bot") or {}).get("owner", {}).get("type"),
        }
    except Exception as exc:
        report["token_error"] = _notion_error_message(exc)
        return report

    # Schema validation (resolves title property name for sync target + canary)
    schema_result = None
    try:
        schema_result = validate_notion_sync_schema(client=client)
        report["schema"] = {
            "valid": schema_result.valid,
            "title_property": schema_result.title_property_name,
            "adaptations": schema_result.type_adaptations or [],
            "blocking_issues": schema_result.missing_properties + [
                f"{p.get('property')}: expected {p.get('expected')}, got {p.get('actual')}"
                for p in (schema_result.wrong_type_properties or [])
                if not schema_result.type_adaptations
            ],
        }
    except Exception as exc:
        report["schema"] = {"error": _notion_error_message(exc)}

    title_property_name = (
        schema_result.title_property_name if schema_result else None
    ) or "Name"

    # Sync target resolution (same path as live sync)
    if db_id:
        try:
            target = resolve_notion_target(client, db_id)
            report["sync_target"] = {
                "configured_id_masked": _mask_id(db_id),
                "configured_id_kind": target.id_kind,
                "resolved_data_source_id_masked": _mask_id(target.data_source_id),
                "sync_parent_label": target.sync_parent_label(),
                "title_property": title_property_name,
            }
        except Exception as exc:
            report["sync_target"] = {"error": _notion_error_message(exc)}

    # Dashboard read permission
    perms: Dict[str, Any] = {}
    if dash_id:
        try:
            page = client.pages.retrieve(page_id=dash_id)
            perms["dashboard_page_retrieve"] = "ok"
            perms["dashboard_object"] = page.get("object")
            perms["dashboard_archived"] = bool(page.get("archived"))
            blocks = _list_child_blocks(client, dash_id)
            perms["dashboard_blocks_list"] = "ok"
            perms["dashboard_top_level_blocks"] = len(blocks)
            inventory = list_notion_dashboard_inventory(client, dash_id)
            perms["dashboard_inventory_count"] = len(inventory)
            perms["dashboard_child_pages"] = sum(1 for e in inventory if e.block_type == "child_page")
            perms["dashboard_child_databases"] = sum(
                1 for e in inventory if e.block_type == "child_database"
            )
        except Exception as exc:
            perms["dashboard_page_retrieve"] = _notion_error_message(exc)

    # Sync data source read (+ dry query)
    try:
        _, configured_db = load_notion_config()
        target = resolve_notion_target(client, configured_db)
        ds_id = target.data_source_id
        client.data_sources.retrieve(data_source_id=ds_id)
        perms["sync_data_source_read"] = "ok"
        # Read-only query (no writes)
        client.data_sources.query(data_source_id=ds_id, page_size=1)
        perms["sync_data_source_query"] = "ok"
        report["permissions"]["sync_write_capability"] = (
            "not tested (read-only healthcheck); use --canary-write to probe create"
        )
    except NotionSyncConfigError as exc:
        perms["sync_data_source_read"] = str(exc)
    except Exception as exc:
        perms["sync_data_source_read"] = _notion_error_message(exc)

    report["permissions"] = {**report["permissions"], **perms}

    if canary_write:
        report["canary_write"]["attempted"] = True
        try:
            _, configured_db = load_notion_config()
            target = resolve_notion_target(client, configured_db)
            ds_id = target.data_source_id
            title_prop = title_property_name
            created = client.pages.create(
                parent={"type": "data_source_id", "data_source_id": ds_id},
                properties={
                    title_prop: {
                        "title": [{"text": {"content": "__healthcheck_canary_delete_me__"}}]
                    }
                },
            )
            cid = created.get("id")
            if cid:
                client.pages.update(page_id=cid, archived=True)
            report["canary_write"]["ok"] = True
            report["canary_write"]["detail"] = (
                "Created + archived one canary row in sync data source (safe to ignore)."
            )
        except Exception as exc:
            report["canary_write"]["detail"] = _notion_error_message(exc)

    return report


def format_notion_health_console(report: Dict[str, Any]) -> str:
    lines: List[str] = [
        "",
        "NOTION CONNECTION HEALTH",
        "=" * 50,
        "Token source:",
        f"  env vars: {', '.join(report['token_source']['env_vars_checked'])}",
        f"  loader: {report['token_source']['config_loader']}",
        f"  dotenv: {report['token_source']['dotenv_path']} "
        f"({'exists' if report['token_source']['dotenv_exists'] else 'missing'})",
        f"  profiles: {report['token_source']['profile_switching']}",
        f"Token valid: {'yes' if report.get('token_valid') else 'no'}",
    ]
    if report.get("token_error"):
        lines.append(f"Token error: {report['token_error']}")
    for hint in report.get("token_hints") or []:
        lines.append(f"  hint: {hint}")

    user = report.get("integration_user") or {}
    if user:
        lines.append(
            f"Integration: {user.get('name') or 'n/a'} "
            f"({user.get('type') or 'n/a'}, id={user.get('id_masked')})"
        )

    lines.append(f"Dashboard page: {report.get('dashboard_page_id') or 'n/a'}")
    lines.append(f"Dashboard source: {report.get('dashboard_page_id_source') or 'n/a'}")

    sync = report.get("sync_target") or {}
    if sync.get("error"):
        lines.append(f"Sync target error: {sync['error']}")
    elif sync:
        lines.append("Sync target:")
        lines.append(f"  configured id: {sync.get('configured_id_masked')} ({sync.get('configured_id_kind')})")
        lines.append(f"  data source id: {sync.get('resolved_data_source_id_masked')}")
        lines.append(f"  write parent: {sync.get('sync_parent_label')}")
        lines.append(f"  title property: {sync.get('title_property')}")

    perms = report.get("permissions") or {}
    if perms:
        lines.append("Permissions:")
        for key in (
            "dashboard_page_retrieve",
            "dashboard_blocks_list",
            "dashboard_top_level_blocks",
            "dashboard_inventory_count",
            "dashboard_child_pages",
            "dashboard_child_databases",
            "sync_data_source_read",
            "sync_data_source_query",
            "sync_write_capability",
        ):
            if key in perms:
                lines.append(f"  {key}: {perms[key]}")

    schema = report.get("schema") or {}
    if schema:
        lines.append(f"Schema valid: {schema.get('valid', 'n/a')}")
        if schema.get("adaptations"):
            lines.append(f"  adaptations: {', '.join(schema['adaptations'])}")
        if schema.get("blocking_issues"):
            lines.append(f"  blocking: {schema['blocking_issues']}")

    canary = report.get("canary_write") or {}
    if canary.get("enabled"):
        lines.append(
            f"Canary write: {'ok' if canary.get('ok') else 'failed'} — {canary.get('detail') or 'n/a'}"
        )
    else:
        lines.append("Canary write: disabled (pass --canary-write to test create+archive)")

    return "\n".join(lines)
