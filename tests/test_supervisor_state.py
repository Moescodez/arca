"""SUPERVISOR1 — supervisor state tests."""

from __future__ import annotations

from unittest.mock import patch

from src.supervisor.supervisor_state import (
    build_supervisor_state,
    format_supervisor_status_console,
    run_supervisor_status,
)


def test_supervisor_status_works(tmp_path, monkeypatch):
    monkeypatch.setattr("configs.supervisor.SUPERVISOR_STATE_PATH", tmp_path / "supervisor_state.json")
    monkeypatch.setattr("configs.supervisor.REPORTS_DIR", tmp_path / "reports")
    (tmp_path / "reports").mkdir(parents=True, exist_ok=True)

    with patch("src.app.research_dashboard.load_latest_research_records", return_value=([], None, None)):
        with patch("src.opportunity.backtest_first_ranker.rank_top_candidates_from_latest", return_value={"candidates": [], "blocked_candidates": []}):
            state = run_supervisor_status(persist=True)
    assert state.get("project_name")
    assert "next_recommended_action" in state
    assert state.get("research_only_note")
    text = format_supervisor_status_console(state).lower()
    assert "buy now" not in text
    assert "sell now" not in text


def test_build_state_handles_missing_reports(tmp_path, monkeypatch):
    monkeypatch.setattr("configs.supervisor.REPORTS_DIR", tmp_path / "reports")
    with patch("src.app.research_dashboard.load_latest_research_records", return_value=([], None, None)):
        with patch("src.opportunity.backtest_first_ranker.rank_top_candidates_from_latest", side_effect=RuntimeError("skip")):
            state = build_supervisor_state()
    assert state.get("system_usable_today") is False or state.get("system_usable_today") is not None
