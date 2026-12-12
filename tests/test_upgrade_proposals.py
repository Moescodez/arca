"""SUPERVISOR1 — upgrade proposal tests."""

from __future__ import annotations

from src.supervisor.upgrade_proposals import (
    approve_proposal,
    create_upgrade_proposal,
    list_upgrade_proposals,
)


def test_create_and_approve_proposal(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.supervisor.upgrade_proposals.UPGRADE_PROPOSALS_PATH",
        tmp_path / "proposals.json",
    )
    monkeypatch.setattr(
        "src.supervisor.project_memory.DECISION_LOG_PATH",
        tmp_path / "decision_log.jsonl",
    )
    prop = create_upgrade_proposal(
        title="Dashboard panel polish",
        category="dashboard UI frameworks",
        problem_solved="Supervisor UX",
        current_system_pain="Panel needs refinement",
        suggested_solution="Incremental HTML cards",
        expected_benefit="Clearer ops view",
        recommendation="Watch",
    )
    assert prop.get("status") == "proposed"
    assert prop.get("auto_implement") is False
    approved = approve_proposal(prop["proposal_id"])
    assert approved and approved.get("status") == "approved"
    assert len(list_upgrade_proposals()) == 1
