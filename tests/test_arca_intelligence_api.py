"""Arca Intelligence API: read-only contract, data admission guards and evidence labelling."""
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from src.arca_intelligence import data, intelligence, research
from src.arca_intelligence.server import create_app


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app())


def test_health_is_read_only(client):
    body = client.get("/api/arca/v1/health").json()
    assert body["ok"] and body["read_only"]


def test_only_ask_accepts_writes_on_the_v1_contract():
    from src.arca_intelligence.api import router
    writes = sorted((r.path, m) for r in router.routes for m in r.methods if m not in ("GET", "HEAD"))
    assert writes == [("/api/arca/v1/intelligence/ask", "POST")]


def test_unadmitted_symbol_is_refused(client):
    response = client.get("/api/arca/v1/bars/AAPL")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "DataRefused"


def test_bad_inputs_are_rejected(client):
    assert client.get("/api/arca/v1/bars/MNQ?timeframe=7").status_code == 422
    assert client.get("/api/arca/v1/bars/..%2Fetc").status_code in (404, 422)
    assert client.get("/api/arca/v1/bars/MNQ?sessions=0").status_code == 422


def test_documents_outside_research_folders_are_refused(client):
    for path in ("logs/anything.md", "../../etc/passwd", ".env", "reports/futures/prospective/STATUS.md", "src/arca_intelligence/api.py"):
        assert client.get("/api/arca/v1/vault/document", params={"path": path}).status_code == 403, path


def _frame(sessions):
    rows = []
    for session in sessions:
        start = pd.Timestamp(f"{session} 09:30", tz="America/New_York")
        for i in range(30):
            rows.append({"session_end_date": session, "open": 100 + i, "high": 101 + i, "low": 99 + i, "close": 100.5 + i,
                         "volume": 10, "bar_start_et": start + pd.Timedelta(minutes=i), "selected_contract": "X"})
    return pd.DataFrame(rows)


def test_aggregate_is_session_anchored_and_does_not_mix_sessions():
    frame = _frame(["2025-05-01", "2025-05-02"])
    out = data.aggregate(frame, 15)
    assert len(out) == 4
    first = out.iloc[0]
    assert (first.open, first.high, first.low, first.close, first.volume) == (100, 115, 99, 114.5, 150)
    assert list(out.session_end_date) == ["2025-05-01", "2025-05-01", "2025-05-02", "2025-05-02"]
    assert str(out.iloc[2].start.time()) == "09:30:00"


def test_snapshot_overlapping_a_reserved_window_is_refused(monkeypatch, tmp_path):
    path = tmp_path / "x.pkl.gz"
    _frame(["2026-07-02"]).to_pickle(path)
    monkeypatch.setattr(data, "_resolve", lambda symbol: (path, "sealtest"))
    data._frames.clear()
    with pytest.raises(data.DataRefused, match="protected window"):
        data.bars("ZZ", "5")


def test_admitted_bars_carry_their_seal(client):
    markets = client.get("/api/arca/v1/markets").json()["markets"]
    available = [m for m in markets if m["available"]]
    if not available:
        pytest.skip("No admitted snapshot on this machine")
    m = available[0]
    body = client.get(f"/api/arca/v1/bars/{m['symbol']}", params={"timeframe": "15", "sessions": 2}).json()
    assert body["snapshot_sha256"] == m["sha256"]
    assert body["session_count"] == 2
    times = [b["time"] for b in body["bars"]]
    assert times == sorted(times)
    for start, end, _ in data.RESERVED_WINDOWS:
        assert not any(start <= b["session"] <= end for b in body["bars"])


def test_unexecuted_preregistration_is_not_independent_validation():
    row = {"validation": "DEVELOPMENT RESULT ONLY", "source": "reports/futures/trade_first/RESEARCH_LEADERBOARD.csv",
           "independent_validation": "Frozen preregistration TF-MNQ-C1-INDEPENDENT-01, never executed"}
    assert research.stage(row) == "development"
    assert research.stage({**row, "source": "reports/futures/claude_research/m3_vwap_stretch_pilot_v1/results.json"}) == "pilot"


def test_record_has_no_row_labelled_independent(client):
    response = client.get("/api/arca/v1/strategies")
    if response.status_code == 404:
        pytest.skip("Record not built on this machine")
    rows = response.json()["rows"]
    assert rows and all(r["stage"] != "independent_validation" for r in rows)
    assert all("SMALL_SAMPLE" in r["flags"] for r in rows if (r["trades"] or 0) < 30)


def test_retrieval_answer_cites_its_evidence(client):
    body = client.post("/api/arca/v1/intelligence/ask", json={"question": "How did C1 do?", "market": "MNQ"}).json()
    assert body["provider"] == "retrieval"
    assert body["evidence"] and all(e["citation"] for e in body["evidence"])
    assert "validated" in body["classification"]


def test_ask_rejects_unknown_fields_and_providers(client):
    assert client.post("/api/arca/v1/intelligence/ask", json={"question": "x", "provider": "openai"}).status_code == 422
    assert client.post("/api/arca/v1/intelligence/ask", json={"question": "x", "url": "http://evil"}).status_code == 422


def test_local_model_answer_with_foreign_citation_is_discarded(monkeypatch):
    from src.ai import local_provider
    monkeypatch.setattr(local_provider, "generate", lambda *a, **k: ({"summary": ["Made up"], "citations": ["https://elsewhere"]}, {}))
    base = intelligence.Answer(provider="retrieval", summary=["original"], findings=[], evidence=[intelligence.Evidence("record", "t", "x", "a.md")])
    out = intelligence.LocalModelProvider().answer("q", base.evidence, base)
    assert out.summary == ["original"]
    assert any("discarded" in l for l in out.limitations)


def test_no_route_reaches_registration_or_backtests():
    app = create_app()
    paths = " ".join(getattr(r, "path", "") for r in app.routes)
    for forbidden in ("register", "run_development", "operator", "tradingview", "controller"):
        assert forbidden not in paths
