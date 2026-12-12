"""QQQ FastAPI routes — canonical page and multi-ticker behavior."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client() -> TestClient:
    from src.webhook_server import app

    return TestClient(app)


class TestQqqResearchRoutes:
    def test_qqq_ticker_returns_200(self, client: TestClient):
        resp = client.get("/research/ticker/QQQ")
        assert resp.status_code == 200
        assert "Traceback" not in resp.text
        assert "text/html" in resp.headers.get("content-type", "")

    def test_research_root_serves_unified_dashboard(self, client: TestClient):
        resp = client.get("/research")
        assert resp.status_code == 200
        assert 'id="market-screener"' in resp.text
        assert 'id="main-content"' in resp.text
        assert "Traceback" not in resp.text

    def test_qqq_routes_never_call_live_orchestrator(self, client: TestClient):
        with patch("src.research.ticker_orchestrator.run_ticker_research") as run_orch, patch(
            "src.research.ticker_analyst_network.run_analyst_network"
        ) as run_net, patch("yfinance.download") as yf_dl:
            for path in ("/research", "/research/ticker/QQQ", "/research/ticker/qqq"):
                resp = client.get(path)
                assert resp.status_code == 200
            run_orch.assert_not_called()
            run_net.assert_not_called()
            yf_dl.assert_not_called()

    @pytest.mark.parametrize("legacy_ticker", ["AMD", "PLTR"])
    def test_other_tickers_served_directly(self, client: TestClient, legacy_ticker: str):
        resp = client.get(f"/research/ticker/{legacy_ticker}", follow_redirects=False)
        assert resp.status_code == 200
        assert legacy_ticker in resp.text

    def test_qqq_route_case_insensitive(self, client: TestClient):
        resp = client.get("/research/ticker/qqq")
        assert resp.status_code == 200
