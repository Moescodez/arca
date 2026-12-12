import pytest

from src.backtest import tradingview_m2k_validation_v3_results as results


@pytest.fixture(autouse=True)
def _outputs_in_a_temporary_folder(tmp_path, monkeypatch):
    """analyze() rewrites the v3 result, report and export manifest; until 2026-11-12 this test rewrote the live evidence file on every run (restored from backup; see reports/research/test_pollution_2026-11-12). Inputs keep their real paths."""
    monkeypatch.setattr(results, "RESULT_PATH", tmp_path / "v3_validation_result_v2.json")
    monkeypatch.setattr(results, "REPORT_PATH", tmp_path / "V3_VALIDATION_REPORT_v2.md")
    monkeypatch.setattr(results, "MANIFEST_PATH", tmp_path / "native_export_manifest.json")


def test_validation_exports_reconcile_arithmetic_and_fail_closed():
    report = results.analyze(register_outcome=False)
    assert report["disposition"] == "BLOCKED"
    assert report["admitted_sessions"] == 118
    assert report["authorized_runs_executed"] == 3
    assert report["trade_sets_identical_across_tiers"] is True
    assert report["final_holdout_accessed"] is False
    assert report["broker_execution_enabled"] is False

    expected = {
        "1": (216.40, 115, 1.021887, -1.38),
        "2": (6.40, 115, 1.000639, -210.38),
        "3": (-203.60, 115, 0.979935, -419.38),
    }
    for tier, (net, count, pf, buffer) in expected.items():
        item = report["tiers"][tier]
        assert item["metrics"]["net_pnl_usd"] == net
        assert item["metrics"]["trades"] == count
        assert abs(item["metrics"]["profit_factor"] - pf) < 1e-6
        assert item["topstep_50k"]["minimum_mll_buffer_usd"] == buffer
        assert item["topstep_50k"]["survived"] is False
        assert not item["independent_replay"]["arithmetic_mismatches"]
        assert not item["independent_replay"]["entry_fill_mismatches"]
        assert not item["independent_replay"]["exit_replay_mismatches"]
        assert len(item["independent_replay"]["signal_identity_mismatches"]) == 1
        assert item["independent_replay"]["signal_identity_mismatches"][0]["session"] == "2026-02-06"
        assert item["independent_replay"]["admitted_no_signal_sessions"] == [
            "2026-04-09", "2026-04-15", "2026-05-13"
        ]
