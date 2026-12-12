"""Gate for owner-authorized unattended runs (TV-UNATTENDED-AUTH-v1)."""
import json
from datetime import datetime
import pytest
from src.research import tradingview_unattended as u

G1 = "TV-MGC-G1-PARITY-v1"
NOON = datetime(2026, 11, 17, 12, 0).astimezone()
ROWS = [{"event_type": u.EVENT, "name": u.NAME, "event_id": "x", "payload": u.SCOPE, "payload_sha256": u._hash(u.SCOPE)}]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(u, "HOME", tmp_path / "nw"); monkeypatch.setattr(u, "KILL", tmp_path / "STOP")
    (tmp_path / "nw").mkdir()
    return tmp_path / "nw"


def job(home, name, started, unattended=True, outcome=None):
    f = home / name; f.mkdir()
    (f / "registration.json").write_text(json.dumps({"preset": G1, "unattended": unattended, "started_at": started.timestamp()}))
    if outcome:
        (f / "outcome.json").write_text(json.dumps(outcome))


def test_allowed_inside_scope(home):
    assert u.check(G1, NOON, idle=600, rows=ROWS)["allowed"]


@pytest.mark.parametrize("kw,why", [
    (dict(rows=[]), "No valid"),
    (dict(preset="TV-MNQ-OR_RETEST-15-2R-demo-v1"), "not in the authorized scope"),
    (dict(now=datetime(2026, 11, 17, 7, 59).astimezone()), "Outside"),
    (dict(now=datetime(2026, 11, 17, 20, 0).astimezone()), "Outside"),
    (dict(idle=60), "not idle"),
    (dict(idle=None), "not idle"),
])
def test_refusals(home, kw, why):
    args = dict(preset=G1, now=NOON, idle=600, rows=ROWS); args.update(kw)
    with pytest.raises(u.UnattendedRefused, match=why):
        u.check(args.pop("preset"), **args)


def test_kill_switch_daily_cap_and_goal(home):
    u.KILL.write_text("stop")
    with pytest.raises(u.UnattendedRefused, match="Kill switch"):
        u.check(G1, NOON, idle=600, rows=ROWS)
    u.KILL.unlink()
    for i in range(3):
        job(home, f"j{i}", NOON.replace(hour=9 + i), outcome={"state": "blocked", "restored": True})
    with pytest.raises(u.UnattendedRefused, match="Daily cap"):
        u.check(G1, NOON, idle=600, rows=ROWS)
    assert u.check(G1, NOON.replace(day=18), idle=600, rows=ROWS)["allowed"]          # a new day
    job(home, "done", NOON, unattended=False, outcome={"state": "completed", "restored": True})
    with pytest.raises(u.UnattendedRefused, match="Goal met"):
        u.check(G1, NOON.replace(day=18), idle=600, rows=ROWS)


def test_tampered_authorization_is_refused(home):
    bad = [dict(ROWS[0], payload=dict(u.SCOPE, max_runs_per_day=99))]
    with pytest.raises(u.UnattendedRefused, match="No valid"):
        u.check(G1, NOON, idle=600, rows=bad)


def test_wait_for_start_waits_while_active_and_refuses_other_reasons_at_once(home, monkeypatch):
    calls = {"n": 0}
    def fake_check(preset, require_idle=True):
        calls["n"] += 1
        if calls["n"] < 3:
            raise u.UnattendedRefused("Mac not idle long enough (1 s < 300 s)")
        return {"allowed": True}
    monkeypatch.setattr(u, "check", fake_check); monkeypatch.setattr(u, "idle_seconds", lambda: 1)
    assert u.wait_for_start(G1, max_wait_s=60, poll_s=0, out=lambda *a, **k: None) == {"allowed": True} and calls["n"] == 3
    monkeypatch.setattr(u, "check", lambda p, require_idle=True: (_ for _ in ()).throw(u.UnattendedRefused("Kill switch present")))
    with pytest.raises(u.UnattendedRefused, match="Kill switch"):
        u.wait_for_start(G1, max_wait_s=60, poll_s=0, out=lambda *a, **k: None)
    assert u.main([G1]) == 3


def test_hand_started_runs_skip_only_the_idle_wait(home):
    assert u.check(G1, NOON, idle=0.2, rows=ROWS, require_idle=False)["allowed"]
    with pytest.raises(u.UnattendedRefused, match="Outside"):            # every other rule still applies
        u.check(G1, datetime(2026, 11, 17, 21, 0).astimezone(), idle=0.2, rows=ROWS, require_idle=False)


