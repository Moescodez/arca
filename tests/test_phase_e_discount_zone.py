"""Phase E — discount zone / low-point detector tests."""

from __future__ import annotations

from src.opportunity.discount_zone import (
    classify_discount_label,
    compute_discount_metrics,
    compute_discount_zone_score,
    enrich_discount_zone,
)
from src.opportunity.options_scoring import compute_watchlist_score
from src.opportunity.scoring import rank_opportunities


def _base(**overrides):
    rec = {
        "ticker": "NVDA",
        "setup_label": "B",
        "trade_bias": "long",
        "primary_trend": "bullish",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "current_price": 100.0,
        "key_levels": {"support": [95.0], "resistance": [115.0]},
        "technical_features": {
            "low_20d": 94.0,
            "low_50d": 90.0,
            "low_200d": 80.0,
            "ema_20": 98.0,
            "ema_50": 92.0,
            "volume_regime": "normal",
            "obv_trend": "rising",
            "atr": 3.0,
        },
        "rules_metadata": {"phase_aligned": True, "reversal_setup": False, "price_action_confirmed": True},
        "historical_dependability_label": "DEVELOPING",
    }
    rec.update(overrides)
    return rec


class TestDiscountZone:
    def test_near_support_scores_higher_than_extended(self):
        near = enrich_discount_zone(_base(current_price=95.5))
        extended = enrich_discount_zone(
            _base(
                current_price=112.0,
                key_levels={"support": [95.0], "resistance": [113.0]},
                technical_features={
                    "low_20d": 94.0,
                    "low_50d": 90.0,
                    "low_200d": 80.0,
                    "volume_regime": "normal",
                    "obv_trend": "flat",
                },
            )
        )
        assert near["discount_zone_score"] > extended["discount_zone_score"]
        assert near["discount_label"] in ("Near Support", "Deep Discount", "Accumulation Watch")
        assert extended["discount_label"] == "Extended / Chasing"

    def test_discount_label_appears_in_ranked_record(self):
        ranked = rank_opportunities([_base()])[0]
        assert ranked.get("discount_label")
        assert ranked.get("discount_zone_score") is not None
        assert ranked.get("distance_from_20d_low") is not None
        assert ranked.get("nearest_support") is not None

    def test_discount_score_affects_watchlist_ranking(self):
        near = _base(current_price=95.5)
        extended = _base(
            current_price=112.0,
            key_levels={"support": [95.0], "resistance": [113.0]},
            technical_features={
                "low_20d": 94.0,
                "low_50d": 90.0,
                "low_200d": 80.0,
                "volume_regime": "normal",
                "obv_trend": "flat",
            },
        )
        near.update(enrich_discount_zone(near))
        extended.update(enrich_discount_zone(extended))
        near_watch = compute_watchlist_score(near)
        extended_watch = compute_watchlist_score(extended)
        assert near_watch > extended_watch

    def test_accumulation_watch_flag(self):
        metrics = compute_discount_metrics(_base(current_price=96.0))
        label = classify_discount_label(_base(current_price=96.0), metrics)
        enriched = enrich_discount_zone(_base(current_price=96.0))
        assert enriched["accumulation_watch"] is True
        assert label in ("Accumulation Watch", "Near Support", "Deep Discount")

    def test_deep_discount_near_200d_low(self):
        rec = _base(current_price=82.0, key_levels={"support": [80.0], "resistance": [110.0]})
        enriched = enrich_discount_zone(rec)
        assert enriched["discount_label"] == "Deep Discount"
        assert enriched["discount_zone_score"] >= 80.0

    def test_metrics_include_distance_fields(self):
        metrics = compute_discount_metrics(_base())
        assert metrics["distance_from_20d_low"] is not None
        assert metrics["distance_from_50d_low"] is not None
        assert metrics["distance_from_200d_low"] is not None
        assert metrics["nearest_support"] == 95.0

    def test_reclaim_signal_when_price_above_support(self):
        enriched = enrich_discount_zone(_base(current_price=96.0))
        assert enriched["reclaim_signal"] is True

    def test_no_discount_when_mid_range(self):
        rec = _base(
            current_price=102.0,
            primary_trend="sideways",
            technical_features={
                "low_20d": 94.0,
                "low_50d": 90.0,
                "low_200d": 80.0,
                "ema_20": 100.0,
                "volume_regime": "normal",
                "obv_trend": "flat",
            },
        )
        label = classify_discount_label(rec, compute_discount_metrics(rec))
        score = compute_discount_zone_score(rec, compute_discount_metrics(rec), label)
        assert label in ("No Discount", "Pullback to Trend")
        assert score < 85.0
