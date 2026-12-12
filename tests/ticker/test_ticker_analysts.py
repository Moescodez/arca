"""Ticker analyst network — Murphy fields and schema validation (no network)."""

from __future__ import annotations

import json
from datetime import date

import pytest

from src.research.ticker_analyst_network import (
    TickerCatalystAnalyst,
    TickerFinalThesisAnalyst,
    TickerHoldingsAnalyst,
    TickerMacroAnalyst,
    TickerRiskAnalyst,
    TickerTechnicalAnalyst,
    run_analyst_network,
)


def _mock_unified_state(ticker: str = "AMD") -> dict:
    return {
        "ticker": ticker,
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
        "holdings": {"source": "none", "top_holdings": []},
        "trend": {
            "classification": "BULLISH",
            "close": 500.0,
            "sma_50": 488.0,
            "sma_200": 470.0,
        },
        "support_resistance": {
            "lookback_days": 50,
            "supports": [480.0, 465.0, 450.0],
            "resistances": [510.0, 525.0, 540.0],
        },
    }


class TestMurphyTechnicalFields:
    def test_murphy_trend_hierarchy(self):
        out = TickerTechnicalAnalyst().analyze(_mock_unified_state())
        murphy = out["murphy_trend_hierarchy"]
        assert murphy["primary"]["bias"] == "BULLISH"
        assert murphy["secondary"]["bias"] == "BULLISH"
        assert "Primary BULLISH" in murphy["summary"]

    def test_volume_confirmation_confirmed(self):
        out = TickerTechnicalAnalyst().analyze(_mock_unified_state())
        vol = out["volume_confirmation"]
        assert vol["status"] == "Confirmed"
        assert vol["rvol"] == 1.33

    def test_bull_trap_near_resistance(self):
        state = _mock_unified_state()
        state["market_data"]["rsi_14"] = 72.0
        state["market_data"]["rvol"] = 0.7
        state["support_resistance"]["resistances"] = [501.0, 520.0]
        out = TickerTechnicalAnalyst().analyze(state)
        assert out["proximity_status"] == "NEAR_RESISTANCE"
        assert out["trap_alert"]["bull_trap"] is True
        assert out["trap_alert"]["flagged"] is True

    def test_volume_divergence_dry_rvol(self):
        state = _mock_unified_state()
        state["market_data"]["volume"] = 30_000_000
        state["market_data"]["rvol"] = 0.65
        out = TickerTechnicalAnalyst().analyze(state)
        assert out["volume_confirmation"]["status"] == "Divergence/Warning"


class TestRunAnalystNetworkExport:
    def test_analyst_evaluations_json_export(self, tmp_path):
        state = _mock_unified_state("PLTR")
        ticker_dir = tmp_path / "PLTR"
        ticker_dir.mkdir()
        state_path = ticker_dir / "unified_state.json"
        state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

        result = run_analyst_network("PLTR", state_path)

        assert result["ticker"] == "PLTR"
        tech = result["technical"]
        assert "murphy_trend_hierarchy" in tech
        assert "volume_confirmation" in tech
        assert "trap_alert" in tech

        eval_path = ticker_dir / "analyst_evaluations.json"
        assert eval_path.is_file()

    def test_missing_calendar_is_unknown(self, monkeypatch):
        fixed_today = date(2026, 6, 27)
        monkeypatch.setattr(
            "src.research.ticker_analyst_network._reference_date",
            lambda: fixed_today,
        )
        out = TickerCatalystAnalyst().analyze({"ticker": "AMD"})
        assert out["event_risk_level"] == "UNKNOWN"
        assert out["upcoming_events"] == []
        assert "catalyst.verified_event_calendar" in out["missing_fields"]
