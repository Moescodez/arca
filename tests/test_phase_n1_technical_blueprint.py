"""Phase N1 — Technical Analyst blueprint lock."""

from __future__ import annotations

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configs.technical_blueprint import BLUEPRINT_WEIGHT_TOTAL, TECHNICAL_CATEGORY_KEYS
from src.opportunity.analyst_reports import build_analyst_reports
from src.opportunity.grouping import build_grouped_opportunities, format_grouped_console
from src.opportunity.scoring import rank_opportunities
from src.strategy.technical_analyst import (
    apply_technical_blueprint,
    build_technical_analyst_report,
    evaluate_technical_categories,
)


def _strong_record(**overrides):
    rec = {
        "ticker": "NVDA",
        "setup_label": "A",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "primary_trend": "strong_bullish",
        "market_phase": "public_participation",
        "patterns": ["ascending triangle", "bull flag"],
        "rules_metadata": {
            "phase_aligned": True,
            "price_action_confirmed": True,
            "counter_trend": False,
            "reversal_setup": False,
        },
        "technical_features": {
            "trend_strength": 0.72,
            "volume_regime": "high",
            "volume_confirmation": "yes",
            "obv_trend": "rising",
            "rsi": 58.0,
        },
        "volume_confirmation": "Confirmed",
        "risk_plan": {
            "rr_quality": "GOOD",
            "invalidation_quality": "GOOD",
            "risk_reward_ratio": 2.2,
            "invalidation_price": 120.0,
        },
        "discount_label": "Near Support",
        "discount_zone_score": 68.0,
        "nearest_support": 118.0,
        "distance_from_20d_low": 6.0,
        "key_levels": {"support": [118.0], "resistance": [135.0]},
        "historical_dependability_label": "DEVELOPING",
        "historical_false_breakout_rate": 28.0,
        "backtest_context_available": True,
        "best_timeframes": ["1D", "1W"],
        "data_confidence_score": 0.82,
        "current_price": 128.0,
        "company_evaluation_label": "Strong Foundation",
        "company_evaluation_score": 80.0,
        "historical_dependability_label": "DEVELOPING",
    }
    rec.update(overrides)
    return rec


class TestTechnicalBlueprintConfig:
    def test_weights_total_100(self):
        assert BLUEPRINT_WEIGHT_TOTAL == 100
        assert len(TECHNICAL_CATEGORY_KEYS) == 13


class TestTechnicalBlueprintScoring:
    def test_grade_a_b_c_mapping(self):
        for grade in ("A", "B", "C"):
            rec = _strong_record(setup_label=grade)
            desk = build_technical_analyst_report({**rec, **apply_technical_blueprint(rec)})
            assert desk["technical_grade"] == grade

        nt = _strong_record(setup_label="No Trade", trade_bias="watch")
        desk = build_technical_analyst_report({**nt, **apply_technical_blueprint(nt)})
        assert desk["technical_grade"] == "No Trade"
        assert desk["rules_grade_research_label"] == "Weak Evidence"

    def test_missing_ohlcv_does_not_crash(self):
        rec = _strong_record(data_status="BAD_DATA", data_sources={"market_data": "missing"})
        updates = apply_technical_blueprint(rec)
        desk = build_technical_analyst_report({**rec, **updates})
        assert desk["technical_score"] is None
        assert len(desk.get("technical_evidence") or []) == 13
        assert all(r["missing_data"] for r in desk["technical_evidence"])

    def test_weak_volume_appears_as_risk(self):
        rec = _strong_record(volume_confirmation="Not confirmed", technical_features={
            **_strong_record()["technical_features"],
            "volume_confirmation": "no",
        })
        updates = apply_technical_blueprint(rec)
        assert "Weak volume" in " ".join(updates["_technical_risks"])

    def test_bad_rr_appears_as_risk(self):
        rec = _strong_record(risk_plan={"rr_quality": "BAD", "invalidation_quality": "OK", "risk_reward_ratio": 0.4})
        updates = apply_technical_blueprint(rec)
        risks = " ".join(updates["_technical_risks"])
        assert "R/R" in risks or "Bad" in risks

    def test_backtest_avoid_caution(self):
        rec = _strong_record(historical_dependability_label="AVOID", backtest_context_available=True)
        updates = apply_technical_blueprint(rec)
        assert any("AVOID" in r for r in updates["_technical_risks"])

    def test_analyst_technical_required_fields(self):
        rec = _strong_record()
        desk = build_analyst_reports({**rec, **apply_technical_blueprint(rec)})["technical"]
        for key in (
            "technical_score",
            "technical_grade",
            "technical_bias",
            "category_scores",
            "technical_strengths",
            "technical_risks",
            "missing_technical_inputs",
            "technical_confidence",
            "technical_summary",
        ):
            assert key in desk
        assert len(desk["category_scores"]) == 13

    def test_json_contains_evidence(self):
        ranked = rank_opportunities([_strong_record()])[0]
        tech = ranked["analyst_reports"]["technical"]
        assert "technical_evidence" in tech or len(tech.get("category_scores", {})) == 13
        blob = json.dumps(tech)
        assert "technical_grade" in blob

    def test_compact_console_still_works(self):
        ranked = rank_opportunities([_strong_record()])[0]
        text = format_grouped_console(
            build_grouped_opportunities([ranked]),
            ranked=[ranked],
            verbose=False,
        )
        assert "RANKED RESEARCH BOARD SUMMARY" in text
        assert "Technical:" in text
        assert "Fundamentals:" in text


class TestExampleTechnicalOutputs:
    def test_amd_nvda_pltr_examples(self):
        examples = {
            "AMD": _strong_record(ticker="AMD", setup_label="B"),
            "NVDA": _strong_record(ticker="NVDA", setup_label="A"),
            "PLTR": _strong_record(ticker="PLTR", setup_label="B", volume_confirmation="Not confirmed"),
        }
        for symbol, rec in examples.items():
            desk = build_technical_analyst_report({**rec, **apply_technical_blueprint(rec)})
            assert desk["technical_summary"].startswith("Technical desk:")
            assert desk["technical_grade"] == rec["setup_label"]
            scores, missing, rows = evaluate_technical_categories(rec)
            assert len(rows) == 13
