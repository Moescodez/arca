"""Live Readiness Gate — research-only validation tests."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from src.research.live_readiness import (
    STATUS_BACKTEST_REPLAY,
    STATUS_LIVE_READY,
    STATUS_NOT_READY,
    STATUS_TINY_LIVE,
    build_tiny_live_plan,
    evaluate_live_readiness,
    format_live_readiness_console,
    run_live_readiness,
    validate_research_language,
)


def _strong_backtest(**overrides) -> dict:
    base = {
        "ticker": "AMD",
        "sample_size": 35,
        "historical_sample_size": 35,
        "historical_win_rate": 0.58,
        "avg_realized_rr": 1.4,
        "profit_factor": 1.5,
        "avg_win": 2.1,
        "avg_loss": 1.2,
        "max_drawdown": 12.0,
        "volume_regime": "normal",
        "volatility_regime": "normal",
        "out_of_sample_verified": True,
        "slippage_stress_tested": True,
        "setup_type": "1D breakout",
    }
    base.update(overrides)
    return base


@pytest.fixture
def tmp_research(tmp_path, monkeypatch):
    data = tmp_path / "data" / "research" / "companies" / "AMD"
    data.mkdir(parents=True)
    journal = tmp_path / "data" / "journal"
    journal.mkdir(parents=True)
    replay = tmp_path / "logs" / "replay_journal"
    replay.mkdir(parents=True)
    reports = tmp_path / "reports"
    reports.mkdir(parents=True)

    monkeypatch.setattr("src.research.live_readiness.ROOT", tmp_path)
    monkeypatch.setattr("src.research.live_readiness.REPORTS", reports)
    monkeypatch.setattr("src.research.live_readiness.REPLAY_DIR", replay)
    monkeypatch.setattr("src.research.live_readiness.EDGE_JOURNAL", journal / "edge_journal.jsonl")
    monkeypatch.setattr("src.research.ticker_data.ROOT", tmp_path)
    monkeypatch.setattr(
        "src.research.ticker_data.COMPANIES_ROOT",
        tmp_path / "data" / "research" / "companies",
    )
    return tmp_path


def _write_bt(tmp_path: Path, payload: dict) -> None:
    path = tmp_path / "data" / "research" / "companies" / "AMD" / "strategy_backtests.json"
    path.write_text(json.dumps(payload), encoding="utf-8")


class TestLiveReadinessGates:
    def test_backtest_green_no_slippage_not_ready(self, tmp_research):
        bt = _strong_backtest(volume_regime="unknown")
        del bt["slippage_stress_tested"]
        _write_bt(tmp_research, bt)
        row = evaluate_live_readiness("AMD", "active_trading")
        assert row["legacy_endpoint_retired"] is True
        assert row["status"] == STATUS_NOT_READY
        assert row["evaluation_account_authorized"] is False
        assert row["live_trading_authorized"] is False
        assert STATUS_LIVE_READY in row["legacy_statuses_suppressed"]

    def test_sample_too_small_not_ready(self, tmp_research):
        _write_bt(tmp_research, _strong_backtest(sample_size=12, historical_sample_size=12))
        row = evaluate_live_readiness("AMD", "active_trading")
        assert row["status"] == STATUS_NOT_READY
        assert row["all_gates_passed"] is False
        assert row["order_authority"] is False

    def test_replay_missing_not_ready(self, tmp_research):
        bt = _strong_backtest()
        del bt["out_of_sample_verified"]
        _write_bt(tmp_research, bt)
        ws = tmp_research / "data" / "research" / "companies" / "AMD" / "workspace.json"
        ws.write_text(json.dumps({"oos_review_completed": True}), encoding="utf-8")
        row = evaluate_live_readiness("AMD", "active_trading")
        assert row["status"] == STATUS_NOT_READY
        assert STATUS_BACKTEST_REPLAY in row["legacy_statuses_suppressed"]
        assert STATUS_TINY_LIVE in row["legacy_statuses_suppressed"]

    def test_tiny_live_plan_is_disabled(self, tmp_research):
        plan = build_tiny_live_plan("AMD", "1D breakout", universe="active_trading")
        assert plan["status"] == "disabled"
        assert plan.get("validation_steps")
        assert plan.get("research_only") is True
        commands = " ".join(plan.get("commands") or [])
        assert "reliability-audit" in commands
        assert "edge-journal-start" not in commands

    def test_no_forbidden_language(self, tmp_research):
        _write_bt(tmp_research, _strong_backtest())
        payload = run_live_readiness(ticker="AMD")
        check = validate_research_language(payload)
        assert check["clean"] is True
        console = format_live_readiness_console(payload)
        assert "buy now" not in console.lower()
        assert "trade now" not in console.lower()
        assert "guaranteed" not in console.lower()

    def test_even_eval_ready_research_never_becomes_live_ready(self, tmp_research):
        canonical = {
            "status": "EVAL_READY",
            "receipt_verified": True,
            "passed_gate_count": 43,
            "total_gate_count": 43,
            "failed_gate_count": 0,
            "failed_gates": [],
        }
        with patch(
            "src.research.reliability_audit.audit_saved_reliability",
            return_value=canonical,
        ):
            row = evaluate_live_readiness("AMD", "active_trading")
        assert row["canonical_reliability_status"] == "EVAL_READY"
        assert row["canonical_research_evidence_passed"] is True
        assert row["gates"]["external_human_authorization"]["passed"] is False
        assert row["status"] == STATUS_NOT_READY
        assert row["evaluation_account_authorized"] is False
        assert row["live_trading_authorized"] is False


class TestScreenshotReadiness:
    def test_live_readiness_module_importable_for_screenshot_check(self):
        from src.app.screenshot_readiness_check import run_screenshot_readiness_check

        with patch("fastapi.testclient.TestClient") as mock_client:
            mock_client.return_value.get.return_value = type(
                "R", (), {"status_code": 200, "text": "Live Readiness edge workflow research os"}
            )()
            report = run_screenshot_readiness_check()
        assert "readiness_label" in report
