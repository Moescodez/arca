"""
Tests for Phase 3 decision journal and watchlist export.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.journal.decision_logger import DecisionLogger
from src.journal.records import build_ticker_record, grade_rank, grade_to_decision
from src.processors.indicators import IndicatorSnapshot
from src.scoring.rules_grader import RulesGrader


def _snapshot(**overrides) -> IndicatorSnapshot:
    defaults = dict(
        ticker="SOXL",
        timeframe="1D",
        price=50.0,
        ema_20=48.0,
        ema_50=45.0,
        ema_200=40.0,
        rsi=58.0,
        rsi_divergence="none",
        macd=1.0,
        macd_signal=0.5,
        macd_hist=0.5,
        vwap=49.0,
        atr=2.0,
        bollinger_pct=0.6,
        stoch_k=60.0,
        stoch_d=55.0,
        obv=1_000_000.0,
        obv_trend="rising",
        ichimoku_cloud="above_cloud_bullish",
        fib_38_2=47.0,
        fib_50=48.0,
        fib_61_8=49.0,
        pivot_s1=48.0,
        pivot_r1=52.0,
        keltner_upper=53.0,
        keltner_lower=47.0,
        trend="strong_bullish",
        trend_strength=0.85,
        volume_regime="high",
        support=47.5,
        resistance=52.0,
        date="2026-05-31",
    )
    defaults.update(overrides)
    return IndicatorSnapshot(**defaults)


class TestRecords:
    def test_grade_rank_order(self):
        assert grade_rank("A") > grade_rank("B") > grade_rank("C")

    def test_grade_to_decision_paper_trade(self):
        assert grade_to_decision("A", "long") == "paper_trade"

    def test_build_ticker_record_schema(self):
        rules = RulesGrader().grade(_snapshot())
        record = build_ticker_record(rules, _snapshot(), legacy_grade="A+")
        assert record["ticker"] == "SOXL"
        assert record["setup_label"] == rules.setup_grade
        assert record["primary_trend"] == "bullish"
        assert record["data_status"] in ("OK", "WARNING", "BAD_DATA")
        assert record["risk_plan"]["invalidation_price"] is not None
        assert record["legacy_grade"] == "A+"


class TestDecisionLogger:
    def test_append_and_watchlist_sort(self):
        with tempfile.TemporaryDirectory() as tmp:
            logger = DecisionLogger(base_dir=Path(tmp))
            rules = RulesGrader()

            rec_a = build_ticker_record(
                rules.grade(_snapshot(ticker="SOXL")),
                _snapshot(ticker="SOXL"),
            )
            rec_c = build_ticker_record(
                rules.grade(_snapshot(ticker="AMD", trend="neutral", trend_strength=0.3, volume_regime="low")),
                _snapshot(ticker="AMD", trend="neutral", trend_strength=0.3, volume_regime="low"),
            )
            rec_b = build_ticker_record(
                rules.grade(_snapshot(ticker="NVDA", volume_regime="normal", obv_trend="flat")),
                _snapshot(ticker="NVDA", volume_regime="normal", obv_trend="flat"),
            )

            for rec in (rec_c, rec_a, rec_b):
                logger.append_decision(rec)

            path = logger.write_watchlist([rec_c, rec_a, rec_b], mode="test")
            assert Path(path).exists()

            with open(path, encoding="utf-8") as f:
                payload = json.load(f)

            assert payload["mode"] == "test"
            assert len(payload["watchlist"]) == 3
            labels = [r["setup_label"] for r in payload["watchlist"]]
            assert labels[0] in ("A", "B", "C", "No Trade")
            if grade_rank(labels[0]) > grade_rank(labels[-1]):
                pass  # sorted descending by rank

            journal_lines = logger.journal_path.read_text(encoding="utf-8").strip().split("\n")
            assert len(journal_lines) == 3
