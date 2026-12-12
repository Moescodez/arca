"""Phase O1 — Catalyst / Quartr Analyst blueprint."""

from __future__ import annotations

import inspect
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configs.catalyst_quartr_blueprint import (
    BLUEPRINT_WEIGHT_TOTAL,
    CATALYST_QUARTR_CATEGORY_WEIGHTS,
)
from src.opportunity.analyst_reports import build_analyst_reports
from src.opportunity.grouping import build_grouped_opportunities, format_grouped_console
from src.opportunity.scoring import rank_opportunities
from src.strategy.catalyst_quartr_analyst import (
    apply_catalyst_quartr_blueprint,
    build_catalyst_quartr_analyst_report,
)
from src.strategy.move_attribution import enrich_move_attribution
from src.strategy.quartr_research import enrich_quartr_research


def _base_record(**overrides):
    rec = {
        "ticker": "AMD",
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "primary_trend": "bullish",
        "macro_context": "risk_on",
        "catalyst_type": "sector momentum",
        "move_quality": "Sector-Driven Move",
        "catalyst_score": 62.0,
        "catalyst_summary": "AMD: likely sector momentum — Sector-Driven Move.",
        "earnings_reaction_label": "No Clear Reaction",
        "last_earnings_date": "2026-04-15",
        "sector_aligned": True,
        "market_aligned": True,
        "volume_confirmation": "Confirmed",
        "catalyst_volume_spike_ratio": 1.5,
        "data_sources": {"news": "available"},
        "data_integrations": {
            "earnings": "yahoo",
            "quartr_research": "missing",
            "move_attribution": "available",
        },
    }
    rec.update(overrides)
    return rec


REQUIRED_DESK_KEYS = (
    "catalyst_score",
    "catalyst_grade",
    "catalyst_label",
    "move_driver",
    "earnings_reaction",
    "management_tone",
    "guidance_summary",
    "quartr_notes_summary",
    "category_scores",
    "catalyst_strengths",
    "catalyst_risks",
    "missing_catalyst_inputs",
    "catalyst_confidence",
    "catalyst_summary",
    "catalyst_type",
    "move_quality",
    "likely_move_driver",
    "earnings_reaction_label",
    "management_tone_label",
    "quartr_research_summary",
    "move_attribution_summary",
)


class TestO1BlueprintConfig:
    def test_catalyst_weights_total_100(self):
        assert BLUEPRINT_WEIGHT_TOTAL == 100
        assert sum(int(c["weight"]) for c in CATALYST_QUARTR_CATEGORY_WEIGHTS) == 100


class TestO1MissingQuartr:
    def test_missing_quartr_notes_do_not_crash(self):
        rec = _base_record()
        desk = build_catalyst_quartr_analyst_report(rec)
        assert desk["quartr_notes_summary"] is None
        assert "Quartr" in " ".join(desk["missing_catalyst_inputs"] + [desk["guidance_summary"] or ""])

    def test_missing_quartr_lowers_confidence_for_earnings_driver(self):
        rec = _base_record(
            likely_move_driver="Earnings-driven",
            catalyst_type="earnings",
            earnings_reaction_label="Strong Positive Reaction",
        )
        desk = build_catalyst_quartr_analyst_report({**rec, **apply_catalyst_quartr_blueprint(rec)})
        assert desk["catalyst_confidence"] == "low"


