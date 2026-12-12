"""
Create and discover Notion sync databases using the local NOTION_API_KEY.

Research-only — does not modify scoring, export, or scan logic.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.integrations.notion_research_board_sync import (
    NotionSyncConfigError,
    _create_notion_client,
    _extract_id_from_input,
    _format_uuid_for_api,
    _notion_error_message,
    _redact_secrets,
    find_latest_research_board_csv,
    mask_database_id,
    resolve_notion_target,
    sync_research_board_csv,
)

from src.integrations.notion_sync_schema import NOTION_SYNC_DATABASE_SCHEMA

SYNC_DATABASE_TITLE = "Research Board Sync — Engine Rows"
ENV_KEY_DATABASE_ID = "NOTION_RESEARCH_DATABASE_ID"

PARENT_PAGE_ERROR = (
    "Parent dashboard page is not shared with this integration. "
    "Share page with this token's integration or provide another parent page ID."
)


@dataclass
class CreateSyncDatabaseResult:
    database_id: str
    database_url: str
    database_id_masked: str
    parent_page_id: str
    title: str
    env_updated: bool = False
    env_path: Optional[str] = None
    data_source_id: Optional[str] = None
    sync_reachable: bool = False
    sync_parent_label: Optional[str] = None
    id_kind: Optional[str] = None
    dry_run_created: int = 0
    live_sync_created: int = 0
    errors: List[str] = field(default_factory=list)


@dataclass
class NotionSearchHit:
    object_type: str
    title: str
    id: str
    id_masked: str
    url: Optional[str] = None


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _env_path() -> Path:
    return _repo_root() / ".env"


def _compact_id(raw: str) -> str:
    return _extract_id_from_input(raw).replace("-", "").lower()


def _database_url(database_id: str) -> str:
    compact = _compact_id(database_id)
    return f"https://www.notion.so/{compact}"


def _page_title(item: Dict[str, Any]) -> str:
    obj = str(item.get("object") or "")
    if obj == "database":
        title_arr = (item.get("title") or [])
    else:
        props = item.get("properties") or {}
        title_arr = []
        for key in ("title", "Name", "name"):
            if key in props:
                title_arr = props[key].get("title") or props[key].get("rich_text") or []
                if title_arr:
                    break
    if not title_arr:
        return "(untitled)"
    return "".join(
        t.get("plain_text") or t.get("text", {}).get("content", "") for t in title_arr
    ).strip() or "(untitled)"


def load_notion_api_key() -> str:
    from src.config.settings import get_settings

    api_key = (get_settings().notion_api_key or "").strip()
    if not api_key or api_key.lower().startswith("your_"):
        raise NotionSyncConfigError(
            "NOTION_API_KEY is missing or still a placeholder. Set it in .env first."
        )
    return api_key


def verify_parent_page_accessible(client: Any, parent_page_id: str) -> str:
    """Return normalized parent page ID or raise with clear parent error."""
    api_id = _format_uuid_for_api(_extract_id_from_input(parent_page_id))
    try:
        page = client.pages.retrieve(page_id=api_id)
    except Exception as exc:
        from notion_client.errors import APIResponseError

        if isinstance(exc, APIResponseError):
            code = getattr(exc, "code", "") or ""
            if code in ("object_not_found", "restricted_resource", "unauthorized"):
                raise NotionSyncConfigError(PARENT_PAGE_ERROR) from exc
        msg = str(exc).lower()
        if "not found" in msg or "restricted" in msg or "forbidden" in msg:
            raise NotionSyncConfigError(PARENT_PAGE_ERROR) from exc
        raise NotionSyncConfigError(_notion_error_message(exc)) from exc

    if str(page.get("object", "")).lower() != "page":
        raise NotionSyncConfigError(PARENT_PAGE_ERROR)
    return str(page.get("id") or api_id)


def update_env_database_id(database_id: str, *, env_path: Optional[Path] = None) -> bool:
    """Update NOTION_RESEARCH_DATABASE_ID in .env without touching other keys."""
    path = env_path or _env_path()
    if not path.exists():
        return False

    compact = _compact_id(database_id)
    key = ENV_KEY_DATABASE_ID
    lines = path.read_text(encoding="utf-8").splitlines()
    found = False
    out: List[str] = []
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")

    for line in lines:
        if pattern.match(line):
            out.append(f"{key}={compact}")
            found = True
        else:
            out.append(line)
    if not found:
        if out and out[-1].strip():
            out.append("")
        out.append(f"{key}={compact}")

    path.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    reload_settings_from_env()
    return True


def reload_settings_from_env() -> None:
    """Reload .env into os.environ and refresh cached Settings."""
    import os

    path = _env_path()
    try:
        from dotenv import load_dotenv

        if path.exists():
            load_dotenv(dotenv_path=path, override=True)
    except Exception:
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                os.environ[key.strip()] = value.strip()

    import src.config.settings as settings_mod

    settings_mod._settings_instance = None
    settings_mod.settings = settings_mod.get_settings()


def create_sync_database(
    *,
    parent_page_id: str,
    api_key: Optional[str] = None,
    client: Optional[Any] = None,
    title: str = SYNC_DATABASE_TITLE,
) -> Dict[str, Any]:
    """Create Research Board Sync database under parent page. Returns Notion database object."""
    key = api_key or load_notion_api_key()
    notion = client or _create_notion_client(key)
    parent_id = verify_parent_page_accessible(notion, parent_page_id)

    try:
        return notion.databases.create(
            parent={"type": "page_id", "page_id": parent_id},
            title=[{"type": "text", "text": {"content": title}}],
            properties=NOTION_SYNC_DATABASE_SCHEMA,
        )
    except Exception as exc:
        msg = str(exc).lower()
        if "parent" in msg or "object_not_found" in msg or "restricted" in msg:
            raise NotionSyncConfigError(PARENT_PAGE_ERROR) from exc
        raise NotionSyncConfigError(_notion_error_message(exc)) from exc


def search_notion_workspace(
    query: str,
    *,
    api_key: Optional[str] = None,
    client: Optional[Any] = None,
    page_size: int = 25,
) -> List[NotionSearchHit]:
    """Search Notion using local NOTION_API_KEY."""
    key = api_key or load_notion_api_key()
    notion = client or _create_notion_client(key)
    try:
        resp = notion.search(query=query, page_size=page_size)
    except Exception as exc:
        raise NotionSyncConfigError(_notion_error_message(exc)) from exc

    hits: List[NotionSearchHit] = []
    for item in resp.get("results") or []:
        obj_type = str(item.get("object") or "unknown")
        item_id = str(item.get("id") or "")
        hits.append(
            NotionSearchHit(
                object_type=obj_type,
                title=_page_title(item),
                id=item_id,
                id_masked=mask_database_id(_compact_id(item_id)),
                url=item.get("url"),
            )
        )
    return hits


def format_notion_search_console(hits: List[NotionSearchHit], *, query: str) -> str:
    lines = [
        "",
        "NOTION SEARCH",
        "=" * 50,
        f"Query: {query}",
        f"Results: {len(hits)}",
    ]
    if not hits:
        lines.append("No pages or databases visible to this integration.")
        lines.append(
            "If you expected matches, share the parent page/database with this integration "
            "(notion.so/my-integrations)."
        )
        return "\n".join(lines)

    for i, hit in enumerate(hits, 1):
        lines.append(f"[{i}] {hit.title}")
        lines.append(f"    type: {hit.object_type}")
        lines.append(f"    id: {hit.id_masked}")
        if hit.url:
            lines.append(f"    url: {hit.url}")
    return "\n".join(lines)


def run_post_create_validation(
    *,
    database_id: str,
    api_key: str,
    client: Optional[Any] = None,
    run_live_one_row: bool = True,
) -> Tuple[bool, Optional[str], Optional[str], int, int, List[str]]:
    """
    Run notion-status resolution, dry-run sync, optional one-row live sync.
    Returns (reachable, id_kind, sync_parent_label, dry_created, live_created, errors).
    """
    notion = client or _create_notion_client(api_key)
    errors: List[str] = []
    reachable = False
    id_kind: Optional[str] = None
    sync_parent_label: Optional[str] = None
    dry_created = 0
    live_created = 0

    try:
        target = resolve_notion_target(notion, database_id)
        reachable = True
        id_kind = target.id_kind
        sync_parent_label = target.sync_parent_label()
    except Exception as exc:
        errors.append(_notion_error_message(exc))
        return reachable, id_kind, sync_parent_label, dry_created, live_created, errors

    csv_path = find_latest_research_board_csv()
    if not csv_path:
        errors.append("No research_board_export CSV found for dry-run validation.")
        return reachable, id_kind, sync_parent_label, dry_created, live_created, errors

    try:
        dry = sync_research_board_csv(
            csv_path,
            dry_run=True,
            dedupe_ticker=True,
            limit=1,
            api_key=api_key,
            database_id=database_id,
            client=notion,
        )
        dry_created = dry.created
    except Exception as exc:
        errors.append(f"Dry-run: {_notion_error_message(exc)}")

    if run_live_one_row and reachable:
        try:
            live = sync_research_board_csv(
                csv_path,
                dry_run=False,
                dedupe_ticker=True,
                limit=1,
                api_key=api_key,
                database_id=database_id,
                client=notion,
            )
            live_created = live.created
            errors.extend(live.errors[:3])
        except Exception as exc:
            errors.append(f"Live sync: {_notion_error_message(exc)}")

    return reachable, id_kind, sync_parent_label, dry_created, live_created, errors


def create_and_configure_sync_database(
    *,
    parent_page_id: str,
    write_env: bool = False,
    api_key: Optional[str] = None,
    client: Optional[Any] = None,
    run_live_one_row: bool = True,
    env_path: Optional[Path] = None,
) -> CreateSyncDatabaseResult:
    """Create database, optionally update .env, validate sync path."""
    key = api_key or load_notion_api_key()
    notion = client or _create_notion_client(key)

    db_obj = create_sync_database(
        parent_page_id=parent_page_id,
        api_key=key,
        client=notion,
    )
    database_id = str(db_obj.get("id") or "")
    if not database_id:
        raise NotionSyncConfigError("Notion did not return a database ID after creation.")

    ds_ids: List[str] = []
    data_sources = db_obj.get("data_sources")
    if isinstance(data_sources, list):
        for item in data_sources:
            if isinstance(item, dict) and item.get("id"):
                ds_ids.append(str(item["id"]))

    env_updated = False
    target_path = env_path or _env_path()
    if write_env:
        env_updated = update_env_database_id(database_id, env_path=target_path)

    sync_id = database_id
    reachable, id_kind, sync_parent, dry_created, live_created, errors = run_post_create_validation(
        database_id=sync_id,
        api_key=key,
        client=notion,
        run_live_one_row=run_live_one_row and write_env,
    )

    return CreateSyncDatabaseResult(
        database_id=database_id,
        database_url=str(db_obj.get("url") or _database_url(database_id)),
        database_id_masked=mask_database_id(_compact_id(database_id)),
        parent_page_id=mask_database_id(_compact_id(parent_page_id)),
        title=SYNC_DATABASE_TITLE,
        env_updated=env_updated,
        env_path=str(target_path) if write_env else None,
        data_source_id=ds_ids[0] if ds_ids else None,
        sync_reachable=reachable,
        sync_parent_label=sync_parent,
        id_kind=id_kind,
        dry_run_created=dry_created,
        live_sync_created=live_created,
        errors=errors,
    )


def format_create_sync_database_console(result: CreateSyncDatabaseResult) -> str:
    lines = [
        "",
        "CREATE NOTION SYNC DATABASE",
        "=" * 50,
        f"Title: {result.title}",
        f"Database URL: {result.database_url}",
        f"Database ID: {result.database_id_masked}",
        f"Updated .env: {'yes' if result.env_updated else 'no'}",
    ]
    if result.env_path:
        lines.append(f"Env file: {result.env_path}")
    if result.data_source_id:
        lines.append(f"Data source ID: {mask_database_id(_compact_id(result.data_source_id))}")
    if result.sync_reachable:
        lines.append(f"Resource: reachable ({result.id_kind})")
        if result.sync_parent_label:
            lines.append(f"Sync parent: {result.sync_parent_label}")
        lines.append(f"Dry-run would sync: {result.dry_run_created} row(s)")
        if result.live_sync_created:
            lines.append(f"Live sync created: {result.live_sync_created} row(s)")
    else:
        lines.append("Resource: not reachable yet — run notion-status after sharing if needed.")
    if result.errors:
        lines.append("Notes:")
        for err in result.errors[:5]:
            lines.append(f"  · {_redact_secrets(err)}")
    lines.append("")
    lines.append("Next sync command:")
    lines.append(
        "  python3 main.py sync-research-board --latest --dry-run --dedupe-ticker --limit 1"
    )
    return "\n".join(lines)
