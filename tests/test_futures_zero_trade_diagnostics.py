import shutil

import pytest

from src.backtest import futures_zero_trade_diagnostics as z
from src.backtest.futures_zero_trade_diagnostics import run_zero_trade_diagnostics
from src.backtest.orb_fvg_spec import build_orb_fvg_spec


@pytest.fixture(autouse=True)
def _report_in_a_temporary_folder(tmp_path, monkeypatch):
    """run_zero_trade_diagnostics writes reports/futures/zero_trade_diagnostics.{json,md}. Until 2026-11-12 these tests
    overwrote the live report on every run; they now read copies of its inputs and write a temporary folder."""
    out = tmp_path / "reports" / "futures"
    out.mkdir(parents=True)
    for name in ("orb_fvg_baseline_report.json", "ES_session_quality.csv", "NQ_session_quality.csv"):
        shutil.copy2(z.REPORT_ROOT / name, out / name)
    monkeypatch.setattr(z, "REPORT_ROOT", out)
    monkeypatch.setattr(z, "ROOT", tmp_path)


def test_zero_trade_report_preserves_spec_and_classifies_every_session():
    payload = run_zero_trade_diagnostics()
    assert payload["spec_sha256"] == build_orb_fvg_spec()["spec_sha256"]
    assert payload["parameters_optimized"] is False
    assert payload["broker_execution_enabled"] is False
    for product in ("ES", "NQ"):
        funnel = payload["funnels"][product]
        assert sum(funnel["outcome_categories"].values()) == funnel["sessions"]
        assert funnel["funnel"]["trades_closed"] == 0


def test_only_frozen_futures_baseline_is_comparison_ready():
    payload = run_zero_trade_diagnostics()
    assert payload["strategy_compatibility"]["backtest_ready_ids"] == [
        "frozen-orb-fvg-futures-baseline"
    ]
    assert payload["comparison"]["status"] == "NOT_RUN_NO_ADDITIONAL_ELIGIBLE_STRATEGY"
