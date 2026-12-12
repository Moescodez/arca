"""Arca Brief and Results (src/arca_intelligence/overview.py).

The selection tests use small ENGINEERING FIXTURES: made-up records shaped like the real sources, labelled as
such and never shown in the app. The live tests read the real records and check the brief quotes them exactly.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from src.arca_intelligence import experiments, overview, research, server

NOW = datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc)


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


# ------------------------------------------------------------------ engineering fixtures (not real results)

def health(items=None, run_allowed=True):
    items = items if items is not None else [{"check": "freshness", "level": "OK", "detail": "fixture", "blocks_run": False}]
    return {"overall": "OK", "run_allowed": run_allowed, "blocked_by": [], "checked_at": ago(0.01), "items": items}


def forward(**kw):
    base = {"status": "WARM_UP", "group": "FIXTURE-GROUP", "warmup": {"admitted": 3, "required": 20}, "kill_switch": False,
            "latest_admitted_session": "2026-11-10", "expected_latest_session": "2026-11-11", "first_evaluation_expected": "2026-12-01",
            "collector": {"status": "COMPLETED", "target_session": "2026-11-11", "failed_at": None},
            "progress": {"warmup_admitted": 3, "warmup_required": 20, "primary_trades": 0, "trades_for_a_verdict": 250},
            "journals": {"c1_s1": False}, "protocol": {"file": "fixture.json"}}
    base.update(kw)
    return base


def experiment(verdict="NO_SUPPORTED_EDGE", label="PRELIMINARY", days=1.0):
    summary = {
        "key": "fixture_exp", "id": "FIXTURE-EXP-01", "title": "Fixture strategy: engineering fixture", "window": ["2019-01-02", "2020-12-31"],
        "status": {"label": label, "label_rule": "PRELIMINARY until the registry holds FIXTURE-AUDIT-1, recorded only on the owner's word",
                   "decisions": ["FIXTURE-EXP-01-DISPOSITION-1"], "registration": {"registered_at": ago(days + 5)},
                   "verification": {"verdict": "VERIFIED", "trade_check": {"P": {"trades": 300, "matches": 300, "verdict": "MATCH"}}}},
        "verdict": {"verdict": verdict, "label": "NOT_SUPPORTED", "primary_trades": 300, "rule": "fixture rule",
                    "H1": {"mean_net_r": -0.05, "lower_95": -0.12}},
        "trials": {"P": {"role": "PRIMARY", "stats": {"trades": 300, "net_cents": -150000, "expectancy_cents": -500, "mean_net_r": -0.05,
                                                     "win_rate": 0.33, "max_closed_trade_drawdown_cents": 400000, "profit_factor": 0.9}}},
        "costs": {"net_3_ticks_cents": -500000}, "provenance": {"result_sha256": "f" * 64}, "sessions": {"last_evaluation": "2020-12-31"},
        "market": "fixture",
    }
    return {"item": {"key": "fixture_exp", "ran": True}, "summary": summary}


def disposition(sid, status, days, source="reports/futures/claude_research/fixture_study_v1/DISPOSITION.json", note=None):
    return {"strategy_id": sid, "status": status, "recorded_at": ago(days), "source": source, "next_question": note, "event_id": sid.lower()}


def sources(**kw):
    src = {"forward": forward(), "health": health(), "experiments": [experiment()],
           "registry": {"dispositions": [], "decisions": {"FIXTURE-EXP-01-DISPOSITION-1": {"recorded_at": ago(1), "event_id": "e1"}}},
           "record": {"rows": []}, "decision_sources": [], "unavailable": []}
    src.update(kw)
    return src


# ------------------------------------------------------------------ selection rules

def test_fresh_verified_finding_leads_when_nothing_is_urgent():
    b = overview.compose(sources(), NOW)
    assert b["lead"]["id"] == "experiment:fixture_exp"
    learned = b["brief"]["learned"]
    assert learned["verification"] == "VERIFIED" and learned["qualifier"] == "PRELIMINARY"
    assert "−\u2060$1,500 after costs" in learned["explanation"] and "300 of 300 trades" in learned["explanation"]
    assert b["brief"]["attention"]["severity"] == "low" and "Only you can confirm" in b["brief"]["attention"]["explanation"]


def test_critical_operational_attention_outranks_a_verified_finding():
    b = overview.compose(sources(forward=forward(kill_switch=True)), NOW)
    assert b["lead"]["id"] == "health:kill_switch" and b["brief"]["attention"]["severity"] == "critical"
    failed = overview.compose(sources(forward=forward(collector={"status": "FAILED", "target_session": "2026-11-11", "failed_at": ago(0.2)})), NOW)
    assert failed["brief"]["attention"]["headline"] == "The collector missed a session"
    blocked = overview.compose(sources(health=health(run_allowed=False)), NOW)
    assert blocked["lead"]["id"] == "health:blocked"


def test_old_finding_does_not_lead_and_quiet_is_said_plainly():
    b = overview.compose(sources(experiments=[experiment(days=10)],
                                 registry={"dispositions": [], "decisions": {"FIXTURE-EXP-01-DISPOSITION-1": {"recorded_at": ago(10)}}}), NOW)
    assert b["lead"]["id"] == "forward:now"
    assert b["quiet"]["is_quiet"] and b["quiet"]["text"].startswith("No new verified research since")


def test_recency_never_outranks_materiality():
    """A minor, inconclusive disposition recorded an hour ago ranks below a verified independent result from 5 days ago."""
    regs = {"dispositions": [disposition("TF-FIX-A-v1", "INSUFFICIENT_SAMPLE", 0.04)],
            "decisions": {"FIXTURE-EXP-01-DISPOSITION-1": {"recorded_at": ago(5)}}}
    b = overview.compose(sources(experiments=[experiment(days=5)], registry=regs), NOW)
    assert b["brief"]["learned"]["id"] == "experiment:fixture_exp"


def test_discoveries_are_at_most_three_and_never_repeat_the_brief():
    disp = [disposition(f"TF-FIX-{n}-v1", "NO_SUPPORTED_EDGE", 2 + n, source=f"reports/futures/claude_research/study_{n}_v1/D.json") for n in range(6)]
    b = overview.compose(sources(registry={"dispositions": disp, "decisions": {"FIXTURE-EXP-01-DISPOSITION-1": {"recorded_at": ago(1)}}}), NOW)
    ids = [d["id"] for d in b["discoveries"]]
    assert len(ids) == 3 and b["brief"]["learned"]["id"] not in ids
    assert ids == [f"disposition:reports/futures/claude_research/study_{n}_v1/D.json" for n in range(3)]   # newest equal-weight first


def test_nothing_is_manufactured_when_records_are_empty():
    b = overview.compose(sources(experiments=[], registry={"dispositions": [], "decisions": {}}), NOW)
    assert b["brief"]["learned"] is None and b["discoveries"] == []
    assert b["brief"]["attention"]["headline"] == "Nothing needs your attention"
    assert b["status"]["net_pnl"]["cents"] is None and b["status"]["profitability"]["verified_profitable"] == 0


def test_a_missing_source_is_reported_not_guessed():
    b = overview.compose(sources(forward=None, health=None, unavailable=[{"source": "forward", "reason": "OSError: fixture"}]), NOW)
    assert b["brief"]["now"] is None and b["status"]["paper"] is None and b["unavailable"][0]["source"] == "forward"


def test_a_followed_up_positive_claim_is_not_news():
    disp = [disposition("TF-FIX-G1-v1", "FURTHER_TESTING_JUSTIFIED", 6, source="reports/futures/claude_research/family_v1/D.json"),
            disposition("TF-FIX-G1-STAGEA-v1", "NO_SUPPORTED_EDGE", 5, source="reports/futures/claude_research/family_stage_a_v1/D.json")]
    assert set(overview.follow_ups(disp)) == {"TF-FIX-G1-v1"}
    found = overview.disposition_insights(disp, NOW)
    assert [f["id"] for f in found] == ["disposition:reports/futures/claude_research/family_stage_a_v1/D.json"]
    res = overview.compose_results(sources(registry={"dispositions": disp, "decisions": {}}))
    fam = next(e for e in res["entries"] if e["key"] == "program:reports/futures/claude_research/family_v1/D.json")
    assert fam["verdict_class"] == "rejected" and fam["verdict_text"] == "Justified further testing (later no supported edge)."
    assert fam["trials"][0]["followed_up_by"]["id"] == "TF-FIX-G1-STAGEA-v1"


def test_supported_needs_a_registered_verdict_that_is_not_preliminary():
    assert overview.compose(sources(experiments=[experiment("SUPPORTED_EDGE", "PRELIMINARY")]), NOW)["status"]["profitability"]["verified_profitable"] == 0
    assert overview.compose(sources(experiments=[experiment("SUPPORTED_EDGE", "VERIFIED")]), NOW)["status"]["profitability"]["verified_profitable"] == 1
    for code in ("QUALIFIED_HISTORICAL_CANDIDATE", "FURTHER_TESTING_JUSTIFIED", "EXPLORATORY_CANDIDATE", "MAGNITUDE_SKILL_DEMONSTRATED"):
        assert overview.VERDICT_CLASS[code] == "promising"           # development success is never "supported"


def test_money_and_missing_values():
    assert overview.money(None) == "—" and overview.money(-198710) == "−\u2060$1,987" and overview.money(372886) == "+\u2060$3,729"


# ------------------------------------------------------------------ live records

@pytest.fixture(scope="module")
def live():
    src = overview.gather()
    if src["unavailable"]:
        pytest.skip(f"live sources unavailable: {src['unavailable']}")
    return src


def test_live_brief_quotes_the_records(live):
    b = overview.compose(live)
    assert b["schema"] == "arca.brief.v1" and b["brief"]["now"] is not None
    assert len(b["discoveries"]) <= 3
    for item in [*filter(None, b["brief"].values()), *b["discoveries"]]:
        assert item["headline"] and item["explanation"] and item["evidence"] and item["source_time"]
        assert set(item["score"]["factors"]) == set(overview.WEIGHTS)
    fwd = live["forward"]
    if fwd["status"] == "WARM_UP":
        assert f"{fwd['warmup']['admitted']} of {fwd['warmup']['required']}" in b["brief"]["now"]["headline"]


def test_live_results_match_the_experiment_evidence(live):
    r = overview.compose_results(live)
    for row in live["experiments"]:
        s = row["summary"]
        if not s:
            continue
        entry = next(e for e in r["entries"] if e["key"] == f"experiment:{s['key']}")
        primary = s["trials"][entry["detail"]["trial"]]
        assert primary["role"] == "PRIMARY"
        assert entry["stats"]["net_cents"] == primary["stats"]["net_cents"] and entry["stats"]["trades"] == primary["stats"]["trades"]
        assert entry["stats"]["stress_net_cents"] == s["costs"]["net_3_ticks_cents"]
    rows = {x["experiment_id"]: x for x in research.strategy_rows(None, None, None)["rows"] if x["current"]}
    for e in (e for e in r["entries"] if e["group"] == "development"):
        x = rows[e["detail"]["experiment_id"]]
        assert e["stats"]["trades"] == x["trades"] and e["verification"] == "DEVELOPMENT RESULT ONLY"
        assert e["verdict_class"] != "supported"
    assert r["counts"]["supported"] == 0 or any(e["verdict_class"] == "supported" and e["group"] in ("forward", "independent") for e in r["entries"])


def test_brief_and_results_routes_are_read_only_and_remote_readable(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "LOGINS_FILE", tmp_path / "remote_logins")
    monkeypatch.setenv("ARCA_REMOTE_LOGINS", "owner@example.test")
    monkeypatch.setattr(overview, "gather_cached", lambda: sources())          # route wiring only; fixture data
    client = TestClient(server.create_app())
    remote = {"X-Forwarded-For": "100.64.0.7", "Tailscale-User-Login": "owner@example.test"}
    for path in ("/api/arca/v1/brief", "/api/arca/v1/results"):
        assert client.get(path).status_code == 200
        assert client.get(path, headers=remote).status_code == 200
        assert client.post(path, headers=remote).status_code == 403
        assert client.get(path, headers={**remote, "Tailscale-User-Login": "intruder@example.test"}).status_code == 403
        assert client.post(path).status_code == 405                              # no write route exists locally either


# ------------------------------------------------------------------ ThesisIQ forecast record (engineering fixtures)

def forecast_src(rows=None, broken=False):
    audit = {"generated_at": ago(0.1), "counts": {"eligible_under_rules": 0, "scored_outcomes": 510,
             "problem_counts": {"stale_reference_price": 492, "stale_atr": 493}}}
    v1 = {"C_range": {"hit_all": {"estimate": 0.498}, "zero_centred_all": {"estimate": 0.4941}},
          "E_headline_holm": {"H3": {"estimate": 0.5389, "n": 373, "ci95": [0.4781, 0.5995]}}}
    summary = {"generated_at": ago(0.1), "journal_integrity": {"status": "broken" if broken else "ok", "breaks": [{"line": 7}]}}
    rows = rows if rows is not None else [{"date": "2026-11-12", "logged_at": "2026-11-12T13:05:00+00:00", "schema_version": "1"}]
    return {"audit": audit, "audit_v1": v1, "summary": summary, "journal_rows": rows}


def test_forecast_audit_is_a_traceable_finding_and_never_called_skill():
    findings, attention = overview.forecast_insights(forecast_src(), NOW)
    (f,) = findings
    assert f["headline"] == "ThesisIQ forecasts: skill not shown; 0 of 510 had valid inputs" and attention == []
    assert "49.8% against 49.4%" in f["explanation"] and "53.9% of 373" in f["explanation"] and "47.8% to 60.0%" in f["explanation"]
    assert {e["ref"] for e in f["evidence"]} == {overview.FORECAST_AUDIT, overview.FORECAST_AUDIT_V1, overview.FORECAST_REPORT}
    assert f["qualifier"] == "Range coverage is not directional accuracy or profit" and f["verification"] == "RECORDED"


def test_forecast_attention_only_for_problems_in_the_records():
    late = [{"date": "2026-11-10", "logged_at": "2026-11-10T13:05:00+00:00", "schema_version": "1"}]
    _, attention = overview.forecast_insights(forecast_src(rows=late), NOW)          # NOW is 07:00 ET: 2026-11-11 expected
    assert [a["id"] for a in attention] == ["forecasts:morning-missing"] and "2026-11-11" in attention[0]["explanation"]
    stale = [{"date": "2026-11-12", "logged_at": "2026-11-12T13:05:00+00:00", "schema_version": "2", "input_status": "stale_atr",
              "atr_age_sessions": 104}]
    _, attention = overview.forecast_insights(forecast_src(rows=stale, broken=True), NOW)
    assert {a["id"] for a in attention} == {"forecasts:stale-inputs", "forecasts:chain-broken"}
    assert next(a for a in attention if a["id"] == "forecasts:chain-broken")["severity"] == "high"
    assert overview.forecast_insights(None, NOW) == ([], [])


def test_live_brief_quotes_the_forecast_audit_exactly():
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    if not (root / overview.FORECAST_AUDIT).is_file():
        pytest.skip("forecast audit evidence not present on this machine")
    audit = json.loads((root / overview.FORECAST_AUDIT).read_text())
    findings, _ = overview.forecast_insights(overview.forecast_record(), datetime.now(timezone.utc))
    assert findings and findings[0]["headline"].endswith(
        f"{audit['counts']['eligible_under_rules']} of {audit['counts']['scored_outcomes']} had valid inputs")


# ------------------------------------------------------------------ collector failures (engineering fixtures)

def test_collector_provider_failures_are_reported_apart_and_never_quoted():
    url_issue = "ConnectionError: Connection reset by peer for url /v2/aggs?apiKey=FIXTURE-SECRET"
    reports = {"ES/NQ": {"generated_at": ago(0.5), "target_session": "2026-11-11", "results": [
                   {"product": "NQ", "session": "2026-11-10", "status": "warmup", "issue_kinds": []},
                   {"product": "NQ", "session": "2026-11-11", "status": "provider_failure",
                    "issue_kinds": [overview._issue_kind(url_issue)]}]},
               "M2K shadow": {"generated_at": ago(0.4), "target_session": "2026-11-11", "results": [
                   {"product": "M2K", "session": "2026-11-11", "status": "data_unavailable", "issue_kinds": ["incomplete bars"]}]}}
    (item,) = overview.collector_insights(reports, NOW)
    assert item["id"] == "collector:ES/NQ" and item["headline"] == "The ES/NQ collector failed to fetch NQ 2026-11-11"
    assert "connection lost" in item["explanation"] and "FIXTURE-SECRET" not in str(item) and "apiKey" not in str(item)
    assert item["severity"] == "medium" and "Keep the Mac awake" in item["next_action"]
    assert overview.collector_insights({"ES/NQ": {"results": [{"status": "warmup"}]}}, NOW) == []


def test_collector_reports_keep_no_raw_issue_text():
    reports = overview.collector_reports()
    for rep in reports.values():
        for r in (rep or {}).get("results", []):
            assert set(r) == {"product", "session", "status", "issue_kinds"}
            assert set(r["issue_kinds"]) <= {"connection lost", "rate limited", "incomplete bars", "other"}
    assert overview._issue_kind("RuntimeError:Massive rate limit reached; rerun to resume from preserved pages") == "rate limited"


def test_collector_state_separates_a_completed_run_from_admitted_sessions():
    ok_health = {"items": [{"check": "collector_state", "level": "OK"}]}
    failed = {"ES/NQ": {"results": [{"product": "NQ", "session": "2026-11-11", "status": "provider_failure"}]}}
    clean = {"ES/NQ": {"results": [{"product": "NQ", "session": "2026-11-11", "status": "warmup"}]}}
    done = {"status": "COMPLETED"}
    assert overview.collector_state(done, ok_health, failed) == {"state": "DEGRADED", "state_reason": "not fetched: NQ 2026-11-11"}
    assert overview.collector_state(done, ok_health, clean)["state"] == "HEALTHY"
    assert overview.collector_state({"status": "FAILED"}, ok_health, clean)["state"] == "ATTENTION_REQUIRED"
    assert overview.collector_state(done, {"items": [{"check": "collector_state", "level": "FAIL"}]}, clean)["state"] == "ATTENTION_REQUIRED"
