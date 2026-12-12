"""Tests for Agent Handoff page builder."""

from src.integrations.notion_agent_handoff import (
    HANDOFF_PAGE_TITLE,
    HandoffSnapshot,
    PROTECTED_ASSETS,
    collect_handoff_snapshot,
)


def test_handoff_markdown_includes_sections():
    snap = HandoffSnapshot(
        generated_at="2026-06-07 12:00:00",
        health_console="Token valid: yes",
        apply_contract="to_archive is empty",
    )
    md = snap.to_markdown()
    assert HANDOFF_PAGE_TITLE in md
    assert "## 1) Connection Health" in md
    assert "## 6) Verdicts" in md
    assert "Token valid: yes" in md
    for asset in PROTECTED_ASSETS[:2]:
        assert asset.split("(")[0].strip()[:20] in md or asset[:20] in md


def test_collect_handoff_snapshot_dry(monkeypatch):
    monkeypatch.setattr(
        "src.integrations.notion_agent_handoff.build_notion_health_report",
        lambda **kw: {"token_valid": False, "token_error": "test"},
    )
    monkeypatch.setattr(
        "src.integrations.notion_agent_handoff._fmt_health",
        lambda r: "health stub",
    )
    monkeypatch.setattr(
        "src.integrations.notion_agent_handoff.organize_notion_dashboard",
        lambda **kw: type(
            "R",
            (),
            {
                "dashboard_inventory": [],
                "dashboard_page_id": "dash",
                "to_dict": lambda self: {"to_archive": [], "needs_approval": []},
                "errors": [],
            },
        )(),
    )
    monkeypatch.setattr(
        "src.integrations.notion_agent_handoff.format_notion_dashboard_inventory_console",
        lambda *a, **k: "inventory stub",
    )
    monkeypatch.setattr(
        "src.integrations.notion_agent_handoff.explain_notion_apply_contract",
        lambda r: "apply stub",
    )
    monkeypatch.setattr(
        "src.integrations.notion_agent_handoff.inspect_notion_page",
        lambda pid: {"page_id": pid, "title": "Untitled"},
    )
    monkeypatch.setattr(
        "src.integrations.notion_agent_handoff.format_notion_page_inspect_console",
        lambda d: "inspect stub",
    )
    snap = collect_handoff_snapshot()
    assert "health stub" in snap.health_console
    assert "inventory stub" in snap.inventory_console
    assert "inspect stub" in snap.inspect_console
