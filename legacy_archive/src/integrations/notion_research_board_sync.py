"""
Phase NS1 — Sync Research Board CSV exports to a Notion database.

Research-only. Does not run on scan by default; explicit CLI only.
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from src.opportunity.research_board_export import CSV_EXPORT_PREFIX

NOTION_API_VERSION = "2025-09-03"

TITLE_PROPERTY = "ticker"
DATE_PROPERTY = "generated_at"

from src.integrations.notion_sync_schema import (  # noqa: E402
    CSV_DATE_FIELD,
    CSV_TICKER_FIELD,
    DASHBOARD_ROW_SYNC_PROPERTIES,
    NUMBER_PROPERTIES,
    RICH_TEXT_PROPERTIES,
    SELECT_PROPERTIES,
)

RICH_TEXT_MAX = 2000
SELECT_NAME_MAX = 100


class NotionSyncConfigError(Exception):
    """Missing or invalid Notion configuration."""


@dataclass
class NotionSyncTarget:
    """Resolved Notion parent for create/query — database or data source."""

    configured_id_masked: str
    id_kind: str
    sync_parent: Dict[str, Any]
    query_kind: str
    query_id: str
    database_id: Optional[str] = None
    data_source_id: Optional[str] = None

    def sync_parent_label(self) -> str:
        if self.sync_parent.get("data_source_id"):
            return f"data_source_id ({mask_database_id((self.data_source_id or self.sync_parent.get('data_source_id') or '').replace('-', ''))})"
        if self.sync_parent.get("database_id"):
            return f"database_id ({mask_database_id((self.database_id or self.sync_parent.get('database_id') or '').replace('-', ''))})"
        parent_type = self.sync_parent.get("type") or "unknown"
        if parent_type == "data_source_id":
            return f"data_source_id ({mask_database_id((self.data_source_id or '').replace('-', ''))})"
        if parent_type == "database_id":
            return f"database_id ({mask_database_id((self.database_id or '').replace('-', ''))})"
        return parent_type


@dataclass
class SyncResult:
    csv_path: str
    database_id_masked: str
    dry_run: bool
    total_rows: int
    original_row_count: int = 0
    deduped_row_count: int = 0
    tickers_to_sync: List[str] = field(default_factory=list)
    created: int = 0
    skipped: int = 0
    failed: int = 0
    errors: List[str] = field(default_factory=list)
    preview_properties: List[Dict[str, Any]] = field(default_factory=list)
    duplicate_warning: bool = True
    sync_parent_label: Optional[str] = None
    id_kind: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "csv_path": self.csv_path,
            "database_id_masked": self.database_id_masked,
            "sync_parent_label": self.sync_parent_label,
            "id_kind": self.id_kind,
            "dry_run": self.dry_run,
            "total_rows": self.total_rows,
            "original_row_count": self.original_row_count,
            "deduped_row_count": self.deduped_row_count,
            "tickers_to_sync": self.tickers_to_sync,
            "created": self.created,
            "skipped": self.skipped,
            "failed": self.failed,
            "errors": self.errors,
            "preview_properties": self.preview_properties,
            "duplicate_warning": self.duplicate_warning,
        }


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def load_notion_config() -> tuple[str, str]:
    """Return (api_key, database_id) or raise NotionSyncConfigError."""
    from src.config.settings import get_settings

    settings = get_settings()
    api_key = (settings.notion_api_key or "").strip()
    database_id = (settings.notion_research_database_id or "").strip()

    if not api_key or api_key.lower().startswith("your_"):
        raise NotionSyncConfigError(
            "NOTION_API_KEY is missing or still a placeholder. "
            "Set it in .env (https://www.notion.so/my-integrations)."
        )
    if not database_id or database_id.lower().startswith("your_"):
        raise NotionSyncConfigError(
            "NOTION_RESEARCH_DATABASE_ID is missing or still a placeholder. "
            "Create a Notion database, share it with your integration, and set the ID in .env."
        )
    database_id = _extract_id_from_input(database_id)
    return api_key, database_id


def _extract_id_from_input(raw: str) -> str:
    cleaned = raw.strip()
    if cleaned.startswith("https://"):
        match = re.search(
            r"([0-9a-fA-F]{32}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})",
            cleaned,
        )
        if match:
            return match.group(1)
    return cleaned


def _normalize_database_id(raw: str) -> str:
    return _extract_id_from_input(raw).replace("-", "")


def _format_uuid_for_api(raw: str) -> str:
    """Prefer dashed UUID for Notion API when input is 32 hex chars."""
    compact = raw.replace("-", "")
    if len(compact) == 32 and re.fullmatch(r"[0-9a-fA-F]{32}", compact):
        return (
            f"{compact[:8]}-{compact[8:12]}-{compact[12:16]}-"
            f"{compact[16:20]}-{compact[20:32]}"
        ).lower()
    return raw.strip()


def parse_notion_resource_id(raw: str) -> tuple[str, str]:
    """Return (compact_id, api_id) for Notion requests."""
    extracted = _extract_id_from_input(raw)
    compact = extracted.replace("-", "").lower()
    api_id = _format_uuid_for_api(extracted)
    return compact, api_id


def _id_candidates(raw: str) -> List[str]:
    """All ID forms to try against Notion API."""
    extracted = _extract_id_from_input(raw)
    compact, dashed = parse_notion_resource_id(extracted)
    out: List[str] = []
    for candidate in (extracted, dashed, compact, raw.strip()):
        if candidate and candidate not in out:
            out.append(candidate)
    return out


def _safe_api_error(exc: Exception) -> str:
    from notion_client.errors import APIResponseError

    if isinstance(exc, APIResponseError):
        code = getattr(exc, "code", "") or "unknown"
        return _notion_error_message(exc) if code == "unauthorized" else f"{code}: {_redact_secrets(str(exc))[:120]}"
    return _redact_secrets(str(exc))[:120]


def _child_database_ids_from_page(client: Any, page_id: str) -> List[str]:
    ids: List[str] = []
    cursor = None
    seen_cursors: set[str] = set()
    for _ in range(20):
        kwargs: Dict[str, Any] = {"block_id": page_id, "page_size": 100}
        if cursor:
            kwargs["start_cursor"] = cursor
        try:
            resp = client.blocks.children.list(**kwargs)
        except Exception:
            break
        for block in resp.get("results") or []:
            if block.get("type") == "child_database" and block.get("id"):
                ids.append(str(block["id"]))
        if not isinstance(resp, dict) or not resp.get("has_more"):
            break
        next_cursor = resp.get("next_cursor")
        if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor
    return ids


def _extract_data_source_ids(database_obj: Dict[str, Any]) -> List[str]:
    ids: List[str] = []
    data_sources = database_obj.get("data_sources")
    if isinstance(data_sources, list):
        for item in data_sources:
            if isinstance(item, dict) and item.get("id"):
                ids.append(str(item["id"]))
            elif isinstance(item, str):
                ids.append(item)
    elif isinstance(data_sources, dict) and data_sources.get("id"):
        ids.append(str(data_sources["id"]))
    # Newer API shapes
    for key in ("data_source", "data_source_id"):
        val = database_obj.get(key)
        if isinstance(val, dict) and val.get("id"):
            ids.append(str(val["id"]))
        elif isinstance(val, str):
            ids.append(val)
    return ids


def probe_notion_resource(client: Any, raw_id: str) -> Dict[str, Any]:
    """Probe database / data_source / page without resolving. For notion-debug."""
    result: Dict[str, Any] = {
        "data_source": {"status": "not_found"},
        "database": {"status": "not_found"},
        "page": {"status": "not_found"},
        "child_databases": {"status": "none", "ids_masked": []},
    }
    resolved_ds_id: Optional[str] = None

    for candidate in _id_candidates(raw_id):
        try:
            obj = client.databases.retrieve(database_id=candidate)
            ds_ids = _extract_data_source_ids(obj)
            resolved_ds_id = ds_ids[0] if ds_ids else None
            result["database"] = {
                "status": "ok",
                "object": obj.get("object"),
                "id_masked": mask_database_id(str(obj.get("id", "")).replace("-", "")),
                "data_sources_count": len(ds_ids),
                "resolved_data_source_id_masked": (
                    mask_database_id(resolved_ds_id.replace("-", "")) if resolved_ds_id else None
                ),
            }
            break
        except Exception as exc:
            result["database"] = {"status": "error", "error": _safe_api_error(exc)}

    ds_probe_ids = [resolved_ds_id] if resolved_ds_id else list(_id_candidates(raw_id))
    for candidate in ds_probe_ids:
        if not candidate:
            continue
        try:
            obj = client.data_sources.retrieve(data_source_id=candidate)
            result["data_source"] = {
                "status": "ok",
                "object": obj.get("object"),
                "id_masked": mask_database_id(str(obj.get("id", "")).replace("-", "")),
            }
            break
        except Exception as exc:
            result["data_source"] = {"status": "error", "error": _safe_api_error(exc)}

    page_id = None
    if result["database"].get("status") == "ok":
        result["page"] = {
            "status": "skipped",
            "reason": "configured ID is a database — page probe not applicable",
        }
    else:
        for candidate in _id_candidates(raw_id):
            try:
                obj = client.pages.retrieve(page_id=candidate)
                if str(obj.get("object", "")).lower() == "page":
                    page_id = str(obj.get("id") or candidate)
                    result["page"] = {
                        "status": "ok",
                        "object": "page",
                        "id_masked": mask_database_id(page_id.replace("-", "")),
                    }
                    break
            except Exception as exc:
                result["page"] = {"status": "error", "error": _safe_api_error(exc)}

    if page_id:
        child_ids = _child_database_ids_from_page(client, page_id)
        if child_ids:
            result["child_databases"] = {
                "status": "found",
                "ids_masked": [mask_database_id(i.replace("-", "")) for i in child_ids],
            }
    return result


def _try_retrieve_data_source(client: Any, raw_id: str) -> Optional[Dict[str, Any]]:
    for candidate in _id_candidates(raw_id):
        try:
            return client.data_sources.retrieve(data_source_id=candidate)
        except Exception:
            continue
    return None


def _try_retrieve_database(client: Any, raw_id: str) -> Optional[Dict[str, Any]]:
    for candidate in _id_candidates(raw_id):
        try:
            return client.databases.retrieve(database_id=candidate)
        except Exception:
            continue
    return None


def _try_retrieve_page(client: Any, raw_id: str) -> Optional[Dict[str, Any]]:
    for candidate in _id_candidates(raw_id):
        try:
            obj = client.pages.retrieve(page_id=candidate)
            if str(obj.get("object", "")).lower() == "page":
                return obj
        except Exception:
            continue
    return None


def _target_from_data_source(data_source_obj: Dict[str, Any], *, masked: str, configured_kind: str) -> NotionSyncTarget:
    ds_id = str(data_source_obj.get("id") or "")
    db_id = data_source_obj.get("database_id")
    return NotionSyncTarget(
        configured_id_masked=masked,
        id_kind=configured_kind,
        sync_parent={"type": "data_source_id", "data_source_id": ds_id},
        query_kind="data_source",
        query_id=ds_id,
        database_id=str(db_id) if db_id else None,
        data_source_id=ds_id,
    )


def _target_from_database(database_obj: Dict[str, Any], *, masked: str, configured_kind: str) -> NotionSyncTarget:
    db_id = str(database_obj.get("id") or "")
    ds_ids = _extract_data_source_ids(database_obj)
    if ds_ids:
        ds_id = ds_ids[0]
        return NotionSyncTarget(
            configured_id_masked=masked,
            id_kind="database_resolved_data_source" if configured_kind == "database" else configured_kind,
            sync_parent={"type": "data_source_id", "data_source_id": ds_id},
            query_kind="data_source",
            query_id=ds_id,
            database_id=db_id,
            data_source_id=ds_id,
        )
    return NotionSyncTarget(
        configured_id_masked=masked,
        id_kind="database_legacy",
        sync_parent={"database_id": db_id},
        query_kind="database",
        query_id=db_id,
        database_id=db_id,
    )


def resolve_notion_target(client: Any, raw_id: str, *, _depth: int = 0) -> NotionSyncTarget:
    """
    Resolve NOTION_RESEARCH_DATABASE_ID to a sync parent.

    Order: database → data_source → page (child_database) → page error.

    Database-first avoids 404s when .env holds a database ID (f18d…) but the code
    mistakenly probes /v1/data_sources/{database_id} first.
    """
    compact, api_id = parse_notion_resource_id(raw_id)
    masked = mask_database_id(compact)

    database_obj = _try_retrieve_database(client, raw_id)
    if database_obj:
        return _target_from_database(database_obj, masked=masked, configured_kind="database")

    data_source_obj = _try_retrieve_data_source(client, raw_id)
    if data_source_obj:
        return _target_from_data_source(data_source_obj, masked=masked, configured_kind="data_source")

    page_obj = _try_retrieve_page(client, raw_id)
    if page_obj and _depth < 2:
        child_db_ids = _child_database_ids_from_page(client, str(page_obj.get("id") or raw_id))
        for child_id in child_db_ids:
            try:
                return resolve_notion_target(client, child_id, _depth=_depth + 1)
            except NotionSyncConfigError:
                continue
        raise NotionSyncConfigError(
            "Configured ID is a page, not a database/data source. "
            "Open the Research Board table, copy the database or data source (collection) ID. "
            "Try NOTION_RESEARCH_DATABASE_ID=7ccd1a89-c32d-400e-95e0-177aa9bd63d7"
        )

    raise NotionSyncConfigError(
        "Could not resolve NOTION_RESEARCH_DATABASE_ID as a Notion database or data source. "
        "Verify the ID, API token, and that the database is shared with your integration. "
        "For newer Notion workspaces use the data source (collection) ID, e.g. "
        "7ccd1a89-c32d-400e-95e0-177aa9bd63d7. Run: python3 main.py notion-debug"
    )


def resolve_notion_sync_target(client: Any, raw_id: str) -> NotionSyncTarget:
    """Alias for resolve_notion_target."""
    return resolve_notion_target(client, raw_id)


def diagnose_notion_token(api_key: str) -> List[str]:
    """Local checks only — does not call Notion. Never returns the raw key."""
    raw = (api_key or "").strip()
    hints: List[str] = []
    if not raw or raw.lower().startswith("your_"):
        hints.append("NOTION_API_KEY is missing or still the .env.example placeholder.")
        return hints
    if raw.startswith(('"', "'")) or " " in raw:
        hints.append("Remove surrounding quotes and spaces from NOTION_API_KEY in .env.")
    compact = raw.replace("-", "")
    if len(compact) in (32, 36) and re.fullmatch(r"[0-9a-fA-F]+", compact):
        hints.append(
            "Value looks like a Notion page/database ID — use the Integration Secret "
            "(starts with ntn_ or secret_), not NOTION_RESEARCH_DATABASE_ID."
        )
    if not (raw.startswith("ntn_") or raw.startswith("secret_")):
        hints.append(
            "Token should start with ntn_ (current) or secret_ (legacy). "
            "Copy Internal Integration Secret from notion.so/my-integrations."
        )
    if len(raw) < 40:
        hints.append("Token seems truncated — paste the full secret on one line.")
    return hints


def _redact_secrets(text: str) -> str:
    redacted = re.sub(r"ntn_[a-zA-Z0-9_\-]{10,}", "ntn_***", text)
    redacted = re.sub(r"sk-[a-zA-Z0-9_\-]{10,}", "sk-***", redacted)
    redacted = re.sub(r"secret[_-]?[a-zA-Z0-9_\-]{12,}", "secret_***", redacted, flags=re.I)
    return redacted


def _notion_error_message(exc: Exception) -> str:
    from notion_client.errors import APIResponseError

    if isinstance(exc, APIResponseError):
        code = getattr(exc, "code", "") or ""
        body = str(exc).lower()
        if code == "unauthorized" or "unauthorized" in body or "invalid" in body and "token" in body:
            return (
                "API token is invalid — regenerate the Internal Integration Secret at "
                "https://www.notion.so/my-integrations and update NOTION_API_KEY in .env "
                "(no quotes, no spaces)."
            )
        if code in ("object_not_found", "restricted_resource") or "object_not_found" in body:
            return (
                "Notion database/data source not found or not shared with your integration. "
                "Open the database in Notion → ••• → Connections → add your integration."
            )
        return _redact_secrets(f"Notion API error ({code or 'unknown'}): {exc}")
    msg = str(exc).lower()
    if "unauthorized" in msg:
        return "Notion token invalid or revoked — check NOTION_API_KEY."
    return _redact_secrets(str(exc))


def mask_database_id(database_id: str) -> str:
    if len(database_id) <= 8:
        return "****"
    return f"{database_id[:4]}…{database_id[-4:]}"


def find_latest_research_board_csv(reports_dir: Optional[Path] = None) -> Optional[Path]:
    base = reports_dir or (_repo_root() / "reports")
    if not base.exists():
        return None
    candidates = sorted(
        base.glob(f"{CSV_EXPORT_PREFIX}_*.csv"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def load_csv_rows(csv_path: Path) -> List[Dict[str, str]]:
    with open(csv_path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        return [dict(row) for row in reader]


def _rich_text_prop(value: Any) -> Optional[Dict[str, Any]]:
    text = str(value or "").strip()
    if not text:
        return None
    if len(text) > RICH_TEXT_MAX:
        text = text[: RICH_TEXT_MAX - 1] + "…"
    return {"rich_text": [{"type": "text", "text": {"content": text}}]}


def _select_prop(value: Any) -> Optional[Dict[str, Any]]:
    name = str(value or "").strip()
    if not name:
        return None
    if len(name) > SELECT_NAME_MAX:
        name = name[:SELECT_NAME_MAX]
    return {"select": {"name": name}}


def _number_prop(value: Any) -> Optional[Dict[str, Any]]:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        num = float(raw)
    except ValueError:
        return None
    return {"number": num}


def _date_prop(value: Any) -> Optional[Dict[str, Any]]:
    raw = str(value or "").strip()
    if not raw:
        return None
    start = raw
    if "T" in raw:
        start = raw.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(start)
            if dt.tzinfo:
                start = dt.replace(tzinfo=None).isoformat(timespec="seconds")
            else:
                start = dt.isoformat(timespec="seconds")
        except ValueError:
            start = raw[:19] if len(raw) >= 19 else raw[:10]
    elif len(raw) >= 10:
        start = raw[:10]
    return {"date": {"start": start}}


def _title_prop(value: Any) -> Optional[Dict[str, Any]]:
    text = str(value or "").strip()
    if not text:
        return None
    if len(text) > RICH_TEXT_MAX:
        text = text[: RICH_TEXT_MAX - 1] + "…"
    return {"title": [{"type": "text", "text": {"content": text}}]}


def row_to_notion_properties(
    row: Dict[str, Any],
    *,
    title_property_name: str = TITLE_PROPERTY,
    notion_property_types: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Map one CSV row to Notion dashboard properties (operational fields only)."""
    props: Dict[str, Any] = {}
    type_map = notion_property_types or {}
    sync_keys = frozenset(DASHBOARD_ROW_SYNC_PROPERTIES)

    title = _title_prop(row.get(CSV_TICKER_FIELD))
    if title:
        props[title_property_name] = title

    for key in SELECT_PROPERTIES:
        if key not in sync_keys:
            continue
        if type_map.get(key) == "rich_text":
            prop = _rich_text_prop(row.get(key))
        else:
            prop = _select_prop(row.get(key))
        if prop:
            props[key] = prop

    for key in NUMBER_PROPERTIES:
        if key not in sync_keys:
            continue
        raw = row.get(key)
        if key == "source_confidence_score" and not str(raw or "").strip():
            raw = row.get("source_confidence_label")
        prop = _number_prop(raw)
        if prop:
            props[key] = prop

    for key in RICH_TEXT_PROPERTIES:
        if key not in sync_keys:
            continue
        prop = _rich_text_prop(row.get(key))
        if prop:
            props[key] = prop

    if CSV_DATE_FIELD in sync_keys:
        date_prop = _date_prop(row.get(CSV_DATE_FIELD))
        if date_prop:
            props[DATE_PROPERTY] = date_prop

    return props


