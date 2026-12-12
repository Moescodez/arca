"""AUTO-IMPROVE — rules-only gap-fill loop tests."""

from __future__ import annotations

from unittest.mock import patch
import pytest


@pytest.fixture(autouse=True)
def isolated_repair_history(tmp_path, monkeypatch):
    from src.supervisor import repair_history, auto_improver

    monkeypatch.setattr(repair_history, "HISTORY_PATH", tmp_path / "history.json")
    monkeypatch.setattr(auto_improver, "IMPROVEMENT_CYCLE_PATH", tmp_path / "cycle.json")
    monkeypatch.setattr(auto_improver, "SUPERVISOR_DATA_DIR", tmp_path)
    monkeypatch.setattr(auto_improver, "REPORTS_DIR", tmp_path / "reports")

from src.supervisor.auto_improver import (
    ACTION_PRIORITY,
    FORBIDDEN_PHRASES,
    GAP_EXECUTORS,
    build_action_queue,
    detect_gaps_for_ticker,
    detect_ohlcv_gap,
    execute_gap_action,
    format_improvement_cycle_console,
    run_improvement_cycle,
)


def _gapped_record():
    return {
        "ticker": "AMD",
        "data_status": "WARNING",
        "risk_plan": {},
        "analyst_reports": {},
    }


class TestAutoImprover:
    def test_action_priority_order(self):
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=_gapped_record()):
            with patch("src.research.analyst_inspection.load_artifact", return_value=None):
                queue = build_action_queue(["AMD"])
        gaps = [a["gap"] for a in queue]
        for i in range(len(gaps) - 1):
            pi = ACTION_PRIORITY.index(gaps[i]) if gaps[i] in ACTION_PRIORITY else 99
            pj = ACTION_PRIORITY.index(gaps[i + 1]) if gaps[i + 1] in ACTION_PRIORITY else 99
            assert pi <= pj

    def test_dry_run_plans_without_executing(self):
        with patch("src.supervisor.auto_improver._execute_ohlcv") as mock_exec:
            result = execute_gap_action("AMD", "ohlcv", safe=True, dry_run=True)
            mock_exec.assert_not_called()
        assert result["status"] == "planned"
        assert result["dry_run"] is True

    def test_run_cycle_dry_run_mocked_tickers(self):
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=_gapped_record()):
            with patch("src.research.analyst_inspection.load_artifact", return_value=None):
                with patch("src.supervisor.project_memory.append_decision_log"):
                    payload = run_improvement_cycle(
                        ["AMD"],
                        safe=True,
                        max_actions=5,
                        dry_run=True,
                        universe="core_watchlist",
                    )
        assert payload["dry_run"] is True
        assert payload["research_only"] is True
        assert payload["mode"] == "rules_only"
        assert payload["llm_enabled"] is False

    def test_no_forbidden_language_in_outputs(self):
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=_gapped_record()):
            with patch("src.research.analyst_inspection.load_artifact", return_value=None):
                with patch("src.supervisor.project_memory.append_decision_log"):
                    payload = run_improvement_cycle(["AMD"], dry_run=True, max_actions=3)
        blob = format_improvement_cycle_console(payload).lower()
        for phrase in FORBIDDEN_PHRASES:
            assert phrase not in blob

    def test_detect_gaps_includes_ohlcv_when_stale(self):
        rec = {"ticker": "PLTR", "data_status": "STALE", "analyst_reports": {}, "risk_plan": {}}
        with patch("src.research.chart_cache.load_chart_artifact", return_value=None):
            with patch("src.research.analyst_inspection.load_artifact", return_value=None):
                gaps = detect_gaps_for_ticker("PLTR", rec)
        gap_keys = [g["gap"] for g in gaps["gaps"]]
        assert "ohlcv" in gap_keys

    def test_detect_ohlcv_gap_cleared_when_chart_artifact_ok(self):
        rec = {"ticker": "AMD", "data_status": "WARNING"}
        chart_ok = {"status": "DATA_OK", "bars": 500}
        with patch("src.research.chart_cache.load_chart_artifact", return_value=chart_ok):
            has_gap, reason = detect_ohlcv_gap("AMD", rec)
        assert has_gap is False
        assert reason == "ok"

    def test_gap_count_drops_after_mocked_ohlcv_refresh(self):
        sym = "NVDA"
        pre_record = None
        chart_state = {"art": None}
        chart_after = {"ticker": sym, "timeframe": "1D", "status": "DATA_OK", "bars": 120}

        def chart_side_effect(ticker, timeframe):
            if timeframe != "1D":
                return None
            return chart_state["art"]

        with patch("src.app.ticker_terminal.load_ticker_record", return_value=pre_record):
            with patch("src.research.chart_cache.load_chart_artifact", side_effect=chart_side_effect):
                with patch("src.research.analyst_inspection.load_artifact", return_value=None):
                    with patch("src.research.diagnose_price_data.diagnose_ticker_price_data") as mock_diag:
                        mock_diag.return_value = {"data_status": "WARNING", "cache_stale": True}
                        pre = detect_gaps_for_ticker(sym, pre_record)
        assert pre["gap_count"] >= 1
        assert any(g["gap"] == "ohlcv" for g in pre["gaps"])

        def mock_ohlcv(_sym, _safe):
            chart_state["art"] = chart_after
            return {"status": "ok", "steps": ["refresh_prices", "chart_refresh_1d"]}

        with patch.dict(GAP_EXECUTORS, {"ohlcv": mock_ohlcv}):
            with patch("src.app.ticker_terminal.load_ticker_record", return_value=pre_record):
                with patch("src.supervisor.auto_improver._load_record_for_gap_scan", return_value=None):
                    with patch("src.research.chart_cache.load_chart_artifact", side_effect=chart_side_effect):
                        with patch("src.research.diagnose_price_data.diagnose_ticker_price_data") as mock_diag:
                            mock_diag.return_value = {"data_status": "OK", "cache_stale": False}
                            with patch("src.supervisor.project_memory.append_decision_log"):
                                payload = run_improvement_cycle(
                                    [sym],
                                    safe=True,
                                    max_actions=1,
                                    dry_run=False,
                                    universe="custom_watchlist",
                                )

        assert payload["pre_scan_gap_total"] == 1
        assert payload["post_scan_gap_total"] == 0
        assert payload["improved"] == [{"ticker": sym, "gaps_before": 1, "gaps_after": 0, "resolved": 1}]

    def test_console_summary_mentions_gaps(self):
        payload = {
            "generated_at": "2026-01-01T00:00:00+00:00",
            "ticker_count": 1,
            "safe_mode": True,
            "dry_run": True,
            "pre_scan_gap_total": 3,
            "post_scan_gap_total": 3,
            "actions_planned": 2,
            "actions_taken": [{"ticker": "AMD", "gap": "ohlcv", "label": "Price / OHLCV"}],
            "still_missing_count": 1,
            "next_manual_steps": ["AMD: News — python main.py ticker-news --ticker AMD"],
            "report_paths": {"markdown": "/tmp/report.md"},
        }
        text = format_improvement_cycle_console(payload)
        assert "Auto-Improve" in text
        assert "Gaps:" in text
