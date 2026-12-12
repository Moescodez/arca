"""CHART-WATCHER1 — TradingView alert validation tests."""

from __future__ import annotations

from src.research.tradingview_alert_validation import validate_tradingview_alert


def _chart_state(*, above_vwap: bool = True, rsi: float = 55.0, patterns=None) -> dict:
    return {
        "ticker": "PLTR",
        "primary_timeframe": "1D",
        "timeframes": {
            "1D": {
                "status": "ok",
                "indicators": {
                    "status": "ok",
                    "vwap": {"available": True, "value": 130.0, "price_above_vwap": above_vwap},
                    "momentum": {"rsi_14": rsi},
                },
                "patterns": patterns or [],
            }
        },
    }


def test_tradingview_vwap_confirmed():
    alert = {"ticker": "PLTR", "alert_type": "close_above_vwap", "payload": {}}
    result = validate_tradingview_alert(alert, _chart_state(above_vwap=True))
    assert result["confirmed_by_local_data"] is True
    assert result["status"] == "confirmed"
    assert result["used_for_promotion"] is False


def test_tradingview_wedge_conflict():
    alert = {"ticker": "PLTR", "alert_type": "falling_wedge", "payload": {}}
    result = validate_tradingview_alert(alert, _chart_state(patterns=[]))
    assert result["conflict_with_local_data"] is True
    assert result["status"] == "conflict"


def test_tradingview_wedge_confirmed_when_local_matches():
    alert = {"ticker": "PLTR", "alert_type": "falling_wedge", "payload": {}}
    patterns = [{"pattern_name": "falling_wedge_candidate", "confidence": 0.58}]
    result = validate_tradingview_alert(alert, _chart_state(patterns=patterns))
    assert result["confirmed_by_local_data"] is True


def test_missing_local_data_manual_review():
    alert = {"ticker": "PLTR", "alert_type": "close_above_vwap", "payload": {}}
    state = {"ticker": "PLTR", "primary_timeframe": "1D", "timeframes": {"1D": {"status": "missing"}}}
    result = validate_tradingview_alert(alert, state)
    assert result["status"] == "manual_review_required"
    assert "chart-watch" in result["detail"].lower() or "missing" in result["detail"].lower()
