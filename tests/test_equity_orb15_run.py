from src.backtest import equity_orb15_run as runner
from src.backtest.equity_orb15_spec import resolved_manifest


def test_blockers_are_missing_not_zero_results():
    manifest = resolved_manifest()
    partial = {"downloaded_daily_sessions": 1, "expected_daily_sessions": 219}
    for config in manifest["configuration_manifest"]:
        status, reason = runner._blocker(config, partial)
        assert status.startswith("BLOCKED")
        assert "zero" not in reason.lower()


def test_u2_blocker_names_both_dependencies():
    config = {"universe": "U2_BALANCED_MOVERS"}
    status, reason = runner._blocker(config, {"downloaded_daily_sessions": 0, "expected_daily_sessions": 219})
    assert status == "BLOCKED_DATA_DEPENDENCY"
    assert "market cap" in reason
    assert "opening-minute" in reason