def _date_filter_value(generated_at: str) -> str:
    raw = (generated_at or "").strip()
    if not raw:
        return ""
    if "T" in raw:
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return dt.date().isoformat()
        except ValueError:
            return raw[:10]
    return raw[:10]


def find_dashboard_page_for_ticker(
    client: Any,
    target: NotionSyncTarget,
    *,
    ticker: str,
    title_property_name: str = TITLE_PROPERTY,
) -> Optional[str]:
    """Return the newest dashboard row page id for a ticker (by generated_at desc)."""
    ticker = (ticker or "").strip().upper()
    if not ticker:
        return None

    filter_body: Dict[str, Any] = {
        "property": title_property_name,
        "title": {"equals": ticker},
    }
    sorts = [{"property": DATE_PROPERTY, "direction": "descending"}]
    try:
        if target.query_kind == "data_source":
            resp = client.data_sources.query(
                data_source_id=target.query_id,
                filter=filter_body,
                sorts=sorts,
                page_size=1,
            )
        else:
            resp = client.databases.query(
                database_id=target.query_id,
                filter=filter_body,
                sorts=sorts,
                page_size=1,
            )
        pages = resp.get("results") or []
        if not pages:
            return None
        return pages[0].get("id")
    except Exception:
        return None


def page_exists_in_sync_target(
    client: Any,
    target: NotionSyncTarget,
    *,
    ticker: str,
    generated_at: str,
    title_property_name: str = TITLE_PROPERTY,
) -> bool:
    """Return True if a page with same ticker title + generated_at date exists."""
    ticker = (ticker or "").strip()
    date_val = _date_filter_value(generated_at)
    if not ticker or not date_val:
        return False

    filter_body: Dict[str, Any] = {
        "and": [
            {"property": title_property_name, "title": {"equals": ticker}},
            {"property": DATE_PROPERTY, "date": {"equals": date_val}},
        ]
    }
    try:
        if target.query_kind == "data_source":
            resp = client.data_sources.query(
                data_source_id=target.query_id,
                filter=filter_body,
                page_size=1,
            )
        else:
            resp = client.databases.query(
                database_id=target.query_id,
                filter=filter_body,
                page_size=1,
            )
        return bool(resp.get("results"))
    except Exception:
        return False


