from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from src.desk import journal as J, server as S

H = {"X-Desk-Request": "1"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(J, "PATH", tmp_path / "desk_journal.jsonl")
    return TestClient(S.app)


def soon(days=10):
    d = (datetime.now(timezone.utc) + timedelta(days=days)).date()
    return f"TQQQ{d:%y%m%d}C00080000"


def test_page_and_assets_are_served_with_strict_headers(client):
    r = client.get("/")
    assert r.status_code == 200 and "Arca Desk" in r.text and "no-store" in r.headers["cache-control"]
    assert "default-src 'self'" in r.headers["content-security-policy"] and r.headers["x-frame-options"] == "DENY"
    assert client.get("/ui/desk.js").status_code == 200 and client.get("/ui/desk.css").status_code == 200
    assert client.get("/ui/../server.py").status_code == 404 and client.get("/ui/secret.txt").status_code == 404


def test_only_loopback_without_proxy_headers():
    assert S.is_local("127.0.0.1", {}) and not S.is_local("10.0.0.2", {})
    assert not S.is_local("127.0.0.1", {"x-forwarded-for": "1.2.3.4"})


def test_proxied_request_refused_even_for_reads(client):
    assert client.get("/api/desk/v1/observations", headers={"Tailscale-User-Login": "x@y"}).status_code == 403


@pytest.mark.parametrize("headers,body", [({}, {"key": "qqq_last", "value": 510}),
                                          ({**H, "Origin": "https://evil.example"}, {"key": "qqq_last", "value": 510})])
def test_writes_need_header_and_local_origin(client, headers, body):
    assert client.post("/api/desk/v1/observations", json=body, headers=headers).status_code == 403


def test_writes_must_be_json(client):
    r = client.post("/api/desk/v1/observations", data="key=qqq_last&value=510", headers={**H, "Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 403


def test_observation_saved_and_used(client):
    now = datetime.now(timezone.utc).isoformat()
    r = client.post("/api/desk/v1/observations", json={"key": "qqq_last", "value": 510.5, "observed_at": now}, headers=H)
    assert r.status_code == 200 and r.json()["event_type"] == "OBSERVATION" and r.json()["mode"] == "MARKET"
    assert client.get("/api/desk/v1/observations").json()["latest"]["qqq_last"]["value"] == 510.5
    bad = client.post("/api/desk/v1/observations", json={"key": "qqq_last", "value": 1, "observed_at": now, "source": "tradingview_mcp"}, headers=H)
    assert bad.status_code == 422 and "never stored" in bad.json()["detail"]
    assert client.post("/api/desk/v1/observations", json={"key": "password", "value": 1}, headers=H).status_code == 422
    ctx = client.get("/api/desk/v1/context").json()
    assert ctx["observations"]["qqq_last"]["status"] == "FRESH"


def test_risk_and_option_endpoints(client):
    live = client.get("/api/desk/v1/risk-check", params={"structure": "long_call", "premium": 0.10}).json()
    assert live["mode"] == "live" and live["verdict"] == "REJECTED_OVER_BUDGET" and live["limit_usd"] == 5.0
    paper = client.get("/api/desk/v1/risk-check", params={"structure": "long_call", "premium": 0.10, "mode": "paper"}).json()
    assert paper["max_contracts"] == 4
    assert client.get("/api/desk/v1/risk-check", params={"structure": "long_call", "premium": 0.1, "budget": 500}).json()["limit_usd"] == 5.0
    prof = client.get("/api/desk/v1/option-profile", params={"spot": 75, "strike": 78, "premium": 0.45, "right": "call", "days": 10, "iv": 0.6}).json()
    assert prof["profile"]["breakeven_at_expiry"] == 78.45 and prof["probability"]["label"].startswith("MODEL")


def test_trade_flow_and_performance(client):
    now = datetime.now(timezone.utc).isoformat()
    plan = {"mode": "PAPER", "underlying": "TQQQ", "structure": "long_call", "contract": {"occ_symbol": soon()}, "quantity": 1,
            "limit_price": 0.40, "quote": {"source": "MANUAL_OBSERVATION", "quote_time": now, "bid": 0.39, "ask": 0.40}, "thesis": "x"}
    p = client.post("/api/desk/v1/journal/plan", json=plan, headers=H).json()
    assert p["event_type"] == "PLAN" and p["trade_id"].startswith("P-")
    assert client.post("/api/desk/v1/journal/plan", json={**plan, "account_number": "1"}, headers=H).status_code == 422
    over = {**plan, "mode": "LIVE", "limit_price": 0.60, "quote": {**plan["quote"], "bid": 0.59, "ask": 0.60}}
    live = client.post("/api/desk/v1/journal/plan", json=over, headers=H).json()
    assert live["event_type"] == "PLAN_REJECTED"
    e = client.post("/api/desk/v1/journal/entry", json={"trade_id": p["trade_id"], "quantity": 1, "avg_price": 0.40, "fill_time": now,
                                                        "source": "PAPER_ASSUMED", "fill_rule": "at the ask"}, headers=H)
    assert e.status_code == 200
    x = client.post("/api/desk/v1/journal/exit", json={"trade_id": p["trade_id"], "quantity": 1, "avg_price": 0.60, "fill_time": now,
                                                       "source": "PAPER_ASSUMED", "reason": "target"}, headers=H)
    assert x.status_code == 200
    perf = client.get("/api/desk/v1/performance", params={"mode": "PAPER"}).json()["overall"]
    assert perf["closed_trades"] == 1 and perf["net_pnl_usd"] == 19.91
    assert client.get("/api/desk/v1/performance", params={"mode": "MARKET"}).status_code == 422
    j = client.get("/api/desk/v1/journal").json()
    assert j["verify"]["status"] == "VERIFIED" and j["verify"]["paper_trades"] == 1


def test_daily_status_in_context_and_endpoint(client):
    d = client.get("/api/desk/v1/daily").json()
    assert d["mode"] == "live" and d["daily_loss_cap_usd"] == 150 and d["max_trades_per_day"] == 3 and d["verdict"] == "OK"
    assert client.get("/api/desk/v1/context").json()["daily_live"]["today"]["trades_today"] == 0
    assert client.get("/api/desk/v1/daily", params={"mode": "paper"}).json()["notes"] == ["paper is uncapped"]


def test_no_route_reaches_registry_backtests_orders_or_tradingview():
    paths = [getattr(r, "path", "") for r in S.app.routes]
    assert not any(w in p.lower() for p in paths for w in ("registry", "backtest", "experiment", "order", "tradingview", "broker"))


def test_review_and_vocabulary_routes(client):
    now = datetime.now(timezone.utc).isoformat()
    plan = {"mode": "PAPER", "underlying": "TQQQ", "structure": "long_call", "contract": {"occ_symbol": soon()}, "quantity": 1,
            "limit_price": 0.40, "quote": {"source": "MANUAL_OBSERVATION", "quote_time": now, "bid": 0.39, "ask": 0.40},
            "conviction": 2, "conviction_reason": "two items aligned"}
    tid = client.post("/api/desk/v1/journal/plan", json=plan, headers=H).json()["trade_id"]
    for path, body in (("entry", {"quantity": 1, "avg_price": 0.40, "fill_time": now, "source": "PAPER_ASSUMED"}),
                       ("exit", {"quantity": 1, "avg_price": 0.50, "fill_time": now, "source": "PAPER_ASSUMED", "reason": "target"})):
        assert client.post(f"/api/desk/v1/journal/{path}", json={"trade_id": tid, **body}, headers=H).status_code == 200
    r = client.post("/api/desk/v1/journal/review", json={"trade_id": tid, "mfe_premium": 0.55, "mistake_tags": ["chased_entry"]}, headers=H)
    assert r.status_code == 200 and r.json()["event_type"] == "REVIEW"
    assert client.post("/api/desk/v1/journal/review", json={"trade_id": tid, "account": "1"}, headers=H).status_code == 422
    vocab = client.get("/api/desk/v1/journal/vocabulary").json()
    assert "early_exit" in vocab["mistake_tags"] and vocab["conviction_levels"]["3"] == "high"
