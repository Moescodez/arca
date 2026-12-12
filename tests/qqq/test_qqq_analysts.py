"""QQQ analyst network — schema validation and score math (no network)."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from src.research.ticker_analyst_network import (
    QQQCatalystAnalyst,
    QQQFinalThesisAnalyst,
    QQQHoldingsAnalyst,
    QQQMacroAnalyst,
    QQQRiskAnalyst,
    QQQTechnicalAnalyst,
    run_analyst_network,
)


def _mock_unified_state() -> dict:
    """Complete unified state for all six desks."""
    return {
        "ticker": "QQQ",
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
                {"symbol": "NVDA", "weight_pct": 7.5},
                {"symbol": "AMZN", "weight_pct": 5.2},
                {"symbol": "META", "weight_pct": 4.8},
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
            "supports": [480.0, 465.0, 450.0],
            "resistances": [510.0, 525.0, 540.0],
        },
    }


class TestIndividualAnalysts:
    @pytest.fixture
    def state(self) -> dict:
        return _mock_unified_state()

    def test_technical_analyst_schema(self, state: dict):
        out = QQQTechnicalAnalyst().analyze(state)
        assert out["rsi_status"] in ("OVERSOLD", "OVERBOUGHT", "NEUTRAL")
        assert out["proximity_status"] in ("NEAR_SUPPORT", "NEAR_RESISTANCE", "MID_RANGE")
        assert out["trend_signal"] == "BULLISH"
        assert out["confidence_level"] in ("High", "Medium", "Low")
        assert isinstance(out["missing_fields"], list)
        assert "murphy_trend_hierarchy" in out
        assert "volume_confirmation" in out
        assert "trap_alert" in out

    def test_macro_analyst_schema(self, state: dict):
        out = QQQMacroAnalyst().analyze(state)
        assert out["volatility_regime"] in ("LOW_VOLATILITY", "ELEVATED", "HIGH_ALERT")
        assert out["yield_impact"] in ("DRAG_ON_TECH", "FAVORABLE", "NEUTRAL")
        assert out["macro_bias"] in ("RISK_ON", "RISK_OFF", "NEUTRAL")
        assert out["macro_bias"] == "RISK_ON"  # vix 14, tnx 4.0

    def test_holdings_analyst_schema(self, state: dict):
        out = QQQHoldingsAnalyst().analyze(state)
        assert out["mega_cap_weight_sum"] == 35.5
        assert out["concentration_risk"] == "HIGH"
        assert out["primary_sector"] == "Technology"

    def test_catalyst_analyst_schema(self, state: dict):
        out = QQQCatalystAnalyst().analyze(state)
        assert isinstance(out["upcoming_events"], list)
        assert out["upcoming_events"] == []
        assert out["event_risk_level"] == "UNKNOWN"
        assert all("date" in e and "event" in e for e in out["upcoming_events"])

    def test_risk_analyst_targets_and_rr(self, state: dict):
        out = QQQRiskAnalyst().analyze(state)
        close = 500.0
        expected_downside = 480.0  # max support below close
        expected_upside = 510.0  # min resistance above close
        expected_risk = close - expected_downside
        expected_reward = expected_upside - close
        expected_rr = round(expected_reward / expected_risk, 2)

        assert out["downside_target"] == expected_downside
        assert out["upside_target"] == expected_upside
        assert out["reward_to_risk_ratio"] == expected_rr
        assert out["reward_to_risk_ratio"] == 0.5
        assert out["risk_profile"] == "AGGRESSIVE"  # R:R < 2.0

    def test_risk_analyst_conservative_profile(self, state: dict):
        state = dict(state)
        state["support_resistance"] = {
            "supports": [490.0, 470.0],
            "resistances": [530.0, 550.0],
        }
        out = QQQRiskAnalyst().analyze(state)
        # downside 490, upside 530 → risk 10, reward 30 → R:R 3.0
        assert out["reward_to_risk_ratio"] == 3.0
        assert out["risk_profile"] == "CONSERVATIVE"

    def test_final_thesis_score_math(self, state: dict):
        technical = QQQTechnicalAnalyst().analyze(state)
        macro = QQQMacroAnalyst().analyze(state)
        holdings = QQQHoldingsAnalyst().analyze(state)
        catalyst = QQQCatalystAnalyst().analyze(state)
        risk = QQQRiskAnalyst().analyze(state)

        partial = {
            "technical": technical,
            "macro": macro,
            "holdings": holdings,
            "catalyst": catalyst,
            "risk": risk,
        }
        out = QQQFinalThesisAnalyst().analyze(partial)

        # Base 5.0 + BULLISH 1.5 + RISK_ON 1.0 + volume Confirmed 0.25; R:R 0.5 (no bonus)
        assert out["tracking_score"] == 7.8
        assert out["overall_bias"] == "BULLISH"
        assert out["confidence_level"] in ("High", "Medium", "Low")
        assert "research synthesis" in out["narrative"].lower()
        assert isinstance(out["missing_fields"], list)

    def test_final_thesis_bearish_floor(self, state: dict):
        state = dict(state)
        state["trend"]["classification"] = "BEARISH"
        state["macro"]["vix"] = 30.0
        state["market_data"]["rsi_14"] = 75.0
        technical = QQQTechnicalAnalyst().analyze(state)
        macro = QQQMacroAnalyst().analyze(state)
        risk = QQQRiskAnalyst().analyze(state)
        partial = {
            "technical": technical,
            "macro": macro,
            "holdings": QQQHoldingsAnalyst().analyze(state),
            "catalyst": QQQCatalystAnalyst().analyze(state),
            "risk": risk,
        }
        out = QQQFinalThesisAnalyst().analyze(partial)
        # 5 - 1.5 (bearish) - 1.0 (risk off) - 0.5 (overbought) + 0.25 (volume confirmed) = 2.25 → 2.2
        assert out["tracking_score"] == 2.2
        assert out["overall_bias"] == "BEARISH"


class TestRunAnalystNetworkExport:
    def test_analyst_evaluations_json_export(self, tmp_path):
        state = _mock_unified_state()
        qqq_dir = tmp_path / "QQQ"
        qqq_dir.mkdir()
        state_path = qqq_dir / "unified_state.json"
        state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

        result = run_analyst_network(state_path)

        assert result["ticker"] == "QQQ"
        assert result["source_state"] == str(state_path)
        for desk in ("technical", "macro", "holdings", "catalyst", "risk", "final_thesis"):
            assert desk in result
            assert isinstance(result[desk], dict)

        eval_path = qqq_dir / "analyst_evaluations.json"
        assert eval_path.is_file()
        assert result["output_path"] == str(eval_path)

        on_disk = json.loads(eval_path.read_text(encoding="utf-8"))
        assert on_disk["final_thesis"]["tracking_score"] == result["final_thesis"]["tracking_score"]
        assert on_disk["risk"]["reward_to_risk_ratio"] == 0.5

    def test_catalyst_does_not_invent_events(self):
        out = QQQCatalystAnalyst().analyze({})
        assert out["event_risk_level"] == "UNKNOWN"
        assert out["upcoming_events"] == []
        assert out["confidence_level"] == "Low"
        assert "catalyst.verified_event_calendar" in out["missing_fields"]
