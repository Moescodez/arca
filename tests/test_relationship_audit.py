"""Integration checks for the canonical saved relationship-audit adapter.

These run against a synthetic, hash-bound snapshot (``tests/relationship_snapshot``)
rather than the live company artifacts, which refresh jobs rewrite mid-run.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.research.relationship_audit import (
    audit_relationship_cycle,
    audit_saved_relationships,
    summarize_saved_relationship_audit,
)
from tests.saved_artifact_snapshot import (
    AS_OF_TIMESTAMP as AS_OF,
    build_relationship_snapshot,
)


@pytest.fixture(scope="module")
def snapshot_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_relationship_snapshot(tmp_path_factory.mktemp("relationship_snapshot"))


def test_saved_relationship_audit_is_descriptive_and_source_bound(
    snapshot_root: Path,
) -> None:
    audit = audit_saved_relationships(
        "QQQ",
        ["NVDA"],
        benchmark_symbol="SPY",
        regime_symbol="SPY",
        as_of=AS_OF,
        project_root=snapshot_root,
    )
    packet = audit["relationship_evidence"]
    summary = summarize_saved_relationship_audit(audit)

    assert audit["status"] == "DESCRIPTIVE_ONLY"
    assert audit["research_only"] is True
    assert audit["evaluation_account_authorized"] is False
    assert audit["live_trading_authorized"] is False
    assert packet["causality_assessment"]["status"] == "not_established"
    assert {row["symbol"] for row in audit["artifact_bindings"]} == {
        "NVDA",
        "QQQ",
        "SPY",
    }
    assert all(len(row["sha256"]) == 64 for row in audit["artifact_bindings"])
    assert summary["target_symbol"] == "QQQ"
    assert summary["candidate_symbols"] == ["NVDA"]
    assert summary["causality_status"] == "not_established"
    assert len(summary["relationship_packet_sha256"]) == 64
    assert len(summary["audit_sha256"]) == 64


def test_saved_relationship_audit_fails_closed_without_canonical_artifact(
    snapshot_root: Path,
) -> None:
    with pytest.raises(ValueError, match="canonical saved backtest is unavailable"):
        audit_saved_relationships(
            "ZZZZ",
            ["NVDA"],
            as_of=AS_OF,
            project_root=snapshot_root,
        )


def test_saved_relationship_audit_fails_closed_before_observation(
    snapshot_root: Path,
) -> None:
    with pytest.raises(ValueError, match="after as_of"):
        audit_saved_relationships(
            "QQQ",
            ["NVDA"],
            as_of="2026-10-20T23:59:59+00:00",
            project_root=snapshot_root,
        )


def test_cycle_relationship_audit_is_bounded_and_descriptive(snapshot_root: Path) -> None:
    result = audit_relationship_cycle(
        ["QQQ", "AMD", "NVDA", "META"],
        as_of=AS_OF,
        project_root=snapshot_root,
    )

    assert result["status"] == "DESCRIPTIVE_ONLY"
    assert result["target_count"] == 3
    assert result["completed_target_count"] == 3
    assert result["excluded_target_count"] == 1
    assert result["provider_calls"] == 0
    assert result["orders_placed"] == 0
    assert result["promotion_effect"] == "none"
    assert all(row["causality_status"] == "not_established" for row in result["rows"])


def test_cycle_relationship_audit_fails_visible_for_missing_target(
    snapshot_root: Path,
) -> None:
    result = audit_relationship_cycle(
        ["ZZZZ"],
        as_of=AS_OF,
        project_root=snapshot_root,
    )

    assert result["status"] == "needs_review"
    assert result["completed_target_count"] == 0
    assert result["rows"][0]["status"] == "error"
    assert result["live_trading_authorized"] is False
