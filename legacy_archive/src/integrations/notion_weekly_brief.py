"""
Create weekly research brief pages in Notion (research-only).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from src.integrations.notion_research_board_sync import (
    NotionSyncConfigError,
    _create_notion_client,
    load_notion_config,
    parse_notion_resource_id,
)

DEFAULT_DASHBOARD_PAGE_ID = "5b6f1271437f4a6fa498110c2bb36cb7"


@dataclass
class NotionBriefResult:
    dry_run: bool
    title: str
    parent_page_id: str
    page_id: Optional[str] = None
    page_url: Optional[str] = None
    duplicate_found: bool = False
    created: bool = False
    message: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "title": self.title,
            "parent_page_id": self.parent_page_id,
            "page_id": self.page_id,
            "page_url": self.page_url,
            "duplicate_found": self.duplicate_found,
            "created": self.created,
            "message": self.message,
        }


def _dashboard_page_id(override: Optional[str] = None) -> str:
    import os

    raw = (override or os.getenv("NOTION_DASHBOARD_PAGE_ID") or DEFAULT_DASHBOARD_PAGE_ID).strip()
    compact, api_id = parse_notion_resource_id(raw)
    return api_id


def _normalize_title(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def find_existing_brief_page(
    client: Any,
    parent_id: str,
    title: str,
) -> Optional[str]:
    cursor = None
    target = _normalize_title(title)
    while True:
        kwargs: Dict[str, Any] = {"block_id": parent_id, "page_size": 100}
        if cursor:
            kwargs["start_cursor"] = cursor
        resp = client.blocks.children.list(**kwargs)
        for block in resp.get("results") or []:
            if block.get("type") != "child_page":
                continue
            pid = block.get("id")
            if not pid:
                continue
            try:
                page = client.pages.retrieve(page_id=pid)
            except Exception:
                continue
            props = page.get("properties") or {}
            for key in ("title", "Name"):
                if key not in props:
                    continue
                arr = props[key].get("title") or []
                page_title = "".join(
                    t.get("plain_text") or t.get("text", {}).get("content", "") for t in arr
                ).strip()
                if _normalize_title(page_title) == target:
                    return pid
        if not resp.get("has_more"):
            break
        cursor = resp.get("next_cursor")
    return None


def sync_weekly_brief_to_notion(
    *,
    title: str,
    markdown_body: str,
    dry_run: bool = True,
    force: bool = False,
    parent_page_id: Optional[str] = None,
) -> NotionBriefResult:
    parent = _dashboard_page_id(parent_page_id)
    result = NotionBriefResult(dry_run=dry_run, title=title, parent_page_id=parent)

    try:
        api_key, _ = load_notion_config()
    except NotionSyncConfigError as exc:
        result.message = str(exc)
        return result

    client = _create_notion_client(api_key)
    existing = find_existing_brief_page(client, parent, title)
    if existing and not force:
        result.duplicate_found = True
        result.page_id = existing
        result.page_url = f"https://www.notion.so/{existing.replace('-', '')}"
        result.message = "Weekly brief already exists for this week — use --force to create another version."
        return result

    if dry_run:
        result.message = f"Would create page under dashboard {parent[:8]}…"
        return result

    page_title = title
    if existing and force:
        from datetime import datetime

        page_title = f"{title} (v{datetime.now().strftime('%H%M')})"

    try:
        created = client.pages.create(
            parent={"type": "page_id", "page_id": parent},
            icon={"type": "emoji", "emoji": "📊"},
            properties={
                "title": {"title": [{"type": "text", "text": {"content": page_title[:200]}}]}
            },
            markdown=markdown_body[:95000],
        )
        pid = created.get("id", "")
        result.page_id = pid
        result.page_url = f"https://www.notion.so/{pid.replace('-', '')}"
        result.created = True
        result.message = "Weekly brief page created."
    except Exception as exc:
        result.message = f"Notion create failed: {exc}"

    return result
