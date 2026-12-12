"""Backtest cache handoff into scan records."""

from __future__ import annotations

from src.data.datafill.enrichment_bridge import _apply_backtest_cache


def test_backtest_cache_applied_to_record():
    rec = {"ticker": "PLTR", "analyst_reports": {}}
    _apply_backtest_cache(
        rec,
        {
            "dependability_label": "DEVELOPING",
            "sample_size": 18,
            "historical_win_rate": 0.56,
            "insufficient_sample_warning": False,
        },
    )
    assert rec["historical_dependability_label"] == "DEVELOPING"
    assert rec["analyst_reports"]["backtest"]["backtest_edge_label"] == "DEVELOPING"
    assert rec["historical_sample_size"] == 18
