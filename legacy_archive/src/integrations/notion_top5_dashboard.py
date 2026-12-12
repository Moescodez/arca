"""
PD1F — Sync Top 5 Research Candidates page to Notion Command Center.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.integrations.notion_research_board_sync import (
    NotionSyncConfigError,
    _create_notion_client,
    load_notion_config,
)
from src.integrations.notion_ticker_research_pages import _dashboard_page_id
from src.integrations.notion_weekly_brief import find_existing_brief_page
from src.pro_dashboard.top5_dashboard import format_top5_markdown, write_top5_dashboard

TOP5_PAGE_TITLE = "Top 5 Research Candidates"
COMMAND_CENTER_TITLE = "Research Analyst Network — Command Center"


@dataclass
class Top5NotionSyncResult:
    dry_run: bool
    page_title: str
    page_id: Optional[str] = None
    page_url: Optional[str] = None
    created: bool = False
    updated: bool = False
    duplicate_found: bool = False
    message: str = ""
    errors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "page_title": self.page_title,
            "page_id": self.page_id,
            "page_url": self.page_url,
            "created": self.created,
            "updated": self.updated,
            "duplicate_found": self.duplicate_found,
            "message": self.message,
            "errors": self.errors,
        }


def _resolve_command_center_parent(client: Any, dashboard_id: str, *, dry_run: bool) -> Optional[str]:
    existing = find_existing_brief_page(client, dashboard_id, COMMAND_CENTER_TITLE)
    if existing:
        return existing
    if dry_run:
        return None
    created = client.pages.create(
        parent={"type": "page_id", "page_id": dashboard_id},
        properties={"title": {"title": [{"type": "text", "text": {"content": COMMAND_CENTER_TITLE}}]}},
    )
    return created.get("id")


def sync_top5_dashboard_to_notion(
    *,
    dry_run: bool = True,
    top_n: int = 5,
) -> Top5NotionSyncResult:
    payload = write_top5_dashboard(top_n=top_n)
    markdown = format_top5_markdown(payload, {"handles": payload.get("source_handles") or {}})
    result = Top5NotionSyncResult(dry_run=dry_run, page_title=TOP5_PAGE_TITLE)

    if dry_run:
        result.message = f"Would sync Top 5 page ({len(markdown)} chars) from {payload.get('md_path')}"
        return result

    try:
        api_key, _ = load_notion_config()
        client = _create_notion_client(api_key)
        dashboard_id = _dashboard_page_id()
        parent_id = _resolve_command_center_parent(client, dashboard_id, dry_run=False)
        if not parent_id:
            result.errors.append("Command Center parent not found")
            result.message = "Failed — no parent page"
            return result

        existing = find_existing_brief_page(client, parent_id, TOP5_PAGE_TITLE)
        if existing:
            result.duplicate_found = True
            result.page_id = existing
            try:
                client.pages.update(page_id=existing, markdown=markdown)
            except (TypeError, AttributeError):
                from src.integrations.notion_agent_handoff import _append_markdown_body, _clear_page_blocks

                _clear_page_blocks(client, existing)
                _append_markdown_body(client, existing, markdown)
            result.updated = True
            result.message = "Top 5 page updated"
        else:
            created = client.pages.create(
                parent={"type": "page_id", "page_id": parent_id},
                properties={
                    "title": {"title": [{"type": "text", "text": {"content": TOP5_PAGE_TITLE}}]}
                },
                markdown=markdown,
            )
            result.page_id = created.get("id")
            result.created = True
            result.message = "Top 5 page created"
        if result.page_id:
            result.page_url = f"https://www.notion.so/{result.page_id.replace('-', '')}"
    except NotionSyncConfigError as exc:
        result.errors.append(str(exc))
        result.message = f"Notion config error: {exc}"
    except Exception as exc:
        result.errors.append(str(exc))
        result.message = f"Sync failed: {exc}"

    return result


def format_top5_notion_console(result: Top5NotionSyncResult) -> str:
    mode = "dry-run" if result.dry_run else "live"
    return f"Top 5 Notion sync ({mode}): {result.message}"
