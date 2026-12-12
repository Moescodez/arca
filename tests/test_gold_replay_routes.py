"""Gold replay API on the admitted development snapshot. Skipped when the private data is absent."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not (ROOT / "data/futures/gold_mgc_v1/normalized/MGC_front_full_session_warmup_dev_v3.csv.gz").exists(),
                                reason="licensed MGC data not on this machine")
H = {"X-ThesisForge-Request": "1", "Origin": "http://127.0.0.1:8710", "Host": "127.0.0.1:8710"}


@pytest.fixture(scope="module")
def client():
    from src.arca_intelligence.server import create_app
    return TestClient(create_app(), base_url="http://127.0.0.1:8710")


def test_catalog_lists_only_development_and_names_refusals(client):
    c = client.get("/api/gold-research/replay/catalog").json()
    # G1-G6 (2026-11-03) plus the three registered R1 round-number presets (commit 3cda18a, 2026-11-10).
    ids = [p["id"] for p in c["presets"]]
    assert c["instrument"] == "MGC" and len(ids) == 9 and len(set(ids)) == 9
    assert {f"TF-GOLD-SESSION-G{i}-v1" for i in range(1, 7)} <= set(ids)
    assert {i for i in ids if not i.startswith("TF-GOLD-SESSION-")} == {
        "TF-GOLD-ROUND-R1-2R-v1", "TF-GOLD-ROUND-R1-1P5R-v1", "TF-GOLD-ROUND-R1-2P5R-v1"}
    assert all(s.startswith("2025-") for s in c["dataset"]["evaluation_sessions"])
    assert "holdout" in c["refused"] and "validation" in c["refused"]


def test_validation_and_holdout_dates_are_refused(client):
    for day in ("2026-03-02", "2026-08-03"):
        r = client.post("/api/gold-research/replay/sessions", json={"preset": "TF-GOLD-SESSION-G1-v1", "session": day}, headers=H)
        assert r.status_code == 409


def test_replay_session_reveals_forecast_only_after_0820_and_matches_saved(client):
    cat = client.get("/api/gold-research/replay/catalog").json()
    g1 = next(p for p in cat["presets"] if p["hypothesis"] == "G1")
    day = g1["saved_trade_sessions"][0]
    v = client.post("/api/gold-research/replay/sessions", json={"preset": g1["id"], "session": day}, headers=H).json()
    assert v["setup"]["session"] == day and v["minutes"] == [] and v["forecast"]["available"] is False
    sid, seen_forecast_early = v["id"], False
    for _ in range(80):
        v = client.post(f"/api/gold-research/replay/sessions/{sid}/step", json={"ticks": 1440, "until": "event"}, headers=H).json()
        clock = v["state"]["clock_et"][11:16]
        if v["forecast"]["available"] and clock < "08:20":
            seen_forecast_early = True
        if v["done"]:
            break
    assert not seen_forecast_early
    assert any(t["session"] == day for t in v["trades"])
    ver = client.post(f"/api/gold-research/replay/sessions/{sid}/verify", json={}, headers=H).json()
    assert ver["identical"] and ver["matches_saved_research"]
