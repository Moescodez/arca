"""SEC 8-K event-risk context: synthetic replies only; no network, no real User-Agent."""
import json
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

from src.desk import journal as J, sec_events as SE, server as S, setup_checklist as C

UA = "Test Person test@example.com"
H = {"X-Desk-Request": "1"}
NOW = datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)          # Monday 10:00 ET


def sub(rows):
    keys = ("form", "filingDate", "items", "accessionNumber", "primaryDocument", "acceptanceDateTime")
    return {"filings": {"recent": {k: [r[i] for r in rows] for i, k in enumerate(keys)}}}


SUBS = {
    "0000320193": sub([("8-K", "2026-11-30", "2.02,9.01", "0000320193-26-000099", "a.htm", "2026-11-30T12:00:00.000Z"),
                       ("8-K", "2026-11-27", "8.01", "0000320193-26-000098", "b.htm", "2026-11-27T21:00:00.000Z"),   # Friday: in window
                       ("8-K", "2026-11-26", "5.02", "0000320193-26-000097", "c.htm", None),                         # older: out
                       ("10-Q", "2026-11-30", "", "0000320193-26-000096", "d.htm", None)]),
    "0000789019": sub([("8-K/A", "2026-11-28", "5.02", "0000789019-26-000001", "m.htm", None)]),
}
TICKERS = {"0": {"cik_str": 320193, "ticker": "AAPL"}, "1": {"cik_str": 789019, "ticker": "MSFT"}}


def fake_http(calls):
    def http(url, ua):
        calls.append((url, ua))
        if url.endswith("company_tickers.json"):
            return TICKERS
        return SUBS[url.split("CIK")[1].split(".")[0]]
    return http


def test_classify_and_previous_weekday():
    cfg = SE.load_config()
    c = SE.classify("2.02, 9.01,9.99", cfg)
    assert [(x["item"], x["high_impact"]) for x in c] == [("2.02", True), ("9.01", False), ("9.99", False)]
    assert SE.previous_weekday(date(2026, 11, 30)) == date(2026, 11, 27)      # Monday -> Friday


def test_not_configured_makes_no_request(monkeypatch):
    monkeypatch.setattr(SE, "user_agent", lambda: None)
    calls = []
    out = SE.fetch(["AAPL"], NOW, http=fake_http(calls))
    assert out["status"] == "NOT_CONFIGURED" and calls == [] and "SEC_USER_AGENT" in out["message"]
    assert "SEC_EDGAR_USER_AGENT" in out["message"]


@pytest.mark.parametrize("env,want", [({"SEC_EDGAR_USER_AGENT": "Test Person t@example.com"}, "Test Person t@example.com"),
                                      ({"SEC_USER_AGENT": "Old Name o@example.com"}, "Old Name o@example.com"),
                                      ({"SEC_EDGAR_USER_AGENT": "New n@example.com", "SEC_USER_AGENT": "Old o@example.com"}, "New n@example.com"),
                                      ({"SEC_EDGAR_USER_AGENT": "no-contact", "SEC_USER_AGENT": "Old o@example.com"}, "Old o@example.com"),
                                      ({"SEC_EDGAR_USER_AGENT": "no-contact"}, None), ({}, None)])
def test_user_agent_reads_the_project_variable_first_then_the_older_name(monkeypatch, env, want):
    import dotenv
    monkeypatch.setattr(dotenv, "dotenv_values", lambda path: env)
    assert SE.user_agent() == want


def test_fetch_window_flags_and_privacy(tmp_path, monkeypatch):
    monkeypatch.setattr(SE.time, "sleep", lambda s: None)
    calls = []
    out = SE.fetch(["AAPL", "MSFT", "ZZZZ"], NOW, http=fake_http(calls), ua=UA, cache=tmp_path / "t.json")
    got = [(f["ticker"], f["form"], f["filing_date"], f["high_impact"]) for f in out["filings"]]
    assert got == [("AAPL", "8-K", "2026-11-30", True), ("AAPL", "8-K", "2026-11-27", False),
                   ("MSFT", "8-K/A", "2026-11-28", True)]            # 11-26 and the 10-Q are excluded
    assert out["status"] == "PARTIAL" and out["errors"] == ["ZZZZ: no CIK in SEC's ticker map"]
    assert out["high_impact_count"] == 2 and out["warnings"][0].startswith("AAPL 8-K 2026-11-30: 2.02")
    assert out["filings"][0]["link"] == "https://www.sec.gov/Archives/edgar/data/320193/000032019326000099/a.htm"
    assert all(ua == UA for _, ua in calls) and UA not in json.dumps(out)          # the User-Agent is never returned
    assert (tmp_path / "t.json").exists()                                          # only the public ticker map is cached
    calls.clear()
    SE.fetch(["AAPL"], NOW, http=fake_http(calls), ua=UA, cache=tmp_path / "t.json")
    assert not any(u.endswith("company_tickers.json") for u, _ in calls)           # fresh cache reused


def test_http_error_does_not_echo_request(tmp_path, monkeypatch):
    monkeypatch.setattr(SE.time, "sleep", lambda s: None)
    def boom(url, ua):
        if url.endswith("company_tickers.json"):
            return TICKERS
        raise RuntimeError(f"failed {url} {ua}")
    out = SE.fetch(["AAPL"], NOW, http=boom, ua=UA, cache=tmp_path / "t.json")
    assert out["errors"] == ["AAPL: RuntimeError"] and UA not in json.dumps(out)


def test_checklist_shows_sec_as_warning_never_block():
    sec = {"status": "OK", "warnings": ["AAPL 8-K 2026-11-30: 2.02 results of operations (earnings)"]}
    r = C.evaluate(underlying="TQQQ", structure="long_call", observations={}, now=NOW, sec_result=sec)
    assert r["warnings"] == sec["warnings"] and not any("8-K" in b for b in r["blocks"])
    r2 = C.evaluate(underlying="TQQQ", structure="long_call", observations={}, now=NOW, sec_result={"status": "NOT_CONFIGURED"})
    assert r2["warnings"] == ["SEC filings not checked: NOT_CONFIGURED"]
    assert C.evaluate(underlying="TQQQ", structure="long_call", observations={}, now=NOW)["warnings"] == []


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(J, "PATH", tmp_path / "desk_journal.jsonl")
    monkeypatch.setattr(SE, "user_agent", lambda: None)
    return TestClient(S.app)


def test_sec_endpoint_validates_and_needs_header(client):
    assert client.post("/api/desk/v1/sec/events", json={}).status_code in (403, 400)           # no X-Desk-Request
    assert client.post("/api/desk/v1/sec/events", json={"tickers": ["AAPL; rm"]}, headers=H).status_code == 422
    assert client.post("/api/desk/v1/sec/events", json={"bogus": 1}, headers=H).status_code == 422
    r = client.post("/api/desk/v1/sec/events", json={"tickers": ["AAPL"]}, headers=H)
    assert r.status_code == 200 and r.json()["status"] == "NOT_CONFIGURED"
