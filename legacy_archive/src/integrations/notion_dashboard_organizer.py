"""
Notion dashboard Reports section organizer — move pages, never delete.

Requires NOTION_API_KEY. Optional: NOTION_DASHBOARD_PAGE_ID (parent workspace page).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from src.integrations.notion_research_board_sync import (
    NotionSyncConfigError,
    _create_notion_client,
    _extract_id_from_input,
    _format_uuid_for_api,
    load_notion_config,
    mask_database_id,
)

# Block types that may contain nested child_page / child_database blocks.
_NESTABLE_BLOCK_TYPES: Tuple[str, ...] = (
    "toggle",
    "heading_1",
    "heading_2",
    "heading_3",
    "column_list",
    "column",
    "bulleted_list_item",
    "numbered_list_item",
    "callout",
    "synced_block",
)

# Section titles (create under dashboard if missing when --apply)
SECTION_TITLES = {
    "active": "Current / Active Reports",
    "weekly": "Weekly Validation Reports",
    "system": "System / Operations Reports",
    "old": "Old / Archived Reports",
    "reference": "Reference / Platform Instructions",
}

DO_NOT_TOUCH_TITLE_PATTERNS: Tuple[str, ...] = (
    r"research board sync",
    r"engine rows",
    r"^research board$",
    r"quartr notes",
    r"pltr driver",
    r"daily command center",
    r"notion sync",
    r"professional operations manual",
    r"live research board",
    r"manual review",
    r"command center",
    r"current / active reports",
    r"weekly validation reports",
    r"system / operations reports",
    r"old / archived reports",
    r"reference / platform instructions",
)

ACTIVE_TITLE_PATTERNS: Tuple[str, ...] = (
    r"research board export",
    r"research session",
    r"validation lab",
    r"data intelligence",
    r"security audit",
    r"professional release",
    r"final release",
    r"backend lock",
)

WEEKLY_TITLE_PATTERNS: Tuple[str, ...] = (
    r"validation.summary",
    r"validation lab report",
    r"backtest",
    r"cost.model",
    r"regime.diagnostic",
    r"edge.discovery",
    r"failure.analysis",
    r"rule.suggestion",
    r"walk.forward",
    r"strategy.attribution",
)

SYSTEM_TITLE_PATTERNS: Tuple[str, ...] = (
    r"system.health",
    r"system check",
    r"doctor",
    r"project.status",
    r"release.status",
    r"data.status",
    r"data intelligence",
)

OLD_TITLE_PATTERNS: Tuple[str, ...] = (
    r"\bv1\b",
    r"\bv2\b",
    r"\bv3\b",
    r"\bv4\b",
    r"master build",
    r"old release",
    r"archived",
    r"system_health",
)


def _title(page: Dict[str, Any]) -> str:
    props = page.get("properties") or {}
    for key in ("title", "Name", "name"):
        if key not in props:
            continue
        arr = props[key].get("title") or props[key].get("rich_text") or []
        if arr:
            return "".join(
                t.get("plain_text") or t.get("text", {}).get("content", "")
                for t in arr
            ).strip()
    return ""


def _normalize_title(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _matches_any(title: str, patterns: Sequence[str]) -> bool:
    t = _normalize_title(title)
    return any(re.search(p, t, re.I) for p in patterns)


def _classify_page_title(title: str) -> str:
    if _matches_any(title, DO_NOT_TOUCH_TITLE_PATTERNS):
        return "do_not_touch"
    if _matches_any(title, OLD_TITLE_PATTERNS) or title.lower().startswith("archived duplicate"):
        return "old"
    if _matches_any(title, ACTIVE_TITLE_PATTERNS):
        return "active"
    if _matches_any(title, WEEKLY_TITLE_PATTERNS):
        return "weekly"
    if _matches_any(title, SYSTEM_TITLE_PATTERNS):
        return "system"
    if "report" in _normalize_title(title):
        return "review"
    if not title or title.lower() in ("untitled", "(untitled)"):
        return "review"
    return "review"


@dataclass
class PageAction:
    page_id: str
    title: str
    action: str  # keep | move | rename_archive | review
    target_section: str
    reason: str


@dataclass
class DashboardBlockEntry:
    block_id: str
    block_type: str
    title: str
    parent_label: str
    depth: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "block_id_masked": mask_database_id(self.block_id.replace("-", "")),
            "block_type": self.block_type,
            "title": self.title,
            "parent_label": self.parent_label,
            "depth": self.depth,
        }


@dataclass
class NotionOrganizeResult:
    dry_run: bool
    dashboard_page_id: Optional[str] = None
    section_page_ids: Dict[str, str] = field(default_factory=dict)
    section_pages_missing: bool = False
    bootstrap_sections_on_apply: bool = False
    dashboard_inventory: List[DashboardBlockEntry] = field(default_factory=list)
    kept_visible: List[PageAction] = field(default_factory=list)
    to_archive: List[PageAction] = field(default_factory=list)
    needs_approval: List[PageAction] = field(default_factory=list)
    do_not_touch: List[str] = field(default_factory=list)
    broken_links: List[str] = field(default_factory=list)
    duplicate_databases: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "dashboard_page_id": self.dashboard_page_id,
            "section_page_ids": self.section_page_ids,
            "section_pages_missing": self.section_pages_missing,
            "bootstrap_sections_on_apply": self.bootstrap_sections_on_apply,
            "dashboard_inventory": [e.to_dict() for e in self.dashboard_inventory],
            "kept_visible": [p.__dict__ for p in self.kept_visible],
            "to_archive": [p.__dict__ for p in self.to_archive],
            "needs_approval": [p.__dict__ for p in self.needs_approval],
            "do_not_touch": self.do_not_touch,
            "broken_links": self.broken_links,
            "duplicate_databases": self.duplicate_databases,
            "errors": self.errors,
        }


def _load_dashboard_page_id() -> Optional[str]:
    import os

    raw = (os.getenv("NOTION_DASHBOARD_PAGE_ID") or "").strip()
    if not raw:
        # User-provided parent dashboard page from prior conversation
        raw = "5b6f1271437f4a6fa498110c2bb36cb7"
    if not raw:
        return None
    return _format_uuid_for_api(_extract_id_from_input(raw))


def _block_title(block: Dict[str, Any]) -> str:
    btype = str(block.get("type") or "")
    payload = block.get(btype) if btype else {}
    if not isinstance(payload, dict):
        return btype or "block"
    if btype == "child_page":
        return str(payload.get("title") or "Untitled")
    if btype == "child_database":
        return str(payload.get("title") or "Untitled database")
    rich = payload.get("rich_text") or []
    if rich:
        return "".join(
            t.get("plain_text") or t.get("text", {}).get("content", "") for t in rich
        ).strip() or btype
    return btype


def _walk_dashboard_blocks(
    client: Any,
    block_id: str,
    *,
    parent_label: str,
    depth: int,
    max_depth: int = 4,
) -> List[DashboardBlockEntry]:
    """List child_page / child_database blocks, recursing into toggles/headings."""
    if depth > max_depth:
        return []
    entries: List[DashboardBlockEntry] = []
    for block in _list_child_blocks(client, block_id):
        btype = str(block.get("type") or "")
        bid = str(block.get("id") or "")
        if not bid:
            continue
        title = _block_title(block)
        if btype in ("child_page", "child_database"):
            entries.append(
                DashboardBlockEntry(
                    block_id=bid,
                    block_type=btype,
                    title=title,
                    parent_label=parent_label,
                    depth=depth,
                )
            )
        if btype in _NESTABLE_BLOCK_TYPES and btype not in ("child_page", "child_database"):
            label = title if title != btype else f"{btype}@{bid[:8]}"
            entries.extend(
                _walk_dashboard_blocks(
                    client,
                    bid,
                    parent_label=label,
                    depth=depth + 1,
                    max_depth=max_depth,
                )
            )
    return entries


def list_notion_dashboard_inventory(client: Any, dashboard_id: str) -> List[DashboardBlockEntry]:
    """Inventory pages/databases on dashboard (direct + inside toggles/headings)."""
    return _walk_dashboard_blocks(
        client,
        dashboard_id,
        parent_label="dashboard",
        depth=0,
    )


def _list_child_pages(client: Any, parent_id: str) -> List[Dict[str, Any]]:
    pages: List[Dict[str, Any]] = []
    for entry in list_notion_dashboard_inventory(client, parent_id):
        if entry.block_type != "child_page":
            continue
        try:
            pages.append(client.pages.retrieve(page_id=entry.block_id))
        except Exception:
            pages.append({"id": entry.block_id, "properties": {}})
    return pages


def _list_child_blocks(client: Any, parent_id: str) -> List[Dict[str, Any]]:
    blocks: List[Dict[str, Any]] = []
    cursor = None
    while True:
        kwargs: Dict[str, Any] = {"block_id": parent_id, "page_size": 100}
        if cursor:
            kwargs["start_cursor"] = cursor
        resp = client.blocks.children.list(**kwargs)
        blocks.extend(resp.get("results") or [])
        if not resp.get("has_more"):
            break
        cursor = resp.get("next_cursor")
    return blocks


def _find_or_create_section(
    client: Any,
    dashboard_id: str,
    *,
    dry_run: bool,
) -> Dict[str, str]:
    """Map section key -> page id under dashboard."""
    existing: Dict[str, str] = {}
    children = _list_child_blocks(client, dashboard_id)
    for block in children:
        if block.get("type") != "child_page":
            continue
        pid = block.get("id")
        if not pid:
            continue
        try:
            page = client.pages.retrieve(page_id=pid)
            title = _title(page)
            for key, section_title in SECTION_TITLES.items():
                if _normalize_title(title) == _normalize_title(section_title):
                    existing[key] = pid
        except Exception:
            continue

    if dry_run:
        return existing

    for key, section_title in SECTION_TITLES.items():
        if key in existing:
            continue
        created = client.pages.create(
            parent={"type": "page_id", "page_id": dashboard_id},
            properties={
                "title": {"title": [{"type": "text", "text": {"content": section_title}}]}
            },
        )
        existing[key] = created["id"]
    return existing


def _search_report_pages(client: Any) -> List[Dict[str, Any]]:
    """Search workspace for pages that look like generated reports."""
    found: List[Dict[str, Any]] = []
    queries = ["report", "validation", "system health", "research session", "backtest"]
    seen: Set[str] = set()
    for q in queries:
        try:
            resp = client.search(query=q, filter={"property": "object", "value": "page"}, page_size=50)
        except Exception:
            continue
        for item in resp.get("results") or []:
            if item.get("object") != "page":
                continue
            pid = item.get("id")
            if pid and pid not in seen:
                seen.add(pid)
                found.append(item)
    return found


def organize_notion_dashboard(*, dry_run: bool = True) -> NotionOrganizeResult:
    result = NotionOrganizeResult(dry_run=dry_run)
    try:
        api_key, _ = load_notion_config()
    except NotionSyncConfigError as exc:
        result.errors.append(str(exc))
        return result

    client = _create_notion_client(api_key)
    dashboard_id = _load_dashboard_page_id()
    if not dashboard_id:
        result.errors.append("NOTION_DASHBOARD_PAGE_ID not set")
        return result
    result.dashboard_page_id = dashboard_id

    try:
        client.users.me()
    except Exception as exc:
        result.errors.append(f"Token check failed: {exc}")
        return result

    result.dashboard_inventory = list_notion_dashboard_inventory(client, dashboard_id)
    for entry in result.dashboard_inventory:
        if entry.block_type == "child_database":
            result.duplicate_databases.append(entry.block_id)

    try:
        result.section_page_ids = _find_or_create_section(
            client, dashboard_id, dry_run=dry_run
        )
    except Exception as exc:
        result.errors.append(f"Section setup: {exc}")

    if not result.section_page_ids:
        result.section_pages_missing = True
        result.bootstrap_sections_on_apply = dry_run

    # Pages under dashboard and search results
    candidates: Dict[str, Dict[str, Any]] = {}
    for page in _list_child_pages(client, dashboard_id):
        if page.get("id"):
            candidates[page["id"]] = page
    for page in _search_report_pages(client):
        if page.get("id"):
            candidates.setdefault(page["id"], page)

    # Group by normalized title for duplicate detection
    by_title: Dict[str, List[Dict[str, Any]]] = {}
    for page in candidates.values():
        title = _title(page) or "Untitled"
        if _matches_any(title, DO_NOT_TOUCH_TITLE_PATTERNS):
            result.do_not_touch.append(title)
            continue
        key = _normalize_title(title)
        by_title.setdefault(key, []).append(page)

    for title_key, group in by_title.items():
        group_sorted = sorted(
            group,
            key=lambda p: p.get("last_edited_time") or "",
            reverse=True,
        )
        for idx, page in enumerate(group_sorted):
            pid = page.get("id", "")
            title = _title(page) or "Untitled"
            section = _classify_page_title(title)
            if section == "do_not_touch":
                result.do_not_touch.append(title)
                continue
            if idx == 0 and section == "active":
                result.kept_visible.append(
                    PageAction(pid, title, "keep", "active", "newest duplicate — keep visible")
                )
                continue
            if idx > 0:
                target = "old"
                reason = "Archived Duplicate — older copy"
                action = PageAction(pid, title, "rename_archive", target, reason)
                result.to_archive.append(action)
                if not dry_run and result.section_page_ids.get("old"):
                    try:
                        new_title = f"Archived Duplicate — {title}"[:200]
                        client.pages.update(
                            page_id=pid,
                            properties={
                                "title": {
                                    "title": [{"text": {"content": new_title}}]
                                }
                            },
                        )
                        client.pages.update(
                            page_id=pid,
                            parent={"type": "page_id", "page_id": result.section_page_ids["old"]},
                        )
                    except Exception as exc:
                        result.errors.append(f"{title}: {exc}")
                continue
            if section == "review":
                result.needs_approval.append(
                    PageAction(pid, title, "review", "review", "Review before deletion")
                )
                continue
            target_section = section if section in result.section_page_ids else "old"
            pa = PageAction(pid, title, "move", target_section, f"classified as {section}")
            result.to_archive.append(pa)
            if not dry_run and result.section_page_ids.get(target_section):
                try:
                    client.pages.update(
                        page_id=pid,
                        parent={
                            "type": "page_id",
                            "page_id": result.section_page_ids[target_section],
                        },
                    )
                except Exception as exc:
                    result.errors.append(f"Move {title}: {exc}")

    return result


def inspect_notion_page(page_id: str) -> Dict[str, Any]:
    """Read-only page inspection: title, parent, archived, block histogram."""
    dashboard_id = _load_dashboard_page_id()
    result: Dict[str, Any] = {
        "page_id": _format_uuid_for_api(_extract_id_from_input(page_id)),
        "dashboard_page_id": dashboard_id,
        "title": None,
        "parent": None,
        "under_dashboard": False,
        "archived": False,
        "last_edited_time": None,
        "created_time": None,
        "top_level_blocks": 0,
        "block_type_counts": {},
        "child_pages": [],
        "child_databases": [],
        "errors": [],
    }
    try:
        api_key, _ = load_notion_config()
    except NotionSyncConfigError as exc:
        result["errors"].append(str(exc))
        return result

    client = _create_notion_client(api_key)
    pid = result["page_id"]
    try:
        page = client.pages.retrieve(page_id=pid)
    except Exception as exc:
        result["errors"].append(f"page.retrieve: {exc}")
        return result

    result["title"] = _title(page) or "Untitled"
    result["archived"] = bool(page.get("archived"))
    result["last_edited_time"] = page.get("last_edited_time")
    result["created_time"] = page.get("created_time")
    parent = page.get("parent") or {}
    parent_type = parent.get("type")
    if parent_type == "page_id":
        parent_page_id = _format_uuid_for_api(parent.get("page_id") or "")
        result["parent"] = {"type": "page_id", "id": parent_page_id}
        if dashboard_id and parent_page_id == dashboard_id:
            result["under_dashboard"] = True
    elif parent_type == "database_id":
        result["parent"] = {
            "type": "database_id",
            "id": _format_uuid_for_api(parent.get("database_id") or ""),
        }
    elif parent_type == "data_source_id":
        result["parent"] = {
            "type": "data_source_id",
            "id": _format_uuid_for_api(parent.get("data_source_id") or ""),
            "note": "database row (not a dashboard child page)",
        }
    else:
        result["parent"] = parent

    blocks = _list_child_blocks(client, pid)
    result["top_level_blocks"] = len(blocks)
    counts: Dict[str, int] = {}
    for block in blocks:
        btype = str(block.get("type") or "unknown")
        counts[btype] = counts.get(btype, 0) + 1
        if btype == "child_page":
            result["child_pages"].append(_block_title(block))
        if btype == "child_database":
            result["child_databases"].append(_block_title(block))
    result["block_type_counts"] = counts
    return result


def peek_notion_page(page_id: str) -> Dict[str, Any]:
    """Alias for inspect_notion_page (backward compatible)."""
    return inspect_notion_page(page_id)


def format_notion_page_inspect_console(inspect: Dict[str, Any]) -> str:
    lines = [
        "",
        "NOTION PAGE INSPECT (read-only)",
        f"Page ID: {mask_database_id(str(inspect.get('page_id', '')).replace('-', ''))}",
        f"Title: {inspect.get('title')}",
        f"Archived: {'yes' if inspect.get('archived') else 'no'}",
        f"Last edited: {inspect.get('last_edited_time') or 'n/a'}",
        f"Created: {inspect.get('created_time') or 'n/a'}",
        f"Parent: {inspect.get('parent')}",
        f"Under dashboard: {'yes' if inspect.get('under_dashboard') else 'no'}",
        f"Row in sync DB: {'yes' if (inspect.get('parent') or {}).get('type') == 'data_source_id' else 'no'}",
        f"Dashboard page: {inspect.get('dashboard_page_id') or 'n/a'}",
        f"Top-level blocks: {inspect.get('top_level_blocks', 0)}",
    ]
    counts = inspect.get("block_type_counts") or {}
    if counts:
        lines.append("Block types:")
        for btype, n in sorted(counts.items()):
            lines.append(f"  · {btype}: {n}")
    if inspect.get("child_pages"):
        lines.append(f"Child pages: {', '.join(inspect['child_pages'])}")
    if inspect.get("child_databases"):
        lines.append(f"Child databases: {', '.join(inspect['child_databases'])}")
    if inspect.get("errors"):
        lines.append("Errors:")
        for err in inspect["errors"]:
            lines.append(f"  · {err}")
    return "\n".join(lines)


def format_notion_page_peek_console(peek: Dict[str, Any]) -> str:
    return format_notion_page_inspect_console(peek)


def explain_notion_apply_contract(result: NotionOrganizeResult) -> str:
    """Document exactly what --apply --notion can change for the current manifest."""
    section_titles = list(SECTION_TITLES.values())
    missing_sections = [t for k, t in SECTION_TITLES.items() if k not in result.section_page_ids]

    lines = [
        "",
        "NOTION APPLY SAFETY CONTRACT",
        "=" * 50,
        f"Mode: {'DRY RUN (no writes)' if result.dry_run else 'APPLY (writes enabled)'}",
        f"to_archive count: {len(result.to_archive)}",
        f"needs_approval count: {len(result.needs_approval)}",
        f"do_not_touch count: {len(result.do_not_touch)}",
        f"linked databases (never moved): {len(result.duplicate_databases)}",
        "",
        "Guaranteed NEVER touched by organizer:",
        "  · Dashboard page content blocks (headings, toggles, paragraphs, embeds)",
        "  · child_database blocks on the dashboard (Research Board Sync, etc.)",
        "  · needs_approval pages (report only — no auto-move)",
        "  · do_not_touch pages (protected title patterns)",
        "  · No permanent deletes — moves/renames only",
        "",
        "Rename policy:",
        "  · Only pages in to_archive with action rename_archive (older duplicates)",
        "  · Rename format: Archived Duplicate — {title}",
        "  · No other titles are renamed",
        "",
    ]

    if result.dry_run:
        lines.append("If you run --apply --notion with current manifest:")
    else:
        lines.append("This apply run will:")

    if missing_sections:
        lines.append(f"  1) Create {len(missing_sections)} section sub-page(s) under dashboard:")
        for title in missing_sections:
            lines.append(f"     · {title}")
    else:
        lines.append("  1) Section sub-pages: already exist — no bootstrap creates")

    if result.to_archive:
        lines.append(f"  2) Move/rename {len(result.to_archive)} page(s) from to_archive:")
        for item in result.to_archive[:10]:
            extra = " + rename" if item.action == "rename_archive" else ""
            lines.append(f"     · {item.title} → {item.target_section}{extra}")
        if len(result.to_archive) > 10:
            lines.append(f"     · … and {len(result.to_archive) - 10} more")
    else:
        lines.append("  2) Move/rename pages: NONE (to_archive is empty)")
        lines.append("     → Only section bootstrap (if missing) would occur")

    if result.needs_approval:
        lines.append(f"  3) needs_approval ({len(result.needs_approval)}): left unchanged")

    lines.append("")
    lines.append(
        "NOTION_DASHBOARD_PAGE_ID is a page id. "
        "Organizer uses pages.retrieve + blocks.children.list on that page id "
        "(Notion pages are also valid block ids)."
    )
    return "\n".join(lines)


def format_notion_dashboard_inventory_console(
    inventory: List[DashboardBlockEntry],
    *,
    dashboard_page_id: Optional[str] = None,
) -> str:
    lines = [
        "",
        "NOTION DASHBOARD INVENTORY",
        f"Dashboard page: {dashboard_page_id or 'n/a'}",
        "type | title | parent | id",
        "-" * 50,
    ]
    for entry in inventory:
        lines.append(
            f"{entry.block_type} | {entry.title} | {entry.parent_label} | "
            f"{mask_database_id(entry.block_id.replace('-', ''))}"
        )
    if not inventory:
        lines.append("(no child pages or databases found)")
    return "\n".join(lines)


def format_notion_organize_console(result: NotionOrganizeResult) -> str:
    lines = [
        "",
        "NOTION DASHBOARD ORGANIZE",
        f"Dashboard page: {result.dashboard_page_id or 'n/a'}",
        f"Dry run: {result.dry_run}",
        f"Dashboard blocks found: {len(result.dashboard_inventory)}",
        f"Kept visible: {len(result.kept_visible)}",
        f"To archive/move: {len(result.to_archive)}",
        f"Needs approval: {len(result.needs_approval)}",
        f"Do not touch: {len(result.do_not_touch)}",
    ]
    if result.section_pages_missing:
        lines.append("Section sub-pages: missing (headings on dashboard are not move targets)")
        if result.bootstrap_sections_on_apply:
            lines.append(
                "Bootstrap: run with --apply --notion to auto-create section sub-pages "
                "(Current/Active, Weekly, System/Ops, Old/Archived, Reference)"
            )
    if result.duplicate_databases:
        lines.append(f"Linked databases (not moved): {len(result.duplicate_databases)}")
    if result.dashboard_inventory:
        lines.append("Inventory sample:")
        for entry in result.dashboard_inventory[:8]:
            lines.append(
                f"  · [{entry.block_type}] {entry.title} "
                f"({mask_database_id(entry.block_id.replace('-', ''))}) "
                f"parent={entry.parent_label}"
            )
    if result.errors:
        lines.append("Errors:")
        for err in result.errors[:5]:
            lines.append(f"  · {err}")
    if result.to_archive[:6]:
        lines.append("Archive sample:")
        for item in result.to_archive[:6]:
            lines.append(f"  · {item.title} → {item.target_section}")
    return "\n".join(lines)