def page_exists_in_database(
    client: Any,
    database_id: str,
    *,
    ticker: str,
    generated_at: str,
) -> bool:
    """Backward-compatible wrapper — assumes legacy database query."""
    target = NotionSyncTarget(
        configured_id_masked=mask_database_id(database_id.replace("-", "")),
        id_kind="database_legacy",
        sync_parent={"type": "database_id", "database_id": database_id},
        query_kind="database",
        query_id=database_id,
        database_id=database_id,
    )
    return page_exists_in_sync_target(
        client, target, ticker=ticker, generated_at=generated_at
    )


def _create_notion_client(api_key: str) -> Any:
    from notion_client import Client

    return Client(auth=api_key, notion_version=NOTION_API_VERSION)


def _create_page_in_target(client: Any, target: NotionSyncTarget, props: Dict[str, Any]) -> Any:
    """Create a Notion page under resolved sync parent."""
    if target.query_kind == "data_source" and not hasattr(client, "data_sources"):
        raise NotionSyncConfigError(
            "Upgrade notion-client or use legacy database ID."
        )
    try:
        return client.pages.create(parent=target.sync_parent, properties=props)
    except AttributeError as exc:
        if target.query_kind == "data_source":
            raise NotionSyncConfigError(
                "Upgrade notion-client or use legacy database ID."
            ) from exc
        raise
    except Exception as exc:
        msg = str(exc).lower()
        if target.query_kind == "data_source" and "data_source" in msg:
            raise NotionSyncConfigError(
                "Upgrade notion-client or use legacy database ID."
            ) from exc
        raise


