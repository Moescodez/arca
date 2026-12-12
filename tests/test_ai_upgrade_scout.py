"""SUPERVISOR1 — AI upgrade scout tests."""

from __future__ import annotations

from unittest.mock import patch

from src.supervisor.ai_upgrade_scout import run_ai_upgrade_scout


def test_upgrade_scout_creates_proposal_not_code(tmp_path, monkeypatch):
    monkeypatch.setattr("configs.supervisor.UPGRADE_PROPOSALS_PATH", tmp_path / "proposals.json")
    monkeypatch.setattr("configs.supervisor.UPGRADE_WATCHLIST_PATH", tmp_path / "watchlist.json")
    with patch("src.supervisor.ai_upgrade_scout.build_supervisor_state", return_value={"system_usable_today": True, "stale_data_warnings": [], "chart_watch_available": True, "open_technical_debt": [], "current_phase": "SUPERVISOR1"}):
        payload = run_ai_upgrade_scout(topic="LLM evaluation for financial research")
    assert payload.get("recommendations")
    assert payload.get("proposals_created") is not None
    assert payload.get("rules")
    text = str(payload).lower()
    assert "auto_implement" not in text or "false" in text


def test_no_buy_sell_language():
    with patch("src.supervisor.ai_upgrade_scout.build_supervisor_state", return_value={"system_usable_today": True, "stale_data_warnings": [], "chart_watch_available": False, "open_technical_debt": []}):
        payload = run_ai_upgrade_scout()
    blob = str(payload).lower()
    assert "buy now" not in blob
    assert "trade now" not in blob
