import json

from src.backtest import equity_orb15_spec as spec


def test_source_manifest_has_exact_bounded_search():
    payload = spec.load_source_spec()
    rows = payload["stage_1_configuration_manifest"]
    assert len(rows) == 120
    assert len({row["id"] for row in rows}) == 120


def test_resolved_policy_is_frozen_before_results():
    manifest = spec.resolved_manifest()
    assert manifest["partition"]["eligible_full_sessions"] == 199
    assert manifest["partition"]["end"] == "2026-01-02"
    assert manifest["risk_policy_resolution"]["initial_capital_usd"] == 100000
    assert manifest["execution_policy"]["base_combined_friction_bps_per_side"] == 5
    assert manifest["execution_policy"]["short_scope"].startswith("BLOCKED")
    assert manifest["broker_execution_enabled"] is False


def test_strategy_catalog_preserves_existing_versions():
    source = spec.load_source_spec()
    catalog = spec.strategy_catalog(source)
    assert sum(row["provenance"] == "NEW_RESEARCH_VARIANT" for row in catalog) == 7
    assert any(row["id"] == "LOCAL_ORB_FVG_SIGNAL_PROTOTYPE" for row in catalog)
    assert any(row["id"] == "FROZEN_FUTURES_ORB_FVG" for row in catalog)
