"""The research record page and API serve the saved record unchanged, read only."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.app import replay_routes


@pytest.fixture
def client(tmp_path, monkeypatch):
    record = {"rows": [{"market": "MNQ", "net_usd": 1.5}], "row_count": 1}
    path = tmp_path / "record.json"
    path.write_text(json.dumps(record))
    monkeypatch.setattr(replay_routes, "RECORD", path)
    monkeypatch.setattr(replay_routes, "ANALYSIS", tmp_path / "missing.json")
    # Isolate the optional market-intelligence attachment too (added in 2bec3dd): without this, a machine holding the
    # gitignored reports/.../market_intelligence_v1/matrix.json leaks real data into this fixture.
    monkeypatch.setattr(replay_routes, "INTELLIGENCE", tmp_path / "no_intelligence")
    app = FastAPI()
    app.include_router(replay_routes.router)
    return TestClient(app), record


def test_record_api_returns_the_saved_file_unchanged(client):
    http, record = client
    assert http.get("/api/futures-research/record").json() == record


def test_record_api_is_read_only_and_reports_a_missing_build(client, tmp_path, monkeypatch):
    http, _ = client
    assert http.post("/api/futures-research/record").status_code == 405
    monkeypatch.setattr(replay_routes, "RECORD", tmp_path / "absent.json")
    response = http.get("/api/futures-research/record")
    assert response.status_code == 404 and "build_strategy_market_record" in response.json()["detail"]


def test_record_page_loads_its_script_and_states_its_limits(client):
    http, _ = client
    html = http.get("/research/futures/record").text
    assert "/static/record.js" in html and "NOTHING INDEPENDENTLY VALIDATED" in html


def test_record_api_attaches_market_intelligence_when_built(client, tmp_path, monkeypatch):
    http, record = client
    folder = tmp_path / "intelligence"
    folder.mkdir()
    (folder / "matrix.json").write_text(json.dumps({"summary": {"units": 1}, "by_market": [{"market": "MNQ"}],
                                                    "rows": ["not served"]}))
    monkeypatch.setattr(replay_routes, "INTELLIGENCE", folder)
    body = http.get("/api/futures-research/record").json()
    assert body == {**record, "market_intelligence": {"summary": {"units": 1}, "by_market": [{"market": "MNQ"}]}}