def validate_notion_database(client: Any, database_id: str) -> NotionSyncTarget:
    """Resolve and validate NOTION_RESEARCH_DATABASE_ID (database or data source)."""
    try:
        return resolve_notion_sync_target(client, database_id)
    except NotionSyncConfigError:
        raise
    except Exception as exc:
        raise NotionSyncConfigError(_notion_error_message(exc)) from exc


def _row_display_score(row: Dict[str, Any]) -> float:
    total = 0.0
    count = 0
    for key in ("fundamentals_score", "technical_score", "catalyst_score"):
        raw = str(row.get(key) or "").strip()
        if raw:
            try:
                total += float(raw)
                count += 1
            except ValueError:
                pass
    return total / count if count else 0.0


def dedupe_rows_by_ticker(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Keep one row per ticker — prefer highest display score; tie-break by first occurrence.
    """
    best: Dict[str, Dict[str, Any]] = {}
    order: Dict[str, int] = {}
    for idx, row in enumerate(rows):
        ticker = str(row.get(TITLE_PROPERTY) or "").strip().upper()
        if not ticker:
            continue
        score = _row_display_score(row)
        if ticker not in best:
            best[ticker] = row
            order[ticker] = idx
            continue
        prev_score = _row_display_score(best[ticker])
        if score > prev_score or (score == prev_score and idx < order[ticker]):
            best[ticker] = row
            order[ticker] = idx
    return [best[t] for t in sorted(best.keys(), key=lambda k: order[k])]


def sync_research_board_csv(
    csv_path: Path,
    *,
    dry_run: bool = False,
    limit: Optional[int] = None,
    dedupe_ticker: bool = False,
    only_active: bool = False,
    client: Optional[Any] = None,
    api_key: Optional[str] = None,
    database_id: Optional[str] = None,
) -> SyncResult:
    """
    Sync CSV rows to Notion. Skips duplicates (ticker + generated_at date).
    Does not update existing pages.
    """
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"Research Board CSV not found: {path}")

    key, db_id = api_key, database_id
    if not key or not db_id:
        key, db_id = load_notion_config()

    rows = load_csv_rows(path)
    original_count = len(rows)
    if only_active:
        from src.integrations.notion_sync_status import filter_rows_only_active

        rows = filter_rows_only_active(rows)
    if dedupe_ticker:
        rows = dedupe_rows_by_ticker(rows)
    if limit is not None and limit > 0:
        rows = rows[:limit]

    tickers = [str(r.get(TITLE_PROPERTY) or "").strip() for r in rows if r.get(TITLE_PROPERTY)]

    result = SyncResult(
        csv_path=str(path),
        database_id_masked=mask_database_id(db_id),
        dry_run=dry_run,
        total_rows=len(rows),
        original_row_count=original_count,
        deduped_row_count=len(rows),
        tickers_to_sync=tickers,
    )

    if dry_run:
        properties_list = [row_to_notion_properties(row) for row in rows]
        result.preview_properties = properties_list[:3]
        result.created = len(rows)
        return result

    notion = client or _create_notion_client(key)
    from src.integrations.notion_sync_schema import require_valid_schema_for_live_sync

    schema_result = require_valid_schema_for_live_sync(
        client=notion,
        api_key=key,
        database_id=db_id,
        csv_path=path,
    )
    title_property_name = schema_result.title_property_name or TITLE_PROPERTY
    notion_property_types = schema_result.notion_property_types

    try:
        target = validate_notion_database(notion, db_id)
    except NotionSyncConfigError:
        raise
    except Exception as exc:
        raise NotionSyncConfigError(_notion_error_message(exc)) from exc

    result.sync_parent_label = target.sync_parent_label()
    result.id_kind = target.id_kind

    for row in rows:
        props = row_to_notion_properties(
            row,
            title_property_name=title_property_name,
            notion_property_types=notion_property_types,
        )
        ticker = str(row.get(TITLE_PROPERTY) or "").strip().upper()
        generated_at = str(row.get(DATE_PROPERTY) or "").strip()
        if ticker:
            row[TITLE_PROPERTY] = ticker

        if not ticker:
            result.failed += 1
            result.errors.append("Row missing ticker — skipped")
            continue

        if not props.get(title_property_name):
            result.failed += 1
            result.errors.append(f"{ticker}: could not build title property")
            continue

        try:
            if page_exists_in_sync_target(
                notion,
                target,
                ticker=ticker,
                generated_at=generated_at,
                title_property_name=title_property_name,
            ):
                result.skipped += 1
                continue
            _create_page_in_target(notion, target, props)
            result.created += 1
        except Exception as exc:
            result.failed += 1
            msg = f"{ticker}: {_notion_error_message(exc)}"
            if len(result.errors) < 10:
                result.errors.append(msg)

    return result


def format_sync_console(result: SyncResult) -> str:
    lines = [
        "",
        "NOTION RESEARCH BOARD SYNC",
        f"CSV: {result.csv_path}",
        f"Configured ID: {result.database_id_masked}",
    ]
    if result.sync_parent_label:
        lines.append(f"Sync parent: {result.sync_parent_label}")
    if result.id_kind:
        lines.append(f"ID kind: {result.id_kind}")
    if result.original_row_count and result.original_row_count != result.total_rows:
        lines.append(f"Original rows: {result.original_row_count}")
        lines.append(f"Deduped rows: {result.deduped_row_count}")
    else:
        lines.append(f"Rows in file: {result.total_rows}")
    if result.tickers_to_sync:
        preview = ", ".join(result.tickers_to_sync[:12])
        suffix = "…" if len(result.tickers_to_sync) > 12 else ""
        lines.append(f"Tickers to sync: {preview}{suffix}")
    if result.dry_run:
        lines.append("Mode: DRY RUN (no pages created)")
        lines.append(f"Would sync: {result.created} row(s)")
        if result.preview_properties:
            lines.append("Preview (first payload summaries):")
            for i, props in enumerate(result.preview_properties[:3], 1):
                title_block = props.get(TITLE_PROPERTY) or props.get("Name") or {}
                title = ""
                if isinstance(title_block, dict):
                    title_arr = title_block.get("title") or []
                    if title_arr:
                        title = title_arr[0].get("text", {}).get("content", "")
                lines.append(f"  [{i}] {title or 'row'} — {json.dumps(props, default=str)[:400]}")
    else:
        lines.append("Mode: LIVE")
        lines.append(f"Created: {result.created}")
        lines.append(f"Skipped (duplicate): {result.skipped}")
        lines.append(f"Failed: {result.failed}")
        if result.duplicate_warning and result.created:
            lines.append(
                "Note: Re-sync without duplicate match may create extra rows. "
                "Duplicates are skipped when ticker + generated_at date already exist."
            )
    if result.errors:
        lines.append("Errors:")
        for err in result.errors[:5]:
            lines.append(f"  · {err}")
    return "\n".join(lines)
