"""Health gate for the unattended C1 forward run (src/paper_execution/health.py, scripts/paper/health_c1.py).

Synthetic inputs only: no provider, no launchd, no real evidence is written."""
import importlib.util
import json
from collections import namedtuple
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from src.paper_execution import health

ROOT = Path(__file__).resolve().parents[1]
Usage = namedtuple("Usage", "total used free")
GB = 1024 ** 3


def weekdays(start: str, end: str) -> list[str]:
    d, out = date.fromisoformat(start), []
    while d <= date.fromisoformat(end):
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def admitted(sessions, products=("ES", "NQ")):
    return [{"event_type": "session", "product": p, "session": s} for s in sessions for p in products]


CAL = {"scheduled_sessions": [d for d in weekdays("2026-10-26", "2027-12-31") if d not in
                              ("2026-11-26", "2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26",
                               "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24")],
       "early_close": {"2026-11-27": "12:00", "2026-12-24": "12:00", "2027-11-26": "12:00"}}


def test_disk_thresholds():
    assert health.disk(usage=lambda p: Usage(0, 0, 10 * GB))["level"] == "OK"
    assert health.disk(usage=lambda p: Usage(0, 0, 3 * GB))["level"] == "WARN"
    assert health.disk(usage=lambda p: Usage(0, 0, int(1.5 * GB)))["level"] == "FAIL"


def test_latency_is_measured_from_same_day_receipts():
    got = datetime(2026, 11, 9, 23, 43, tzinfo=timezone.utc)
    row = {"event_type": "session_rejection", "selected_contract": "NQZ6",
           "source_receipts": [{"ticker": "NQZ6", "retrieved_at": got.isoformat(),
                                "last_window_start_utc": (got - timedelta(hours=8, minutes=1)).isoformat()}]}
    out = health.latency([row])
    assert out["hours"] == 8.0 and out["realtime"] is False
    assert health.latency([])["level"] == "WARN"


def test_one_session_behind_is_normal_more_is_flagged():
    today = date(2026, 11, 10)
    rows = admitted(weekdays("2026-10-26", "2026-11-06"))
    fresh = health.collector(rows, CAL, "NQ", today, None)[0]
    assert fresh["level"] == "OK" and fresh["behind"] == ["2026-11-09"]
    rows = admitted(weekdays("2026-10-26", "2026-11-03"))
    assert health.collector(rows, CAL, "NQ", today, None)[0]["level"] == "FAIL"     # 3 behind


def test_catchup_window_projects_no_stall_inside_the_calendar():
    # catchup_calendar_v1: closures are skipped and early closes settle, so no known weekday holds a pair for ever
    today = date(2026, 11, 10)
    out = {i["check"]: i for i in health.collector(admitted(weekdays("2026-10-26", "2026-11-09")), CAL, "NQ", today, None)}
    w = out["catchup_window"]
    assert w["free_pairs"] == 20 and w["level"] == "OK"
    assert w["never_admittable_ahead"] == [] and w["one_session_a_run_from"] is None and w["stalls_from"] is None


def test_catchup_window_ignores_closures_but_fails_once_outages_fill_it():
    days = weekdays("2026-10-26", "2027-07-09")
    never = set(CAL["early_close"]) | (set(days) - set(CAL["scheduled_sessions"]))
    rows = admitted([d for d in days if d not in never])
    out = {i["check"]: i for i in health.collector(rows, CAL, "NQ", date(2027, 7, 12), None)}
    # closures no longer count; unsettled early closes (no rejection recorded) still hold their pairs
    early_held = len([d for d in CAL["early_close"] if d <= "2027-07-09"]) * 2
    assert out["catchup_window"]["free_pairs"] == 20 - early_held
    outages = [d for d in days if d not in never][:10]                              # ten scheduled days never admitted
    rows = admitted([d for d in days if d not in never and d not in outages])
    out = {i["check"]: i for i in health.collector(rows, CAL, "NQ", date(2027, 7, 12), None)}
    assert out["catchup_window"]["free_pairs"] < 2 and out["catchup_window"]["level"] == "FAIL"


def test_a_running_collector_blocks_and_a_stale_one_warns():
    now = datetime(2026, 11, 10, 23, 40, tzinfo=timezone.utc)
    rows = admitted(weekdays("2026-10-26", "2026-11-09"))
    running = {"status": "RUNNING", "started_at": (now - timedelta(minutes=20)).isoformat()}
    item = health.collector(rows, CAL, "NQ", date(2026, 11, 10), running, now)[-1]
    assert item["level"] == "FAIL" and item["check"] in health.BLOCKING
    stale = {"status": "RUNNING", "started_at": (now - timedelta(hours=30)).isoformat()}
    assert health.collector(rows, CAL, "NQ", date(2026, 11, 10), stale, now)[-1]["level"] == "WARN"


def test_calendar_coverage_flags_the_protocols_horizon():
    config = {"evaluation_boundary": "2026-11-10T07:47:47+00:00"}
    item = health.calendar_coverage(CAL, config, date(2026, 11, 10))
    assert item["level"] == "WARN" and item["calendar_ends"] == "2027-12-31" and item["verdict_month"] == "2028-11"
    assert health.calendar_coverage(CAL, config, date(2027, 12, 6))["level"] == "FAIL"           # 18 sessions left
    # v2's calendar runs to 2028-11-30, the month forward_stats reaches 24 months from a 2026-11 first session
    v2 = {**CAL, "scheduled_sessions": CAL["scheduled_sessions"] + weekdays("2028-01-03", "2028-11-30")}
    assert health.calendar_coverage(v2, config, date(2026, 11, 10))["level"] == "OK"
    assert health.calendar_coverage(v2, config, date(2026, 11, 24), "2026-11-23")["level"] == "OK"
    late = health.calendar_coverage(v2, config, date(2026, 12, 2), "2026-12-01")       # a slipped warm-up
    assert late["level"] == "WARN" and late["verdict_month"] == "2028-12"


