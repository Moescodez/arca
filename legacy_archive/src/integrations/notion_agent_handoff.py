"""
Agent Handoff page — shared inbox for Cursor Agent + Notion AI.

Creates/updates a structured page under the Research Analyst Network dashboard
with health, inventory, inspect, organizer manifest, and apply contract sections.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.integrations.notion_dashboard_organizer import (
    _load_dashboard_page_id,
    explain_notion_apply_contract,
    format_notion_dashboard_inventory_console,
    format_notion_page_inspect_console,
    inspect_notion_page,
    organize_notion_dashboard,
)
from src.integrations.notion_health import (
    build_notion_health_report,
    format_notion_health_console as _fmt_health,
)
from src.integrations.notion_research_board_sync import (
    NotionSyncConfigError,
    _create_notion_client,
    load_notion_config,
)
from src.integrations.notion_weekly_brief import find_existing_brief_page

HANDOFF_PAGE_TITLE = "Agent Handoff — Notion Cleanup"
DEFAULT_UNTITLED_PAGE_ID = "9e2940d3-f38f-4303-bb15-2fc23871737a"

PROTECTED_ASSETS = [
    "Live sync database f18d8e7f… / data source 0eeb2190… (NOTION_RESEARCH_DATABASE_ID)",
    "Embedded Research Board Sync f6928501… (dashboard child_database)",
    "Research Board, Quartr Notes, PLTR Driver Universe",
    "Daily Command Center, Professional Operations Manual, instruction pages",
]


@dataclass
class HandoffSnapshot:
    generated_at: str
    health_console: str = ""
    inventory_console: str = ""
    inspect_console: str = ""
    organize_summary: Dict[str, Any] = field(default_factory=dict)
    apply_contract: str = ""
    errors: List[str] = field(default_factory=list)

    def to_markdown(self) -> str:
        org = self.organize_summary
        lines = [
            "# Agent Handoff — Notion Cleanup",
            "",
            "> Shared inbox: **Cursor Agent** writes CLI results · **Notion AI** fills verdicts in §6",
            "",
            f"**Last engine sync:** {self.generated_at} (UTC)",
            "",
            "**Overall status:** `HOLD` ← Notion AI updates after review",
            "",
            "---",
            "",
            "## 1) Connection Health",
            "",
            "```text",
            self.health_console.strip() or "(not collected)",
            "```",
            "",
            "## 2) Dashboard Inventory",
            "",
            "```text",
            self.inventory_console.strip() or "(not collected)",
            "```",
            "",
            "## 3) Untitled Page Inspect",
            "",
            "```text",
            self.inspect_console.strip() or "(not collected)",
            "```",
            "",
            "## 4) Organizer Manifest Summary",
            "",
            f"- dry_run: `{org.get('dry_run', True)}`",
            f"- section_page_ids: `{len(org.get('section_page_ids') or {})}` found",
            f"- section_pages_missing: `{org.get('section_pages_missing', False)}`",
            f"- to_archive: `{len(org.get('to_archive') or [])}`",
            f"- needs_approval: `{len(org.get('needs_approval') or [])}`",
            f"- do_not_touch: `{len(org.get('do_not_touch') or [])}`",
            f"- linked databases: `{len(org.get('duplicate_databases') or [])}`",
            "",
            "Sample do_not_touch:",
        ]
        for title in (org.get("do_not_touch") or [])[:6]:
            lines.append(f"- {title}")
        if org.get("needs_approval"):
            lines.append("")
            lines.append("needs_approval:")
            for item in org["needs_approval"][:6]:
                if isinstance(item, dict):
                    lines.append(f"- {item.get('title', item)}")
                else:
                    lines.append(f"- {item}")
        if self.errors:
            lines.extend(["", "**Engine errors:**"])
            for err in self.errors:
                lines.append(f"- {err}")
        lines.extend(
            [
                "",
                "## 5) Apply Safety Contract",
                "",
                "```text",
                self.apply_contract.strip() or "(not collected)",
                "```",
                "",
                "## 6) Verdicts (Notion AI fills in)",
                "",
                "### Untitled page",
                "- [ ] Safe to archive (empty clutter)",
                "- [ ] Needs manual check",
                "- **Notes:**",
                "",
                "### Apply `--notion`",
                "- [ ] HOLD",
                "- [ ] GO — bootstrap section sub-pages only",
                "- [ ] GO — bootstrap + move archives",
                "- **Notes:**",
                "",
                "## 7) Protected Assets (never delete without explicit approval)",
                "",
            ]
        )
        for asset in PROTECTED_ASSETS:
            lines.append(f"- {asset}")
        lines.extend(
            [
                "",
                "---",
                "",
                "### Commands to refresh this page",
                "",
                "```bash",
                "cd ~/soxl_ultimate",
                "python3 main.py notion-agent-handoff --sync",
                "```",
                "",
            ]
        )
        return "\n".join(lines)


@dataclass
class HandoffSyncResult:
    dry_run: bool
    title: str = HANDOFF_PAGE_TITLE
    parent_page_id: Optional[str] = None
    page_id: Optional[str] = None
    page_url: Optional[str] = None
    created: bool = False
    updated: bool = False
    message: str = ""
    snapshot: Optional[HandoffSnapshot] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "title": self.title,
            "parent_page_id": self.parent_page_id,
            "page_id": self.page_id,
            "page_url": self.page_url,
            "created": self.created,
            "updated": self.updated,
            "message": self.message,
        }


def collect_handoff_snapshot(
    *,
    inspect_page_id: Optional[str] = None,
) -> HandoffSnapshot:
    """Gather read-only CLI outputs for the handoff page."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    snap = HandoffSnapshot(generated_at=now)

    try:
        health = build_notion_health_report(canary_write=False)
        snap.health_console = _fmt_health(health)
        if health.get("token_error"):
            snap.errors.append(str(health["token_error"]))
    except Exception as exc:
        snap.errors.append(f"health: {exc}")

    try:
        notion = organize_notion_dashboard(dry_run=True)
        snap.inventory_console = format_notion_dashboard_inventory_console(
            notion.dashboard_inventory,
            dashboard_page_id=notion.dashboard_page_id,
        )
        snap.organize_summary = notion.to_dict()
        snap.apply_contract = explain_notion_apply_contract(notion)
        snap.errors.extend(notion.errors[:5])
    except Exception as exc:
        snap.errors.append(f"organize: {exc}")

    pid = (inspect_page_id or DEFAULT_UNTITLED_PAGE_ID).strip()
    try:
        snap.inspect_console = format_notion_page_inspect_console(inspect_notion_page(pid))
    except Exception as exc:
        snap.errors.append(f"inspect: {exc}")

    return snap