def test_withdrawal_refuses_every_unattended_start():
    from src.research import tradingview_unattended as u
    rows = [{'event_type': u.EVENT, 'name': u.NAME, 'payload': u.SCOPE, 'payload_sha256': u._hash(u.SCOPE), 'event_id': 'a'},
            {'event_type': u.WITHDRAWAL, 'name': u.NAME, 'event_id': 'b'}]
    import pytest
    with pytest.raises(u.UnattendedRefused, match='withdrawn'):
        u.check('TV-MGC-G1-PARITY-v1', rows=rows, require_idle=False)


# ---- TV-UNATTENDED-AUTH-v2 (owner 2026-11-18): engineering checks only, 6/day over all presets, 08:00-20:00 -------------
def _v2_rows(tmp_path, monkeypatch):
    from src.research import tradingview_unattended as u, experiment_registry as reg
    path = tmp_path / "registry.jsonl"
    rec = u.record_authorization_v2(path)                       # written to a temporary copy only
    monkeypatch.setattr(reg, "PATH", path)
    rows = reg.read_registry()
    monkeypatch.setattr(u, "HOME", tmp_path / "jobs"); (tmp_path / "jobs").mkdir()
    monkeypatch.setattr(u, "KILL", tmp_path / "STOP")
    return u, rows, rec


def test_v2_allows_engineering_presets_and_refuses_trials(tmp_path, monkeypatch):
    import pytest
    from src.research import tradingview_presets as tp
    u, rows, rec = _v2_rows(tmp_path, monkeypatch)
    assert rec["name"] == "TV-UNATTENDED-AUTH-v2" and rec["payload"]["preset_kind"] == "engineering_verification"
    eng = "TV-NQ-LD-SELFTEST-v1"
    assert u.check(eng, now=NOON, idle=400, rows=rows)["allowed"]
    trials = [k for k, p in tp.PRESETS.items() if p.kind == "research_trial"]
    for pid in trials[:3]:
        with pytest.raises(u.UnattendedRefused):
            u.check(pid, now=NOON, idle=400, rows=rows)
    with pytest.raises(u.UnattendedRefused, match="window"):
        u.check(eng, now=NOON.replace(hour=21), idle=400, rows=rows)
    with pytest.raises(u.UnattendedRefused, match="idle"):
        u.check(eng, now=NOON, idle=10, rows=rows)
    (tmp_path / "STOP").write_text("")
    with pytest.raises(u.UnattendedRefused, match="Kill"):
        u.check(eng, now=NOON, idle=400, rows=rows)


def test_v2_daily_cap_counts_all_presets_and_never_repeats(tmp_path, monkeypatch):
    import json, pytest
    u, rows, _ = _v2_rows(tmp_path, monkeypatch)
    for i in range(6):
        f = tmp_path / "jobs" / f"j{i}"; f.mkdir()
        (f / "registration.json").write_text(json.dumps({"preset": f"OTHER-{i}", "unattended": True, "started_at": NOON.timestamp()}))
    with pytest.raises(u.UnattendedRefused, match="Daily cap"):
        u.check("TV-NQ-LD-SELFTEST-v1", now=NOON, idle=400, rows=rows)
    f = tmp_path / "jobs" / "done"; f.mkdir()
    (f / "registration.json").write_text(json.dumps({"preset": "TV-NQ-LD-SELFTEST-v1", "unattended": False, "started_at": 0}))
    (f / "outcome.json").write_text(json.dumps({"state": "completed", "restored": True}))
    with pytest.raises(u.UnattendedRefused, match="Goal met"):
        u.check("TV-NQ-LD-SELFTEST-v1", now=NOON, idle=400, rows=rows)


def test_v2_withdrawal_and_tamper_refuse(tmp_path, monkeypatch):
    import pytest
    u, rows, _ = _v2_rows(tmp_path, monkeypatch)
    tampered = [dict(r, payload=dict(r["payload"], max_runs_per_day=99)) if r.get("name") == u.NAME2 else r for r in rows]
    with pytest.raises(u.UnattendedRefused):
        u.check("TV-NQ-LD-SELFTEST-v1", now=NOON, idle=400, rows=tampered)
    withdrawn = rows + [{"event_type": u.WITHDRAWAL, "name": u.NAME2}]
    with pytest.raises(u.UnattendedRefused, match="withdrawn"):
        u.check("TV-NQ-LD-SELFTEST-v1", now=NOON, idle=400, rows=withdrawn)


def test_real_registry_v2_matches_the_approved_dry_run():
    from src.research import tradingview_unattended as u, experiment_registry as reg
    rec = [r for r in reg.read_registry() if r.get("name") == u.NAME2]
    assert len(rec) == 1 and rec[0]["event_id"].startswith("b71a2cd4") and rec[0]["payload_sha256"].startswith("4d1fb870")   # approved 2026-11-18
