"""
Low-level Notion resource debug — no secrets printed.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.integrations.notion_research_board_sync import (
    NotionSyncConfigError,
    _create_notion_client,
    _notion_error_message,
    diagnose_notion_token,
    mask_database_id,
    probe_notion_resource,
    resolve_notion_target,
)


def build_notion_debug_report(*, configured_id: Optional[str] = None) -> Dict[str, Any]:
    from src.config.settings import get_settings

    s = get_settings()
    api_key = (s.notion_api_key or "").strip()
    raw_id = (configured_id or s.notion_research_database_id or "").strip()

    report: Dict[str, Any] = {
        "token_valid": False,
        "token_error": None,
        "token_hints": diagnose_notion_token(api_key),
        "configured_id_masked": mask_database_id(raw_id.replace("-", "")) if raw_id else "NOT_SET",
        "probe": None,
        "resolved_target_type": None,
        "sync_parent_used": None,
        "resolve_error": None,
    }

    if not api_key or api_key.lower().startswith("your_"):
        report["token_error"] = "NOTION_API_KEY not set"
        return report

    client = _create_notion_client(api_key)
    try:
        client.users.me()
        report["token_valid"] = True
    except Exception as exc:
        report["token_error"] = _notion_error_message(exc)
        return report

    if not raw_id:
        report["resolve_error"] = "NOTION_RESEARCH_DATABASE_ID not set"
        return report

    report["probe"] = probe_notion_resource(client, raw_id)
    try:
        target = resolve_notion_target(client, raw_id)
        report["resolved_target_type"] = target.id_kind
        report["sync_parent_used"] = target.sync_parent_label()
    except NotionSyncConfigError as exc:
        report["resolve_error"] = str(exc)
    except Exception as exc:
        report["resolve_error"] = _notion_error_message(exc)

    return report


def format_notion_debug_console(report: Dict[str, Any]) -> str:
    lines = [
        "",
        "NOTION DEBUG",
        "=" * 50,
        f"Token valid: {'yes' if report.get('token_valid') else 'no'}",
    ]
    if report.get("token_error"):
        lines.append(f"Token error: {report['token_error']}")
    for hint in report.get("token_hints") or []:
        lines.append(f"  hint: {hint}")
    lines.append(f"Configured ID: {report.get('configured_id_masked')}")

    probe = report.get("probe") or {}
    for key in ("data_source", "database", "page"):
        entry = probe.get(key) or {}
        status = entry.get("status", "not_tried")
        lines.append(f"{key}.retrieve: {status}")
        if entry.get("object"):
            lines.append(f"  object: {entry.get('object')}")
        if entry.get("id_masked"):
            lines.append(f"  id: {entry.get('id_masked')}")
        if entry.get("data_sources_count") is not None:
            lines.append(f"  data_sources: {entry.get('data_sources_count')}")
        if entry.get("resolved_data_source_id_masked"):
            lines.append(f"  resolved_data_source: {entry.get('resolved_data_source_id_masked')}")
        if entry.get("reason"):
            lines.append(f"  note: {entry.get('reason')}")
        if entry.get("error"):
            lines.append(f"  error: {entry.get('error')}")
    child = probe.get("child_databases") or {}
    lines.append(f"child_databases: {child.get('status', 'not_tried')}")
    for masked in child.get("ids_masked") or []:
        lines.append(f"  id: {masked}")

    if report.get("resolved_target_type"):
        lines.append(f"Resolved target type: {report.get('resolved_target_type')}")
    if report.get("sync_parent_used"):
        lines.append(f"Sync parent used: {report.get('sync_parent_used')}")
    if report.get("resolve_error"):
        lines.append(f"Resolve error: {report.get('resolve_error')}")
    return "\n".join(lines)