def _clear_page_blocks(client: Any, page_id: str) -> None:
    cursor = None
    while True:
        kwargs: Dict[str, Any] = {"block_id": page_id, "page_size": 100}
        if cursor:
            kwargs["start_cursor"] = cursor
        resp = client.blocks.children.list(**kwargs)
        for block in resp.get("results") or []:
            bid = block.get("id")
            if bid:
                try:
                    client.blocks.delete(block_id=bid)
                except Exception:
                    pass
        if not resp.get("has_more"):
            break
        cursor = resp.get("next_cursor")


def _chunk_rich_text(text: str, limit: int = 1800) -> List[str]:
    if len(text) <= limit:
        return [text]
    chunks: List[str] = []
    start = 0
    while start < len(text):
        chunks.append(text[start : start + limit])
        start += limit
    return chunks


def _append_markdown_body(client: Any, page_id: str, markdown: str) -> None:
    """Append handoff markdown as Notion blocks (fallback when pages.update markdown unavailable)."""
    children: List[Dict[str, Any]] = []
    for line in markdown.splitlines():
        if not line.strip():
            continue
        if line.startswith("# "):
            children.append(
                {
                    "object": "block",
                    "type": "heading_1",
                    "heading_1": {
                        "rich_text": [{"type": "text", "text": {"content": line[2:].strip()[:2000]}}]
                    },
                }
            )
        elif line.startswith("## "):
            children.append(
                {
                    "object": "block",
                    "type": "heading_2",
                    "heading_2": {
                        "rich_text": [{"type": "text", "text": {"content": line[3:].strip()[:2000]}}]
                    },
                }
            )
        elif line.startswith("### "):
            children.append(
                {
                    "object": "block",
                    "type": "heading_3",
                    "heading_3": {
                        "rich_text": [{"type": "text", "text": {"content": line[4:].strip()[:2000]}}]
                    },
                }
            )
        elif line.startswith("```"):
            continue
        elif line.startswith("- [ ]"):
            children.append(
                {
                    "object": "block",
                    "type": "to_do",
                    "to_do": {
                        "rich_text": [{"type": "text", "text": {"content": line[5:].strip()[:2000]}}],
                        "checked": False,
                    },
                }
            )
        elif line.startswith("- "):
            children.append(
                {
                    "object": "block",
                    "type": "bulleted_list_item",
                    "bulleted_list_item": {
                        "rich_text": [{"type": "text", "text": {"content": line[2:].strip()[:2000]}}]
                    },
                }
            )
        else:
            for chunk in _chunk_rich_text(line):
                children.append(
                    {
                        "object": "block",
                        "type": "paragraph",
                        "paragraph": {
                            "rich_text": [{"type": "text", "text": {"content": chunk}}]
                        },
                    }
                )
        if len(children) >= 90:
            client.blocks.children.append(block_id=page_id, children=children)
            children = []
    if children:
        client.blocks.children.append(block_id=page_id, children=children)


