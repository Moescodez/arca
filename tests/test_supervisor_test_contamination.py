"""Test-written supervisor records stay as evidence but never authorize anything."""
from __future__ import annotations

import json

from src.supervisor import implementation_gate as gate
from src.supervisor import project_memory as pm
from src.supervisor import test_contamination as tc

EXCL = json.loads(tc.EXCLUSIONS_PATH.read_text())


def _clean_git(monkeypatch):
    monkeypatch.setattr(gate, "get_git_info", lambda: {"branch": "test", "dirty": False})


def test_every_listed_proposal_is_blocked_whatever_its_stored_status(monkeypatch):
    _clean_git(monkeypatch)
    assert len(EXCL["proposals"]) == 14 and all(p["status_in_store"] == "approved" for p in EXCL["proposals"])
    for p in EXCL["proposals"]:
        stored = dict(p, status="approved", category="dashboard", suggested_solution="", problem_solved="")
        monkeypatch.setattr(gate, "get_proposal", lambda pid, s=stored: s)
        result = gate.run_implementation_gate(p["proposal_id"])
        assert result["approved_to_build"] is False
        assert any("Test-written proposal" in r for r in result["reasons"])


def test_broker_proposals_stay_blocked_even_when_approved_and_unlisted(monkeypatch):
    _clean_git(monkeypatch)
    monkeypatch.setattr(gate, "get_proposal", lambda pid: {"proposal_id": "PROP-NEW00001", "status": "approved",
                                                           "title": "Broker live trading integration", "category": "x"})
    assert gate.run_implementation_gate("PROP-NEW00001")["approved_to_build"] is False


def test_an_unlisted_approved_safe_proposal_still_passes_and_an_unreadable_list_fails_closed(monkeypatch):
    _clean_git(monkeypatch)
    monkeypatch.setattr(gate, "get_proposal", lambda pid: {"proposal_id": "PROP-OWNER001", "status": "approved",
                                                           "title": "Tidy a chart label", "category": "dashboard"})
    assert gate.run_implementation_gate("PROP-OWNER001")["approved_to_build"] is True
    monkeypatch.setattr(gate, "excluded_proposal_ids", lambda: None)
    result = gate.run_implementation_gate("PROP-OWNER001")
    assert result["approved_to_build"] is False and any("fail closed" in r for r in result["reasons"])


def test_operational_log_reads_skip_listed_rows_which_remain_as_evidence(monkeypatch, tmp_path):
    rows = [json.dumps({"type": "supervisor_daily", "timestamp": f"2026-11-0{i}T00:00:00+00:00"}) for i in (1, 2, 3)]
    log = tmp_path / "decision_log.jsonl"
    log.write_text("\n".join(rows) + "\n")
    monkeypatch.setattr(pm, "DECISION_LOG_PATH", log)
    monkeypatch.setattr(tc, "excluded_row_hashes", lambda: frozenset({tc.row_sha256(rows[1])}))
    assert [r["timestamp"][:10] for r in pm.load_decision_log()] == ["2026-11-03", "2026-11-01"]
    assert len(pm.load_decision_log(include_test_rows=True)) == 3
    assert log.read_text().count("\n") == 3                      # nothing removed from the file


def test_listed_rows_match_the_live_log_line_for_line():
    lines = (tc.EXCLUSIONS_PATH.parents[1] / "data/supervisor/decision_log.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(EXCL["decision_log_rows"]) == 131
    for r in EXCL["decision_log_rows"]:
        assert tc.row_sha256(lines[r["line"] - 1]) == r["sha256"]
