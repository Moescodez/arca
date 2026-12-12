"""Multi-ticker FastAPI routes — any ticker, no QQQ redirect."""

from __future__ import annotations

import base64
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from src.ui.ticker_manifest_page import load_ticker_artifacts


def _needs_research(ticker: str):
    """Template tests need local research artifacts (data/ is gitignored)."""
    unified, evaluations = load_ticker_artifacts(ticker)
    return pytest.mark.skipif(
        not (unified and evaluations),
        reason=f"{ticker} research artifacts not present (data/ is gitignored)",
    )


@pytest.fixture
def client(monkeypatch) -> TestClient:
    from src.webhook_server import app

    monkeypatch.setenv("THESIQ_APP_PASSWORD", "ticker-route-password")
    token = base64.b64encode(b"operator:ticker-route-password").decode()
    return TestClient(app, headers={"Authorization": f"Basic {token}"})


class TestTickerResearchRoutes:
    def test_any_ticker_returns_200(self, client: TestClient):
        resp = client.get("/research/ticker/AMD")
        assert resp.status_code == 200
        assert "Traceback" not in resp.text
        assert "AMD" in resp.text

    def test_dollar_prefix_normalized(self, client: TestClient):
        resp = client.get("/research/ticker/$pltr")
        assert resp.status_code == 200
        assert "PLTR" in resp.text

    def test_routes_never_call_live_orchestrator_on_get(self, client: TestClient):
        with patch("src.research.ticker_orchestrator.run_ticker_research") as run_orch, patch(
            "src.research.ticker_analyst_network.run_analyst_network"
        ) as run_net, patch("yfinance.download") as yf_dl:
            for path in ("/research/ticker/QQQ", "/research/ticker/AMD", "/research/ticker/qqq"):
                resp = client.get(path)
                assert resp.status_code == 200
            run_orch.assert_not_called()
            run_net.assert_not_called()
            yf_dl.assert_not_called()

    @pytest.mark.parametrize("legacy_ticker", ["AMD", "PLTR"])
    def test_legacy_tickers_no_qqq_redirect(self, client: TestClient, legacy_ticker: str):
        resp = client.get(f"/research/ticker/{legacy_ticker}", follow_redirects=False)
        assert resp.status_code == 200
        assert legacy_ticker in resp.text

    def test_empty_ticker_shows_init_button(self, client: TestClient):
        resp = client.get("/research/ticker/ZZTEST")
        assert resp.status_code == 200
        assert "not yet initialized" in resp.text.lower() or "No research on file" in resp.text
        assert "Initialize ZZTEST Research Pipeline" in resp.text
        assert "/api/research/trigger-zztest" in resp.text

    @_needs_research("PLTR")
    def test_pltr_stock_template(self, client: TestClient):
        resp = client.get("/research/ticker/PLTR")
        assert resp.status_code == 200
        text = resp.text
        assert "PLTR" in text
        assert "Palantir" in text or "Stock profile" in text
        assert "Issuer" not in text
        assert "Expense ratio" not in text
        assert "AUM" not in text
        assert "Top holdings" not in text
        assert "holdings.top_holdings" not in text
        assert 'qqq-panel-title">Holdings' not in text
        assert "Missing fields" in text
        assert "verified_event_calendar" in text
        assert "Stock profile" in text
        assert "Sector" in text
        assert "Last close" in text
        assert "PLTR research synthesis" in text

    @_needs_research("QQQ")
    def test_qqq_etf_template(self, client: TestClient):
        resp = client.get("/research/ticker/QQQ")
        assert resp.status_code == 200
        text = resp.text
        assert "Issuer" in text
        assert "Expense ratio" in text
        assert "Top holdings" in text
        assert "Last close" in text
        assert "QQQ research synthesis" in text
        assert "Stock profile" not in text
        assert 'qqq-panel-title">Holdings' in text

    def test_manifesto_tab(self, client: TestClient):
        resp = client.get("/research/ticker/QQQ?tab=manifesto")
        assert resp.status_code == 200
        assert "Chartist" in resp.text

    def test_trigger_endpoint_mocked(self, client: TestClient):
        with patch("src.webhook_server._run_ticker_pipeline") as mock_run:
            mock_run.return_value = {"status": "ok", "ticker": "AMD"}
            resp = client.post("/api/research/trigger-amd", headers={"X-Workspace-Request": "1"})
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"
        mock_run.assert_called_once()

    def test_trigger_qqq_backward_compat(self, client: TestClient):
        with patch("src.webhook_server._run_ticker_pipeline") as mock_run:
            mock_run.return_value = {"status": "ok", "ticker": "QQQ"}
            resp = client.post("/api/research/trigger-qqq", headers={"X-Workspace-Request": "1"})
        assert resp.status_code == 200
        mock_run.assert_called_once()
