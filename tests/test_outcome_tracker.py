"""Tests for JOURNAL1 outcome tracker."""

from __future__ import annotations

from unittest.mock import patch

from src.research.outcome_tracker import _compute_outcome_label, update_single_entry


def test_target_hit_detected():
    entry = {
        "ticker": "PLTR",
        "status": "open",
        "entry_price_reference": 20.0,
        "target_price": 25.0,
        "invalidation_price": 18.0,
        "outcome": {},
    }
    with patch("src.research.outcome_tracker._fetch_price", return_value=(26.0, "yahoo")), patch(
        "src.research.outcome_tracker._fetch_historical_close", return_value=20.0
    ):
        updated = update_single_entry(entry, safe=True)
    assert updated["outcome"]["target_hit"] is True
    assert updated["status"] == "target_hit"


def test_invalidation_hit_detected():
    entry = {
        "ticker": "PLTR",
        "status": "open",
        "entry_price_reference": 20.0,
        "target_price": 30.0,
        "invalidation_price": 19.0,
        "outcome": {},
    }
    with patch("src.research.outcome_tracker._fetch_price", return_value=(18.0, "yahoo")), patch(
        "src.research.outcome_tracker._fetch_historical_close", return_value=20.0
    ):
        updated = update_single_entry(entry, safe=True)
    assert updated["outcome"]["invalidation_hit"] is True


def test_missing_price_data_safe():
    entry = {"ticker": "ZZZZ", "status": "open", "entry_price_reference": 10.0, "outcome": {}}
    with patch("src.research.outcome_tracker._fetch_price", return_value=(None, "missing")):
        updated = update_single_entry(entry, safe=True)
    assert updated["outcome"]["outcome_label"] == "Data Missing"


def test_benchmark_relative_return():
    entry = {
        "ticker": "PLTR",
        "status": "open",
        "entry_price_reference": 100.0,
        "target_price": 120.0,
        "invalidation_price": 90.0,
        "outcome": {},
    }

    def _price(t, safe=True):
        return { "PLTR": (105.0, "y"), "SPY": (102.0, "y"), "QQQ": (103.0, "y") }.get(t.upper(), (None, "m"))

    with patch("src.research.outcome_tracker._fetch_price", side_effect=lambda t, safe=True: _price(t)), patch(
        "src.research.outcome_tracker._fetch_historical_close", return_value=100.0
    ):
        updated = update_single_entry(entry, safe=True)
    assert updated["outcome"]["relative_return_vs_spy"] is not None


def test_outcome_label_no_buy_sell():
    label = _compute_outcome_label(target_hit=False, invalidation_hit=False, rel_spy=2.0, data_missing=False)
    assert "buy" not in label.lower()
    assert label == "Outperformed Benchmark"
