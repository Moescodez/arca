from __future__ import annotations

import pytest

from src.backtest import tradingview_m2k_validation_audit as module
from src.backtest.tradingview_m2k_validation_audit import EXPECTED_PLAN_SHA256, audit


@pytest.fixture(autouse=True)
def _audit_output_in_a_temporary_folder(tmp_path, monkeypatch):
    """audit() writes reports/futures/tradingview_m2k_validation/preflight_audit.json; until 2026-11-12 this test rewrote the live evidence file on every run (restored from backup; see reports/research/test_pollution_2026-11-12)."""
    monkeypatch.setattr(module, "OUTPUT_ROOT", tmp_path / "tradingview_m2k_validation")


def test_validation_preflight_fails_closed_before_performance_access() -> None:
    result = audit(register_blocked_attempt=False)
    assert result["classification"] == "BLOCKED"
    assert result["checks"]["plan_hash_matches"] is True
    assert result["checks"]["source_development_spec_matches"] is True
    assert result["checks"]["registry_registration_unique"] is True
    assert result["plan_sha256"] == EXPECTED_PLAN_SHA256
    assert result["checks"]["slippage_ticks_per_side"] == [1, 2, 3]
    assert result["validation_performance_accessed"] is False
    assert result["tradingview_opened_for_validation"] is False
    assert result["final_holdout_accessed"] is False
    assert result["broker_execution_enabled"] is False


def test_validation_preflight_names_material_protocol_gaps() -> None:
    result = audit(register_blocked_attempt=False)
    codes = {row["code"] for row in result["blockers"]}
    assert codes == {
        "VALIDATION_BOUNDARIES_UNDEFINED",
        "FINAL_HOLDOUT_BOUNDARY_UNDEFINED",
        "VALIDATION_ADMISSION_RULE_UNDEFINED",
        "EXECUTABLE_PINE_NOT_HASH_BOUND",
        "PROTECTIVE_STOP_RULE_NOT_SELF_CONTAINED",
    }

