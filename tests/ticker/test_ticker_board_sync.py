"""Ticker pipeline → research board registry sync."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.app.research_dashboard import build_research_row, load_latest_research_records
from src.research.board_sync import (
    build_ticker_pipeline_board_record,
    sync_ticker_pipeline_to_board,
)
from src.research.ticker_analyst_network import EVALUATIONS_FILENAME, run_analyst_network


def _mock_unified_state(ticker: str = "QQQ") -> dict:
    return {
        "ticker": ticker,
        "generated_at": "2026-06-27T12:00:00+00:00",
        "market_data": {
            "last_close": 500.0,
            "volume": 60_000_000,
            "avg_volume_20d": 45_000_000.0,
            "rvol": 1.33,
            "rsi_14": 58.0,
            "atr_14": 4.25,
            "sma_20": 495.0,
            "sma_50": 488.0,
            "sma_200": 470.0,
        },
        "macro": {"vix": 14.0, "tnx": 4.0},
        "holdings": {
            "source": "fallback",
            "top_holdings": [
                {"symbol": "MSFT", "weight_pct": 9.2},
                {"symbol": "AAPL", "weight_pct": 8.8},
            ],
        },
        "trend": {
            "classification": "BULLISH",
            "close": 500.0,
            "sma_50": 488.0,
            "sma_200": 470.0,
        },
        "support_resistance": {
            "lookback_days": 50,
            "supports": [480.0, 465.0],
            "resistances": [510.0, 525.0],
        },
    }


def _mock_evaluations(ticker: str = "QQQ") -> dict:
    return {
        "ticker": ticker,
        "generated_at": "2026-06-27T12:05:00+00:00",
        "final_thesis": {
            "tracking_score": 6.5,
            "overall_bias": "BULLISH",
            "narrative": "QQQ research synthesis scores 6.5/10 with a bullish structural bias.",
            "confidence_level": "High",
        },
        "technical": {"trend_signal": "BULLISH", "murphy_trend_hierarchy": {"summary": "Primary BULLISH"}},
        "macro": {"macro_bias": "RISK_ON", "volatility_regime": "low"},
        "risk": {"reward_to_risk_ratio": 2.1, "risk_profile": "CONSERVATIVE"},
    }


class TestTickerPipelineBoardSync:
    def test_build_board_record_fields(self):
        rec = build_ticker_pipeline_board_record("QQQ", _mock_evaluations(), _mock_unified_state())
        assert rec["ticker"] == "QQQ"
        assert rec["active"] is True
        assert rec["ticker_pipeline"]["tracking_score"] == 6.5
        assert rec["ticker_pipeline"]["overall_bias"] == "BULLISH"
        assert rec["generated_at"] == "2026-06-27T12:05:00+00:00"
        assert rec["current_price"] == 500.0
        assert rec["research_board_summary"]["analyst_consensus"] == "BULLISH"

    def test_sync_updates_registry(self, tmp_path, monkeypatch):
        reports = tmp_path / "reports"
        companies = tmp_path / "data" / "research" / "companies" / "QQQ"
        companies.mkdir(parents=True)
        (companies / "unified_state.json").write_text(
            json.dumps(_mock_unified_state()), encoding="utf-8"
        )
        (companies / EVALUATIONS_FILENAME).write_text(
            json.dumps(_mock_evaluations()), encoding="utf-8"
        )

        import src.research.board_sync as board_sync

        monkeypatch.setattr(board_sync, "REPORTS", reports)

        from src.research import ticker_data

        monkeypatch.setattr(ticker_data, "COMPANIES_ROOT", tmp_path / "data" / "research" / "companies")

        result = sync_ticker_pipeline_to_board("QQQ")
        assert result["status"] == "ok"
        assert result["tracking_score"] == 6.5
        assert result["overall_bias"] == "BULLISH"

        registry = reports / "research_board_full_latest.json"
        assert registry.exists()
        data = json.loads(registry.read_text(encoding="utf-8"))
        assert data["record_count"] == 1
        rec = data["records"][0]
        assert rec["ticker"] == "QQQ"
        assert rec["ticker_pipeline"]["tracking_score"] == 6.5
        assert rec["active"] is True

        overlay = companies / "board_record.json"
        assert overlay.exists()
        overlay_rec = json.loads(overlay.read_text(encoding="utf-8"))
        assert overlay_rec["ticker_pipeline"]["overall_bias"] == "BULLISH"

    def test_build_research_row_uses_pipeline_score(self):
        rec = build_ticker_pipeline_board_record("QQQ", _mock_evaluations(), _mock_unified_state())
        row = build_research_row(rec)
        assert row["tracking_score"] == 6.5
        assert row["overall_bias"] == "BULLISH"
        assert row["thesis_score"] == 65.0
        assert row["pipeline_generated_at"] == "2026-06-27T12:05:00+00:00"

    def test_run_analyst_network_triggers_board_sync(self, tmp_path, monkeypatch):
        sym_dir = tmp_path / "QQQ"
        sym_dir.mkdir()
        state_path = sym_dir / "unified_state.json"
        state_path.write_text(json.dumps(_mock_unified_state()), encoding="utf-8")

        import src.research.board_sync as board_sync

        reports = tmp_path / "reports"
        monkeypatch.setattr(board_sync, "REPORTS", reports)

        from src.research import ticker_data

        monkeypatch.setattr(ticker_data, "COMPANIES_ROOT", tmp_path)

        result = run_analyst_network("QQQ", state_path)
        assert result.get("board_sync", {}).get("status") == "ok"
        assert (reports / "research_board_full_latest.json").exists()
