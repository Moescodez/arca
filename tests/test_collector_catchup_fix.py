"""Tests for catch-up policy catchup_calendar_v1 (owner approved 2026-11-18). Installed as tests/test_collector_catchup_fix.py."""
import hashlib
import json
from datetime import date

from src.paper_execution import health
from src.research import prospective_futures_collector as collector

CAL = {"scheduled_sessions": ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-27", "2026-11-30", "2026-12-01"],
       "early_close": {"2026-11-27": "13:15"}}


def _bind(tmp_path, monkeypatch, calendar=CAL, sha=None):
    raw = json.dumps(calendar).encode()
    (tmp_path / "CALENDAR.json").write_bytes(raw)
    (tmp_path / "FORWARD_CONFIG.json").write_text(json.dumps({"calendar": {"sha256": sha or hashlib.sha256(raw).hexdigest()}}))
    monkeypatch.setattr(collector, "FORWARD_GROUP_DIR", tmp_path)


def _rej(product, session, recorded, issue="NQZ6:missing_rth_minutes:210"):
    return {"event_type": "session_rejection", "product": product, "session": session, "recorded_at": recorded, "issues": [issue]}


def test_catchup_sessions_itself_is_unchanged_for_other_callers():
    sessions = collector._catchup_sessions(date(2026, 11, 27))
    assert date(2026, 11, 26) in sessions and sessions == sorted(sessions)     # M2K shadow still sees every weekday


def test_closures_skipped_and_early_close_kept_until_settled(tmp_path, monkeypatch):
    _bind(tmp_path, monkeypatch)
    cal, issue = collector._bound_calendar()
    assert issue is None
    sessions = collector._catchup_sessions(date(2026, 11, 30))
    pending, skipped = collector._pending(sessions, set(), [], cal)
    days = {str(s) for _, s in pending}
    assert "2026-11-26" not in days and "2026-11-27" in days and skipped["skipped_closures"] >= 1
    # a same-evening (pre-completion) rejection is retried
    early = [_rej("ES", "2026-11-27", "2026-11-27T23:31:00+00:00"), _rej("NQ", "2026-11-27", "2026-11-27T23:31:00+00:00")]
    pending, _ = collector._pending(sessions, set(), early, cal)
    assert ("ES", date(2026, 11, 27)) in pending
    # after the provider completed it, the recorded rejection settles it
    done = [_rej("ES", "2026-11-27", "2026-11-28T23:31:00+00:00"), _rej("NQ", "2026-11-27", "2026-11-28T23:31:00+00:00")]
    pending, skipped = collector._pending(sessions, set(), early + done, cal)
    assert all(str(s) != "2026-11-27" for _, s in pending) and skipped["settled_early_close_pairs"] == 2


def test_non_rth_rejection_of_early_close_is_retried(tmp_path, monkeypatch):
    _bind(tmp_path, monkeypatch)
    cal, _ = collector._bound_calendar()
    rows = [_rej("ES", "2026-11-27", "2026-11-29T00:00:00+00:00", issue="no_contract")]
    pending, _ = collector._pending(collector._catchup_sessions(date(2026, 11, 30)), set(), rows, cal)
    assert ("ES", date(2026, 11, 27)) in pending


def test_regular_session_rejection_is_always_retried(tmp_path, monkeypatch):
    _bind(tmp_path, monkeypatch)
    cal, _ = collector._bound_calendar()
    rows = [_rej("ES", "2026-11-24", "2026-11-26T00:00:00+00:00")]
    pending, _ = collector._pending(collector._catchup_sessions(date(2026, 11, 30)), set(), rows, cal)
    assert ("ES", date(2026, 11, 24)) in pending


def test_unavailable_calendar_keeps_old_behaviour(tmp_path, monkeypatch):
    _bind(tmp_path, monkeypatch, sha="0" * 64)
    cal, issue = collector._bound_calendar()
    assert cal is None and issue == "catchup_calendar_unavailable:sha_mismatch"
    sessions = collector._catchup_sessions(date(2026, 11, 30))
    pending, _ = collector._pending(sessions, set(), [], cal)
    assert ("ES", date(2026, 11, 26)) in pending                                   # old behaviour: every weekday
    monkeypatch.setattr(collector, "FORWARD_GROUP_DIR", tmp_path / "missing")
    assert collector._bound_calendar()[1].startswith("catchup_calendar_unavailable:")


def test_weekday_outside_calendar_range_is_kept(tmp_path, monkeypatch):
    _bind(tmp_path, monkeypatch)
    cal, _ = collector._bound_calendar()
    pending, _ = collector._pending([date(2026, 11, 20), date(2026, 12, 2)], set(), [], cal)
    assert {str(s) for _, s in pending} == {"2026-11-20", "2026-12-02"}


def test_daily_collect_reports_policy_and_skips(tmp_path, monkeypatch):
    (tmp_path / "fwd").mkdir()
    _bind(tmp_path / "fwd", monkeypatch)
    monkeypatch.setattr(collector, "BASE", tmp_path / "prospective")
    monkeypatch.setattr(collector, "LEDGER", tmp_path / "prospective/evidence.jsonl")
    monkeypatch.setattr(collector, "STATE", tmp_path / "prospective/state.json")
    monkeypatch.setattr(collector, "REPORT", tmp_path / "daily.json")
    monkeypatch.setattr(collector, "START", date(2026, 11, 23))
    monkeypatch.setattr(collector, "load_dotenv", lambda *a, **k: None)
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    monkeypatch.delenv("POLYGON_API_KEY", raising=False)
    monkeypatch.setattr("src.research.experiment_registry.PATH", tmp_path / "registry.jsonl")
    collector.STATE.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(collector, "_latest_complete_session", lambda now: date(2026, 11, 27))
    report = collector.daily_collect()
    assert report["catchup_policy"] == "catchup_calendar_v1" and report["catchup_skipped"]["skipped_closures"] == 1
    assert report["pending_product_sessions"] == 8                                 # 23, 24, 25, 27 x ES/NQ; 26 skipped


def test_health_projects_no_stall_inside_calendar_and_counts_outages(monkeypatch):
    monkeypatch.setattr(health, "COLLECTOR_START", date(2026, 11, 23))
    rows = [{"event_type": "session", "product": p, "session": s} for p in ("ES", "NQ") for s in ("2026-11-23", "2026-11-25", "2026-11-30")]
    rows += [_rej(p, "2026-11-27", "2026-11-28T23:31:00+00:00") for p in ("ES", "NQ")]
    items = health.collector(rows, CAL, "NQ", date(2026, 11, 30), None)
    window = next(i for i in items if i["check"] == "catchup_window")
    assert window["stalls_from"] is None and window["one_session_a_run_from"] is None
    assert window["stuck"] == ["ES:2026-11-24", "NQ:2026-11-24"]                  # an outage still holds pairs; 26 and 27 do not
