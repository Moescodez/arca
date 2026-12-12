import base64
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("THESIQ_AUTH_ENABLED", "false")
    monkeypatch.setenv("THESIQ_APP_PASSWORD", "test-mutation-password")
    monkeypatch.setenv("THESIQ_SCHEDULER_ENABLED", "false")
    from src.webhook_server import app

    token = base64.b64encode(b"operator:test-mutation-password").decode()
    with TestClient(app, headers={"Authorization": f"Basic {token}"}) as test_client:
        yield test_client


@pytest.mark.parametrize(
    "path",
    [
        "/api/research/trigger-qqq",
        "/api/research/trigger/QQQ",
        "/api/research/update-config/QQQ",
        "/api/research/update-config-qqq",
        "/api/alert/test",
    ],
)
def test_operator_mutations_reject_missing_or_cross_site_authority(client, path):
    with patch("src.webhook_server._run_ticker_pipeline") as pipeline:
        response = client.post(path, json={}, headers={"sec-fetch-site": "cross-site"})
    assert response.status_code == 403
    pipeline.assert_not_called()


def test_authorized_trigger_reaches_action_once(client):
    with patch("src.webhook_server._run_ticker_pipeline", return_value={"status": "ok"}) as pipeline:
        response = client.post(
            "/api/research/trigger/QQQ",
            headers={"X-Workspace-Request": "1", "origin": "http://testserver"},
        )
    assert response.status_code == 200
    pipeline.assert_called_once_with("QQQ")


def test_missing_or_invalid_operator_credentials_never_reach_mutation(monkeypatch):
    from src.webhook_server import app

    monkeypatch.setenv("THESIQ_AUTH_ENABLED", "false")
    monkeypatch.delenv("THESIQ_APP_PASSWORD", raising=False)
    with patch("src.webhook_server._run_ticker_pipeline") as pipeline, TestClient(app) as raw:
        missing = raw.post("/api/research/trigger/QQQ", headers={"X-Workspace-Request": "1"})
    assert missing.status_code == 503
    pipeline.assert_not_called()

    monkeypatch.setenv("THESIQ_APP_PASSWORD", "correct-password")
    bad = base64.b64encode(b"operator:wrong-password").decode()
    with patch("src.webhook_server._run_ticker_pipeline") as pipeline, TestClient(app) as raw:
        invalid = raw.post(
            "/api/research/trigger/QQQ",
            headers={"X-Workspace-Request": "1", "Authorization": f"Basic {bad}"},
        )
    assert invalid.status_code == 401
    pipeline.assert_not_called()


@pytest.mark.parametrize(
    "value",
    ["", ".", "..", "../QQQ", "QQQ/../../x", "QQQ\\..\\x", "/tmp/x", "%2e%2e", "ＡＭＤ"],
)
def test_instrument_identifier_rejects_traversal_and_ambiguous_forms(value):
    from src.utils.instrument_id import normalize_instrument_id

    with pytest.raises(ValueError):
        normalize_instrument_id(value)


def test_supported_symbols_remain_distinct():
    from src.utils.instrument_id import normalize_instrument_id

    assert normalize_instrument_id("$brk.b") == "BRK.B"
    assert normalize_instrument_id("brk-b") == "BRK-B"
    assert normalize_instrument_id("BRK.B") != normalize_instrument_id("BRK-B")


def test_existing_symlink_cannot_escape_company_root(tmp_path, monkeypatch):
    from src.research import pipeline_config, ticker_data

    root = tmp_path / "companies"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "EVIL").symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(pipeline_config, "COMPANIES_ROOT", root)
    monkeypatch.setattr(ticker_data, "COMPANIES_ROOT", root)

    with pytest.raises(ValueError, match="escapes"):
        pipeline_config.pipeline_config_path("EVIL")
    with pytest.raises(ValueError, match="escapes"):
        ticker_data.company_dir("EVIL")
    assert list(outside.iterdir()) == []


def test_valid_path_is_contained_without_writing(tmp_path, monkeypatch):
    from src.research import pipeline_config

    root = tmp_path / "companies"
    monkeypatch.setattr(pipeline_config, "COMPANIES_ROOT", root)
    result = pipeline_config.pipeline_config_path("BRK.B")
    assert result == root / "BRK.B" / "pipeline_config.json"
    assert not result.exists()
