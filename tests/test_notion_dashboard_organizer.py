"""Tests for Notion dashboard organizer helpers."""

from src.integrations.notion_dashboard_organizer import (
    DashboardBlockEntry,
    NotionOrganizeResult,
    _block_title,
    _classify_page_title,
    explain_notion_apply_contract,
    format_notion_dashboard_inventory_console,
    format_notion_page_inspect_console,
)


def test_classify_untitled_as_review():
    assert _classify_page_title("Untitled") == "review"
    assert _classify_page_title("") == "review"


def test_classify_protected_dashboard_sections():
    assert _classify_page_title("Research Board Sync") == "do_not_touch"
    assert _classify_page_title("Old / Archived Reports") == "do_not_touch"


def test_classify_old_report_patterns():
    assert _classify_page_title("Research Session v3 Export") == "old"


def test_block_title_child_page():
    block = {"type": "child_page", "child_page": {"title": "Weekly Validation"}}
    assert _block_title(block) == "Weekly Validation"


def test_inventory_console_includes_masked_id():
    entry = DashboardBlockEntry(
        block_id="f6928501-aba1-4b1b-a58a-f6096a4d23",
        block_type="child_database",
        title="Research Board Sync",
        parent_label="dashboard",
        depth=0,
    )
    text = format_notion_dashboard_inventory_console(
        [entry],
        dashboard_page_id="5b6f1271-437f-4a6f-a498-110c2bb36cb7",
    )
    assert "Research Board Sync" in text
    assert "child_database" in text


def test_explain_apply_empty_to_archive_mentions_bootstrap():
    result = NotionOrganizeResult(dry_run=True, section_pages_missing=True)
    text = explain_notion_apply_contract(result)
    assert "to_archive is empty" in text
    assert "Current / Active Reports" in text
    assert "NEVER touched" in text


def test_inspect_console_shows_archived_flag():
    text = format_notion_page_inspect_console(
        {
            "page_id": "9e2940d3-f38f-4303-bb15-2fc23871737a",
            "title": "Untitled",
            "archived": False,
            "under_dashboard": True,
            "top_level_blocks": 0,
            "block_type_counts": {},
        }
    )
    assert "Archived: no" in text
    assert "Under dashboard: yes" in text
