"""Tests for JOURNAL1 system accuracy report."""

from __future__ import annotations

from unittest.mock import patch

from src.research.system_accuracy import run_system_accuracy_report


def test_accuracy_report_groups_outcomes():
    entries = [
        {
            "ticker": "PLTR",
            "research_type": "Blocked Candidate",
            "ai_label": "Blocked",
            "blocked_reasons": ["BAD_DATA"],
            "outcome": {"target_hit": False, "invalidation_hit": True, "current_return_pct": -5.0, "outcome_label": "Invalidation Hit"},
        },
        {
            "ticker": "AMD",
            "research_type": "Top 5 Candidate",
            "ai_label": "Usable With Manual Review",
            "blocked_reasons": [],
            "outcome": {"target_hit": True, "current_return_pct": 8.0, "relative_return_vs_spy": 3.0, "outcome_label": "Target Hit"},
        },
    ]
    with patch("src.research.system_accuracy._latest_by_id", return_value={f"e{i}": e for i, e in enumerate(entries)}):
        payload = run_system_accuracy_report()
    assert payload["journaled_records"] == 2
    assert payload["does_not_auto_optimize"] is True
    assert "buy" not in str(payload).lower()