class TestO1MoveDriverMapping:
    def test_earnings_driven_move_maps(self):
        rec = _base_record(
            likely_move_driver="Earnings-driven",
            catalyst_type="earnings",
            earnings_reaction_label="Strong Positive Reaction",
            last_earnings_date="2026-05-28",
        )
        desk = build_catalyst_quartr_analyst_report({**rec, **apply_catalyst_quartr_blueprint(rec)})
        assert desk["move_driver"] == "Earnings-driven"
        assert "Earnings-driven" in desk["catalyst_label"]
        assert desk["category_scores"].get("move_attribution", 0) >= 80

    def test_sector_driven_move_maps(self):
        rec = _base_record(
            likely_move_driver="Sector-driven",
            catalyst_type="sector momentum",
            sector_aligned=True,
        )
        desk = build_catalyst_quartr_analyst_report({**rec, **apply_catalyst_quartr_blueprint(rec)})
        assert desk["move_driver"] == "Sector-driven"
        assert desk["category_scores"].get("sector_alignment", 0) >= 75

    def test_volume_momentum_move_maps(self):
        rec = _base_record(
            likely_move_driver="Momentum/volume-driven",
            catalyst_type="unusual volume",
            volume_confirmation="Confirmed",
            catalyst_volume_spike_ratio=1.6,
        )
        desk = build_catalyst_quartr_analyst_report({**rec, **apply_catalyst_quartr_blueprint(rec)})
        assert desk["move_driver"] == "Momentum/volume-driven"
        assert desk["category_scores"].get("volume_confirmation", 0) >= 80

    def test_unknown_driver_low_confidence(self):
        rec = _base_record(
            likely_move_driver="Unknown",
            catalyst_type="unknown",
            move_quality="Unknown",
            sector_aligned=None,
            market_aligned=None,
            volume_confirmation="Missing",
            catalyst_score=None,
            last_earnings_date=None,
        )
        desk = build_catalyst_quartr_analyst_report({**rec, **apply_catalyst_quartr_blueprint(rec)})
        assert desk["move_driver"] == "Unknown"
        assert desk["catalyst_confidence"] == "low"


class TestO1AnalystReportsDesk:
    def test_catalyst_quartr_has_required_fields(self):
        rec = _base_record(likely_move_driver="Sector-driven")
        rec.update(enrich_move_attribution(rec))
        rec.update(apply_catalyst_quartr_blueprint(rec))
        desk = build_analyst_reports(rec)["catalyst_quartr"]
        for key in REQUIRED_DESK_KEYS:
            assert key in desk, f"missing {key}"

    def test_compact_console_still_works(self):
        ranked = rank_opportunities([_base_record(ticker="PLTR", likely_move_driver="Sector-driven")])
        payload = build_grouped_opportunities(ranked)
        text = format_grouped_console(payload, ranked=ranked, verbose=False)
        assert "RANKED RESEARCH BOARD SUMMARY" in text


class TestO1NoScoringChanges:
    def test_phase_i_catalyst_score_preserved_on_record(self):
        rec = _base_record(catalyst_score=55.5)
        rec.update(apply_catalyst_quartr_blueprint(rec))
        assert rec["catalyst_score"] == 55.5

    def test_rank_opportunities_signature_unchanged(self):
        from src.opportunity import scoring

        sig = inspect.signature(scoring.rank_opportunities)
        assert "records" in sig.parameters


class TestO1Examples:
    @pytest.mark.parametrize(
        "ticker,driver",
        [
            ("AMD", "Sector-driven"),
            ("NVDA", "Earnings-driven"),
            ("PLTR", "Momentum/volume-driven"),
        ],
    )
    def test_example_desk_outputs(self, ticker, driver):
        rec = _base_record(
            ticker=ticker,
            likely_move_driver=driver,
            move_attribution_summary=f"{ticker}: likely driver {driver}.",
        )
        if driver == "Earnings-driven":
            rec["catalyst_type"] = "earnings"
            rec["earnings_reaction_label"] = "Strong Positive Reaction"
        elif driver == "Momentum/volume-driven":
            rec["catalyst_type"] = "unusual volume"
        rec.update(apply_catalyst_quartr_blueprint(rec))
        desk = build_catalyst_quartr_analyst_report(rec)
        assert desk["catalyst_grade"] in ("A", "B", "C", "D", "F", "N/A")
        assert desk["catalyst_summary"]
        assert driver in desk["catalyst_label"]
