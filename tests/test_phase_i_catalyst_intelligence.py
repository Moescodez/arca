"""Phase I — Earnings + catalyst intelligence."""

import os
import sys
from datetime import datetime, timedelta
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.opportunity.scoring import rank_opportunities
from src.strategy.catalyst_intelligence import (
    clear_catalyst_cache,
    enrich_catalyst_intelligence,
    fetch_earnings_context,
)


def _ohlcv(days: int = 60, *, volume_mult: float = 1.0) -> pd.DataFrame:
    dates = pd.date_range(end=datetime.now(), periods=days, freq="D")
    close = 100 + np.cumsum(np.random.randn(days) * 0.5)
    vol = np.full(days, 1_000_000.0) * volume_mult
    vol[-1] = 2_500_000.0 * volume_mult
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
        "company_evaluation_label": "Good Speculative",
    }
    rec.update(overrides)
    return rec


@pytest.fixture(autouse=True)
def _clear():
    clear_catalyst_cache()
    yield
    clear_catalyst_cache()


class TestPhaseICatalystIntelligence:
    def test_earnings_missing_does_not_crash(self):
        with patch(
            "src.strategy.catalyst_intelligence.fetch_earnings_context",
            return_value={"available": False, "source": "missing", "last_earnings_date": None, "next_earnings_date": None},
        ), patch("src.strategy.catalyst_intelligence._fetch_ohlcv", return_value=pd.DataFrame()):
            out = enrich_catalyst_intelligence(_base_record())
        assert out["earnings_reaction_label"] == "Missing Data"
        assert out["catalyst_type"] in (
            "unknown",
            "technical breakout",
            "unusual volume",
            "sector momentum",
        )

    def test_volume_spike_momentum_clue(self):
        df = _ohlcv(volume_mult=1.0)
        with patch(
            "src.strategy.catalyst_intelligence.fetch_earnings_context",
            return_value={"available": False, "source": "missing", "last_earnings_date": None, "next_earnings_date": None},
        ), patch("src.strategy.catalyst_intelligence._fetch_ohlcv", return_value=df):
            rec = _base_record(
                technical_features={"trend_strength": "strong", "volume_regime": "high", "obv_trend": "rising"}
            )
            out = enrich_catalyst_intelligence(rec)
        assert out["catalyst_type"] in ("unusual volume", "sector momentum")
        assert out["move_quality"] in ("Momentum Move", "Sector-Driven Move")

    def test_sector_aligned_move(self):
        with patch(
            "src.strategy.catalyst_intelligence.fetch_earnings_context",
            return_value={"available": False, "source": "missing", "last_earnings_date": None, "next_earnings_date": None},
        ), patch("src.strategy.catalyst_intelligence._fetch_ohlcv", return_value=_ohlcv()):
            out = enrich_catalyst_intelligence(
                _base_record(trade_bias="long", macro_context="risk_on", primary_trend="strong_bullish")
            )
        assert out.get("sector_aligned") is True
        assert out["catalyst_type"] in ("sector momentum", "unusual volume", "technical breakout", "unknown")

    def test_missing_catalyst_unknown(self):
        flat_vol = np.full(60, 1_000_000.0)
        df = pd.DataFrame(
            {
                "Open": np.full(60, 100.0),
                "High": np.full(60, 101.0),
                "Low": np.full(60, 99.0),
                "Close": np.full(60, 100.0),
                "Volume": flat_vol,
            },
            index=pd.date_range(end=datetime.now(), periods=60, freq="D"),
        )
        with patch(
            "src.strategy.catalyst_intelligence.fetch_earnings_context",
            return_value={"available": False, "source": "missing", "last_earnings_date": None, "next_earnings_date": None},
        ), patch("src.strategy.catalyst_intelligence._fetch_ohlcv", return_value=df):
            out = enrich_catalyst_intelligence(
                _base_record(
                    trade_bias="neutral",
                    macro_context="neutral",
                    primary_trend="sideways",
                    patterns=[],
                    setup_style_category=None,
                    technical_features={"trend_strength": "weak", "volume_regime": "low", "obv_trend": "flat"},
                )
            )
        assert out["catalyst_type"] == "unknown"
        assert out["move_quality"] == "Unknown"

    def test_catalyst_fields_in_ranked_json(self):
        recent = (datetime.now() - timedelta(days=3)).date().isoformat()
        with patch(
            "src.strategy.catalyst_intelligence.fetch_earnings_context",
            return_value={
                "available": True,
                "source": "yahoo",
                "last_earnings_date": recent,
                "next_earnings_date": None,
            },
        ), patch("src.strategy.catalyst_intelligence._fetch_ohlcv", return_value=_ohlcv()):
            with patch(
                "src.strategy.company_evaluation.fetch_yahoo_fundamentals",
                return_value={"available": False},
            ):
                ranked = rank_opportunities([_base_record()])
        row = ranked[0]
        assert "catalyst_score" in row
        assert "catalyst_type" in row
        assert "catalyst_summary" in row
        assert "earnings_reaction_label" in row

    def test_etf_earnings_missing_data(self):
        with patch("src.strategy.catalyst_intelligence._fetch_ohlcv", return_value=_ohlcv()):
            out = enrich_catalyst_intelligence(_base_record(ticker="SOXL", scan_group="primary_leveraged_etfs"))
        assert out["earnings_reaction_label"] == "Missing Data"
        assert out["last_earnings_date"] is None

    def test_fetch_earnings_context_handles_failure(self):
        with patch("src.strategy.catalyst_intelligence._yahoo_earnings_dates", return_value=[]), patch(
            "src.strategy.catalyst_intelligence._finnhub_earnings_dates", return_value=[]
        ):
            ctx = fetch_earnings_context("FAIL")
        assert ctx.get("available") is False