def sync_agent_handoff_to_notion(
    *,
    dry_run: bool = True,
    inspect_page_id: Optional[str] = None,
    parent_page_id: Optional[str] = None,
) -> HandoffSyncResult:
    """Create or update the Agent Handoff page under the dashboard."""
    parent = parent_page_id or _load_dashboard_page_id()
    result = HandoffSyncResult(dry_run=dry_run, parent_page_id=parent)
    snapshot = collect_handoff_snapshot(inspect_page_id=inspect_page_id)
    result.snapshot = snapshot
    body = snapshot.to_markdown()

    if dry_run:
        result.message = "Dry run — handoff markdown built (use --sync to write to Notion)."
        return result

    try:
        api_key, _ = load_notion_config()
    except NotionSyncConfigError as exc:
        result.message = str(exc)
        return result

    client = _create_notion_client(api_key)
    existing = find_existing_brief_page(client, parent, HANDOFF_PAGE_TITLE)

    try:
        if existing:
            try:
                client.pages.update(page_id=existing, markdown=body[:95000])
                result.updated = True
            except (TypeError, AttributeError):
                _clear_page_blocks(client, existing)
                _append_markdown_body(client, existing, body)
                result.updated = True
            except Exception:
                _clear_page_blocks(client, existing)
                _append_markdown_body(client, existing, body)
                result.updated = True
            result.page_id = existing
        else:
            created = client.pages.create(
                parent={"type": "page_id", "page_id": parent},
                icon={"type": "emoji", "emoji": "🤝"},
                properties={
                    "title": {
                        "title": [{"type": "text", "text": {"content": HANDOFF_PAGE_TITLE}}]
                    }
                },
                markdown=body[:95000],
            )
            result.page_id = created.get("id")
            result.created = True
        if result.page_id:
            result.page_url = f"https://www.notion.so/{result.page_id.replace('-', '')}"
        result.message = "Handoff page synced to Notion."
    except Exception as exc:
        result.message = f"Notion sync failed: {exc}"

    return result


def format_handoff_console(result: HandoffSyncResult) -> str:
    lines = [
        "",
        "NOTION AGENT HANDOFF",
        f"Title: {result.title}",
        f"Parent dashboard: {result.parent_page_id or 'n/a'}",
        f"Mode: {'DRY RUN' if result.dry_run else 'SYNC'}",
        f"Message: {result.message}",
    ]
    if result.page_url:
        lines.append(f"Page URL: {result.page_url}")
    if result.snapshot:
        lines.append(f"Snapshot at: {result.snapshot.generated_at} UTC")
        if result.snapshot.errors:
            lines.append("Snapshot errors:")
            for err in result.snapshot.errors[:5]:
                lines.append(f"  · {err}")
    return "\n".join(lines)
