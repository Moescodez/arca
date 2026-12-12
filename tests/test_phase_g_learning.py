"""Phase G — learning loop / idea engine tests."""

from __future__ import annotations

import json
from pathlib import Path

from src.learning.idea_bank import IdeaBank
from src.learning.idea_engine import build_idea_from_record, build_ideas_from_records
from src.learning.learning_loop import LearningLoop
from src.learning.observation_tracker import ObservationTracker
from src.opportunity.category_mapping import enrich_opportunity_metadata
from src.opportunity.scoring import rank_opportunities


def _ranked_record(**overrides):
    rec = {
        "ticker": "NVDA",
        "setup_label": "B",
        "trade_bias": "long",
        "primary_trend": "bullish",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "current_price": 100.0,
        "sector": "Technology",
        "setup_style_category": "Bullish Continuation",
        "key_levels": {"support": [95.0], "resistance": [110.0]},
        "technical_features": {
            "low_20d": 94.0,
            "low_50d": 90.0,
            "low_200d": 80.0,
            "atr": 4.0,
            "volume_regime": "high",
            "obv_trend": "rising",
        },
        "rules_metadata": {"phase_aligned": True, "reversal_setup": False},
        "risk_plan": {"rr_quality": "GOOD", "risk_reward_ratio": 2.0},
        "historical_dependability_label": "DEVELOPING",
        "patterns": ["Bull Flag"],
    }
    rec.update(overrides)
    enriched = enrich_opportunity_metadata(
        rec,
        universe_key="custom",
        universe_label="Custom",
        default_category="AI & Semiconductors",
    )
    return rank_opportunities([enriched])[0]


class TestIdeaBank:
    def test_idea_bank_writes_and_reads(self, tmp_path):
        bank = IdeaBank(tmp_path / "idea_bank.json")
        idea = {
            "id": "NVDA-test",
            "created_at": "2026-06-01T00:00:00+00:00",
            "ticker": "NVDA",
            "idea_type": "bullish continuation",
            "idea_reason": "test",
            "why_now": "now",
            "what_to_confirm": "confirm",
            "what_invalidates_it": "invalidate",
            "recommended_next_action": "watch",
        }
        bank.add_ideas([idea])
        loaded = bank.load()
        assert len(loaded) == 1
        assert loaded[0]["ticker"] == "NVDA"
        assert json.loads(bank.path.read_text(encoding="utf-8"))["ideas"]

    def test_idea_fields_present(self):
        idea = build_idea_from_record(_ranked_record())
        assert idea is not None
        for field in (
            "idea_type",
            "idea_reason",
            "why_now",
            "what_to_confirm",
            "what_invalidates_it",
            "recommended_next_action",
        ):
            assert idea.get(field)


class TestObservationTracker:
    def test_repeated_weak_pattern_creates_avoid_note(self, tmp_path):
        tracker = ObservationTracker(
            log_path=tmp_path / "observations.jsonl",
            tier_snapshot_path=tmp_path / "tier_snapshot.json",
        )
        weak = _ranked_record(
            historical_dependability_label="AVOID",
            avoid_label="AVOID",
            patterns=["Head & Shoulders"],
            setup_style_category=None,
        )
        for _ in range(3):
            tracker.ingest_scan_records([weak])
        notes = tracker.recurring_notes()
        assert any(n["note_type"] == "avoid_pattern" for n in notes)

    def test_repeated_sector_strength_creates_watch_note(self, tmp_path):
        tracker = ObservationTracker(
            log_path=tmp_path / "observations.jsonl",
            tier_snapshot_path=tmp_path / "tier_snapshot.json",
        )
        batch = [
            _ranked_record(ticker="NVDA", sector="Technology"),
            _ranked_record(ticker="AMD", sector="Technology"),
            _ranked_record(ticker="AVGO", sector="Technology"),
        ]
        for _ in range(3):
            tracker.ingest_scan_records(batch)
        notes = tracker.recurring_notes()
        assert any(n["note_type"] == "watch_sector" for n in notes)

    def test_tier_improvement_observation(self, tmp_path):
        tracker = ObservationTracker(
            log_path=tmp_path / "observations.jsonl",
            tier_snapshot_path=tmp_path / "tier_snapshot.json",
        )
        avoid = _ranked_record(
            ticker="INTC",
            opportunity_tier="Avoid / Weak Setups",
            historical_dependability_label="WEAK",
        )
        tracker.ingest_scan_records([avoid])
        improved = _ranked_record(
            ticker="INTC",
            opportunity_tier="Watchlist Candidates",
            historical_dependability_label="DEVELOPING",
        )
        observations = tracker.ingest_scan_records([improved])
        assert any(o["observation_type"] == "ticker_tier_improved" for o in observations)


class TestLearningLoop:
    def test_process_scan_generates_ideas(self, tmp_path):
        loop = LearningLoop(base_dir=tmp_path)
        records = [
            _ranked_record(ticker="NVDA"),
            _ranked_record(ticker="AMD", setup_style_category="Bullish Continuation"),
        ]
        payload = loop.process_scan(records)
        assert payload["ideas_generated"] >= 1
        assert payload["ideas_in_bank"] >= 1
        assert Path(tmp_path / "logs" / "learning" / "idea_bank.json").exists()

    def test_weekly_review_generates_summary(self, tmp_path):
        loop = LearningLoop(base_dir=tmp_path)
        loop.process_scan([_ranked_record()])
        review = loop.generate_weekly_review(reports_dir=tmp_path / "reports")
        assert review.get("summary")
        assert "report_paths" in review
        assert Path(review["report_paths"]["json"]).exists()
        assert Path(review["report_paths"]["markdown"]).exists()
        md = Path(review["report_paths"]["markdown"]).read_text(encoding="utf-8")
        assert "Weekly Learning Review" in md

    def test_build_ideas_from_multiple_records(self):
        ideas = build_ideas_from_records(
            [_ranked_record(ticker="NVDA"), _ranked_record(ticker="XOM", setup_style_category="Bearish Continuation", trade_bias="short", primary_trend="bearish")]
        )
        assert len(ideas) >= 1

    def test_recommended_action_uses_manual_research_wording(self):
        idea = build_idea_from_record(
            _ranked_record(opportunity_tier="Watchlist Candidates")
        )
        assert idea is not None
        action = idea.get("recommended_next_action", "")
        assert "manual research review only" in action.lower()
        assert "live execution" not in action.lower()
