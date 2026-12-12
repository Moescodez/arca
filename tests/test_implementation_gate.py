"""SUPERVISOR1 — implementation gate tests."""

from __future__ import annotations

from unittest.mock import patch

from src.supervisor.implementation_gate import run_implementation_gate
from src.supervisor.upgrade_proposals import approve_proposal, create_upgrade_proposal


def test_implementation_gate_blocks_dirty_git(tmp_path, monkeypatch):
    monkeypatch.setattr("configs.supervisor.UPGRADE_PROPOSALS_PATH", tmp_path / "proposals.json")
    monkeypatch.setattr("configs.supervisor.DECISION_LOG_PATH", tmp_path / "decision_log.jsonl")
    prop = create_upgrade_proposal(
        title="Safe dashboard tweak",
        category="dashboard UI frameworks",
        problem_solved="UX",
        current_system_pain="UX",
        suggested_solution="HTML",
        expected_benefit="Better UX",
    )
    approve_proposal(prop["proposal_id"])
    with patch("src.supervisor.implementation_gate.get_git_info", return_value={"branch": "test", "commit": "abc", "dirty": True, "dirty_files": ["x.py"]}):
        result = run_implementation_gate(prop["proposal_id"])
    assert result.get("approved_to_build") is False


def test_implementation_gate_blocks_broker_proposal(tmp_path, monkeypatch):
    monkeypatch.setattr("configs.supervisor.UPGRADE_PROPOSALS_PATH", tmp_path / "proposals.json")
    monkeypatch.setattr("configs.supervisor.DECISION_LOG_PATH", tmp_path / "decision_log.jsonl")
    prop = create_upgrade_proposal(
        title="Broker live trading integration",
        category="broker execution",
        problem_solved="Execute trades",
        current_system_pain="Manual",
        suggested_solution="place_order API",
        expected_benefit="Automation",
    )
    approve_proposal(prop["proposal_id"])
    with patch("src.supervisor.implementation_gate.get_git_info", return_value={"branch": "test", "commit": "abc", "dirty": False}):
        result = run_implementation_gate(prop["proposal_id"])
    assert result.get("approved_to_build") is False
    assert any("blocked" in r.lower() for r in result.get("reasons") or [])


def test_dashboard_route_loads():
    from src.app.research_dashboard import build_supervisor_page_payload, render_supervisor_page

    html = render_supervisor_page()
    assert "ARCA Supervisor" in html
    payload = build_supervisor_page_payload()
    assert "available" in payload