def test_the_gate_fails_closed(monkeypatch, tmp_path):
    def broken():
        raise OSError("disk unreadable")
    monkeypatch.setattr(health, "disk", broken)
    monkeypatch.setattr(health, "BACKUPS", tmp_path)
    result = health.check(include_agents=False)
    assert result["run_allowed"] is False and "health_error" in result["blocked_by"]
    assert result["mode"].startswith("FORWARD PAPER · DELAYED DATA") and "not real-time" in result["mode"]


def test_cli_exit_codes_and_outputs(monkeypatch, tmp_path, capsys):
    spec = importlib.util.spec_from_file_location("health_c1", ROOT / "scripts/paper/health_c1.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(cli, "OUT", tmp_path)
    blocked = {"schema": "arca_paper_health_v1", "overall": "FAIL", "run_allowed": False, "blocked_by": ["disk"],
               "checked_at": "2026-11-10T00:00:00+00:00", "mode": health.MODE,
               "items": [{"check": "disk", "level": "FAIL", "detail": "1.0 GB free", "blocks_run": True}]}
    monkeypatch.setattr(cli.health, "check", lambda **k: blocked)
    monkeypatch.setattr("sys.argv", ["health_c1.py", "--no-agents"])
    assert cli.main() == 3
    written = json.loads((tmp_path / "HEALTH.json").read_text())
    assert written["run_allowed"] is False
    assert json.loads((tmp_path / "HEALTH_LOG.jsonl").read_text().splitlines()[-1])["not_ok"] == ["FAIL:disk"]
    monkeypatch.setattr(cli.health, "check", lambda **k: {**blocked, "overall": "WARN", "run_allowed": True, "blocked_by": []})
    assert cli.main() == 0
    assert "BLOCKED by disk" in capsys.readouterr().out


def test_wrapper_runs_the_gate_first_and_only_exit_zero_permits_a_run():
    text = (ROOT / "scripts/mac/arca_paper_c1_daily.sh").read_text()
    assert text.index("health_c1.py") < text.index("forward_c1.py --run")
    assert "if [[ $code -ne 0 ]]" in text
    # waiting refusals are logged only when the gate independently says nothing is evaluable; the texts are pinned
    assert '"$waiting" == "True"' in text
    # after a successful run: an independent from-scratch verification, then the session review, each alerting on failure
    assert text.index("RUN_OK") < text.index("forward_c1.py --verify") < text.index("review_c1_sessions.py")
    # low disk warns on every run before the gate's 2 GB block, and never blocks by itself
    assert text.index("DISK_WARNING") < text.index("forward_c1.py --run") and '"$disk" == WARN*' in text
    assert "nothing to evaluate yet" in (ROOT / "src/paper_execution/forward.py").read_text()
    assert "no forward-observed session is admissible yet" in (ROOT / "src/paper_execution/runner.py").read_text()


def test_stage_waits_until_an_evaluation_session_is_admitted():
    config = {"evaluation_boundary": "2026-11-10T07:47:47+00:00", "product": "NQ"}
    before = [{"event_type": "session", "product": "NQ", "session": d, "recorded_at": "2026-11-09T23:00:00+00:00"}
              for d in weekdays("2026-10-26", "2026-11-06")]
    after = [{"event_type": "session", "product": "NQ", "session": d, "recorded_at": f"{d}T23:30:00+00:00"}
             for d in weekdays("2026-11-10", "2026-11-24")]
    assert health.stage(before, config)["waiting_for_evaluation"] is True
    nine = health.stage(before + after[:9], config)                          # 19 admitted: still warm-up
    assert nine["waiting_for_evaluation"] is True and nine["admitted"] == 19
    ready = health.stage(before + after, config)
    assert ready["waiting_for_evaluation"] is False and ready["evaluable"][0] == after[10]["session"]


def test_session_review_item_follows_the_review_file(tmp_path):
    assert health.session_review(tmp_path)["level"] == "OK"                      # no journal yet
    (tmp_path / "c1_s1").mkdir()
    (tmp_path / "c1_s1" / "journal.jsonl").write_text("")
    assert health.session_review(tmp_path)["level"] == "WARN"                    # journals, no review
    (tmp_path / "PROCESSING_LOG.jsonl").write_text(json.dumps({"processed_at": "2026-11-24T00:30:00+00:00"}) + "\n")
    ok = {"ok": True, "reviewed_at": "x", "last_processed": "2026-11-24T00:30:00+00:00", "latest_session": "2026-11-23",
          "expected_evaluation_sessions": ["2026-11-23"], "runs": {}}
    (tmp_path / "SESSION_REVIEW.json").write_text(json.dumps(ok))
    assert health.session_review(tmp_path)["level"] == "OK"
    (tmp_path / "SESSION_REVIEW.json").write_text(json.dumps({**ok, "last_processed": "2026-11-23T00:30:00+00:00"}))
    assert health.session_review(tmp_path)["level"] == "WARN"                    # stale review
    bad = {**ok, "ok": False, "runs": {"c1_s1": {"checks": [{"check": "fees", "ok": False}]}}}
    (tmp_path / "SESSION_REVIEW.json").write_text(json.dumps(bad))
    item = health.session_review(tmp_path)
    assert item["level"] == "FAIL" and "c1_s1:fees" in item["detail"] and "session_review" not in health.BLOCKING
