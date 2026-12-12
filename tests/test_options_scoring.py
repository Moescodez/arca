"""Phase B — options opportunity scoring tests."""

from __future__ import annotations

from src.opportunity.options_scoring import (
    classify_options_label,
    compute_options_opportunity_score,
    enrich_opportunity_scores,
    format_options_console_line,
)
from src.opportunity.scoring import rank_opportunities
from src.opportunity.tiers import build_opportunity_tiers, is_trade_ready


def _base(**overrides):
    rec = {
        "ticker": "NVDA",
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "data_confidence_score": 80,
        "current_price": 100.0,
        "technical_features": {
            "atr": 3.5,
            "volume_regime": "high",
            "trend_strength": 0.8,
        },
        "key_levels": {"support": [95.0], "resistance": [110.0]},
        "rules_metadata": {"phase_aligned": True, "reversal_setup": False},
        "risk_plan": {"rr_quality": "GOOD", "risk_reward_ratio": 2.0},
        "historical_dependability_label": "DEVELOPING",
        "historical_false_breakout_rate": 30.0,
        "primary_trend": "bullish",
    }
    rec.update(overrides)
    return rec


class TestOptionsScoring:
    def test_bad_risk_blocks_options_suitability(self):
        rec = enrich_opportunity_scores(_base(risk_status="BAD_RISK", trade_allowed=False))
        assert rec["options_label"] in ("Too Risky", "Avoid Options")
        assert rec["options_label"] != "Options Suitable"

    def test_high_volatility_supports_options_score(self):
        low = compute_options_opportunity_score(
            _base(technical_features={"atr": 0.5, "volume_regime": "normal"})
        )
        high = compute_options_opportunity_score(
            _base(technical_features={"atr": 4.0, "volume_regime": "high"})
        )
        assert high > low

    def test_backtest_avoid_lowers_options_score(self):
        good = compute_options_opportunity_score(_base())
        bad_rec = _base(
            historical_dependability_label="AVOID",
            backtest_warning="AVOID",
            avoid_label="AVOID",
        )
        bad = compute_options_opportunity_score(bad_rec)
        from src.opportunity.options_scoring import compute_avoid_score

        avoid = compute_avoid_score(bad_rec)
        assert bad < good
        assert classify_options_label(bad_rec, bad, avoid) == "Avoid Options"

    def test_trade_allowed_false_not_trade_ready_but_watchlist(self):
        rec = _base(trade_allowed=False, setup_label="A")
        ranked = rank_opportunities([rec])[0]
        tiers = build_opportunity_tiers([ranked])
        assert not is_trade_ready(ranked)
        assert tiers["blocked_interesting"] or tiers["watchlist_candidates"]
        assert ranked["watchlist_score"] > 0

    def test_options_label_in_enriched_record(self):
        rec = enrich_opportunity_scores(_base())
        assert rec["options_opportunity_score"] > 0
        assert rec["options_label"] in (
            "Options Suitable",
            "Needs Chain Check",
            "Stock/ETF Better",
            "Too Risky",
            "Avoid Options",
        )
        assert rec["likely_option_style"] in ("call", "put", "spread", "avoid", "watch")
        assert rec["manual_chain_check_required"] is True

    def test_console_and_json_fields(self):
        rec = enrich_opportunity_scores(_base())
        text = format_options_console_line(rec)
        assert "Options Suitable" in text or "Score" in text
        assert rec.get("ticker", "?") in text or "?" in text
        assert rec["options_label"] in text
        assert "trade_ready_score" in rec
        assert "avoid_score" in rec

    def test_separate_scores_not_all_zero(self):
        rec = enrich_opportunity_scores(_base())
        assert rec["trade_ready_score"] > 0
        assert rec["watchlist_score"] > 0
        assert rec["options_opportunity_score"] > 0
