"""Tests for GET /api/research/widget-summary — cache-only JSON."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client() -> TestClient:
    from src.webhook_server import app

    return TestClient(app)


def _write_artifacts(base: Path, ticker: str, *, score: float, trend: str, vix_regime: str) -> None:
    d = base / ticker
    d.mkdir(parents=True, exist_ok=True)
    (d / "unified_state.json").write_text(
        json.dumps(
            {
                "ticker": ticker,
                "generated_at": "2025-06-27T14:00:00+00:00",
                "market_data": {"last_close": 100.5, "rsi_14": 55.0},
                "trend": {"classification": trend},
                "macro": {"vix": 14.2},
            }
        ),
        encoding="utf-8",
    )
    (d / "analyst_evaluations.json").write_text(
        json.dumps(
            {
                "ticker": ticker,
                "generated_at": "2025-06-27T14:05:00+00:00",
                "technical": {
                    "trend_signal": trend,
                    "rsi_status": "NEUTRAL",
                    "volume_confirmation": {"status": "Confirmed"},
                },
                "macro": {"volatility_regime": vix_regime},
                "final_thesis": {
                    "tracking_score": score,
                    "overall_bias": "BULLISH" if score >= 6 else "NEUTRAL",
                    "narrative": "Test narrative.",
                },
            }
        ),
        encoding="utf-8",
    )


class TestWidgetSummaryRoute:
    def test_widget_summary_returns_json_shape(self, client: TestClient, tmp_path: Path):
        for sym, score, trend, regime in (
            ("QQQ", 7.2, "BULLISH", "low_volatility"),
            ("SPY", 6.8, "CONSOLIDATING", "moderate_volatility"),
            ("NVDA", 8.1, "BULLISH", "moderate_volatility"),
        ):
            _write_artifacts(tmp_path, sym, score=score, trend=trend, vix_regime=regime)

        def _fake_company_dir(ticker: str) -> Path:
            return tmp_path / ticker.upper()

        with patch("src.ui.ticker_manifest_page.company_dir", side_effect=_fake_company_dir):
            resp = client.get("/api/research/widget-summary")

        assert resp.status_code == 200
        data = resp.json()
        assert "generated_at" in data
        assert "tickers" in data
        assert "QQQ" in data["tickers"]
        assert "SPY" in data["tickers"]
        assert "NVDA" in data["tickers"]
        assert data["tickers"]["QQQ"]["close"] == 100.5
        assert data["vix_regime"] == "low_volatility"
        assert data["top_setup"]["ticker"] == "NVDA"
        assert data["top_setup"]["score"] == 8.1

    def test_widget_summary_no_live_fetch(self, client: TestClient):
        with patch("yfinance.download") as yf_dl, patch("src.research.ticker_orchestrator.run_ticker_research") as run:
            resp = client.get("/api/research/widget-summary")
            assert resp.status_code == 200
            yf_dl.assert_not_called()
            run.assert_not_called()
