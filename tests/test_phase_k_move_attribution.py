"""Phase K — Move attribution engine."""

import os
import sys
from datetime import datetime, timedelta
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.opportunity.scoring import rank_opportunities
from src.strategy.catalyst_intelligence import clear_catalyst_cache
from src.strategy.move_attribution import enrich_move_attribution


def _ohlcv(days: int = 40, *, ramp_up: bool = False) -> pd.DataFrame:
    dates = pd.date_range(end=datetime.now(), periods=days, freq="D")
    if ramp_up:
        close = 90 + np.linspace(0, 15, days) + np.random.randn(days) * 0.2
        vol = np.full(days, 900_000.0)
        vol[-5:] = 2_200_000.0
    else:
        close = 100 + np.cumsum(np.random.randn(days) * 0.3)
        vol = np.full(days, 1_000_000.0)
    return pd.DataFrame(
        {"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": vol},
        index=dates,
    )


def _base_record(**overrides):
    rec = {
        "ticker": "AMD",
        "scan_group": "semiconductor_leaders",
        "sector": "Technology",
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "primary_trend": "strong_bullish",
        "macro_context": "risk_on",
        "patterns": ["ascending triangle"],
        "data_sources": {"fundamentals": "missing", "earnings": "missing", "news": "missing"},
        "technical_features": {
            "trend_strength": "strong",
            "volume_regime": "normal",
            "obv_trend": "rising",
        },
        "sector_aligned": False,
        "catalyst_type": "unknown",
        "move_quality": "Unknown",
    }
    rec.update(overrides)
    return rec


@pytest.fixture(autouse=True)
def _clear_cache():
    clear_catalyst_cache()
    yield
    clear_catalyst_cache()


class TestPhaseKMoveAttribution:
    def test_volume_driven_move_detected(self):
        df = _ohlcv(ramp_up=True)
        rec = _base_record(
            technical_features={"trend_strength": "strong", "volume_regime": "high", "obv_trend": "rising"},
            catalyst_type="unusual volume",
            catalyst_volume_spike_ratio=1.6,
        )
        with patch("src.strategy.move_attribution._fetch_ohlcv", return_value=df):
            out = enrich_move_attribution(rec)
        assert out["volume_confirmation"] == "Confirmed"
        assert out["likely_move_driver"] in (
            "Momentum/volume-driven",
            "Mixed",
            "Technical-only",
        )
        assert out["move_attribution_summary"]
        assert "Likely driver:" in out["move_attribution_summary"]

    def test_sector_driven_when_sector_context_exists(self):
        rec = _base_record(
            sector_aligned=True,
            catalyst_type="sector momentum",
            move_quality="Sector-Driven Move",
            macro_context="risk_on",
            primary_trend="strong_bullish",
        )
        with patch("src.strategy.move_attribution._fetch_ohlcv", return_value=_ohlcv()):
            out = enrich_move_attribution(rec)
        assert out["sector_aligned"] is True
        assert out["likely_move_driver"] in ("Sector-driven", "Mixed", "Momentum/volume-driven")

    def test_quartr_earnings_influence_driver(self):
        recent = (datetime.now().date() - timedelta(days=5)).isoformat()
        rec = _base_record(
            last_earnings_date=recent,
            earnings_reaction_label="Strong Positive Reaction",
            quartr_summary_available=True,
            quartr_research_summary="Beat revenue; raised FY outlook and guidance",
            quartr_earnings_date=recent,
            management_tone_label="Bullish",
            earnings_quality_label="Strong",
        )
        with patch("src.strategy.move_attribution._fetch_ohlcv", return_value=_ohlcv(ramp_up=True)):
            out = enrich_move_attribution(rec)
        assert "near move window" in out["related_earnings_event"]
        assert out["likely_move_driver"] in ("Earnings-driven", "Guidance-driven", "Mixed")
        assert "Quartr" in out["related_earnings_event"]

    def test_unknown_when_insufficient_data(self):
        rec = _base_record(ticker="ZZZZ")
        with patch("src.strategy.move_attribution._fetch_ohlcv", return_value=pd.DataFrame()):
            out = enrich_move_attribution(rec)
        assert out["likely_move_driver"] == "Unknown"
        assert out["volume_confirmation"] == "Missing"
        assert out["move_start_date"] is None

    def test_fields_in_rank_json(self):
        rec = _base_record(sector_aligned=True, catalyst_type="sector momentum")
        with patch("src.strategy.catalyst_intelligence.fetch_earnings_context") as fe, patch(
            "src.strategy.catalyst_intelligence._fetch_ohlcv", return_value=_ohlcv()
        ), patch("src.strategy.move_attribution._fetch_ohlcv", return_value=_ohlcv()), patch(
            "src.strategy.company_evaluation.enrich_company_evaluation",
            return_value={"company_evaluation_label": "Missing Data"},
        ):
            fe.return_value = {
                "available": False,
                "source": "missing",
                "last_earnings_date": None,
                "next_earnings_date": None,
            }
            ranked = rank_opportunities([rec])
        row = ranked[0]
        assert "likely_move_driver" in row
        assert "move_attribution_summary" in row
        assert row["decision_summary"].get("move_attribution_line")

    def test_missing_data_does_not_crash(self):
        out = enrich_move_attribution({})
        assert out["likely_move_driver"] == "Unknown"
        assert "move_attribution_summary" in out
