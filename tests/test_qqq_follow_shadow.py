"""QQQ-SUPPORT-FOLLOW-SHADOW-v1 on synthetic data only: no market data is read."""
from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from src.research import qqq_follow_shadow as F

ET = ZoneInfo("America/New_York")


def _record(day, t, follow, flagged=True, brk="BREAK", level="SESSION_SWING_LOW", L=500.0):
    return {"date": day, "level": level, "L": L, "touch_end_utc": t, "next_support": L - 1, "next_synthetic": False,
            "break": brk, "follow": follow, "flagged": flagged,
            "features": {k: flagged for k in F.FLAG}, "key": f"{day}|{t}|{level}|{L}"}


def _sessions(n, start=date(2025, 3, 3)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def test_frozen_code_matches_pins():
    F.verify_pins()


def test_flag_needs_all_three_strictly_true():
    assert F.flagged({"BELOW_SMA20": True, "BELOW_EMA200": True, "RVOL_GE_1_5": True})
    assert not F.flagged({"BELOW_SMA20": True, "BELOW_EMA200": None, "RVOL_GE_1_5": True})
    assert not F.flagged({"BELOW_SMA20": True, "BELOW_EMA200": True, "RVOL_GE_1_5": False})


def test_warm_up_sessions_are_never_scored_and_unresolved_or_unflagged_never_count():
    days = _sessions(F.WARMUP_SESSIONS + 2)
    recs = [_record(days[0], 1, "REACHED"),                        # warm-up session
            _record(days[-1], 5, "RECLAIMED"), _record(days[-1], 4, "REACHED"),
            _record(days[-1], 6, "NONE"),                          # unresolved
            _record(days[-1], 7, "REACHED", flagged=False),        # not flagged
            _record(days[-1], 8, None, brk="REJECT")]              # no break
    assert F.hits_in_order(recs, F.scored_sessions(days)) == [1, 0]   # time order, scored sessions only
    st = F.evaluate(recs, days)
    assert st["status"] == "RUNNING" and st["resolved_flagged_breaks"] == 2 and st["warm_up_sessions"] == F.WARMUP_SESSIONS
    assert st["descriptive"]["flagged_unresolved"] == 1 and st["descriptive"]["unflagged_resolved_breaks"] == 1


def test_status_during_warm_up():
    assert F.evaluate([], _sessions(F.WARMUP_SESSIONS))["status"] == "WARM_UP"


@pytest.mark.parametrize("p,expected", [(0.9, "FORWARD_SUPPORTED"), (0.1, "FORWARD_NOT_SUPPORTED")])
def test_e_processes_reach_their_verdicts(p, expected):
    days = _sessions(F.WARMUP_SESSIONS + 1)
    rnd = random.Random(3)
    recs = [_record(days[-1], i, "REACHED" if rnd.random() < p else "RECLAIMED") for i in range(200)]
    assert F.evaluate(recs, days)["status"] == expected


def test_cap_makes_an_uncrossed_run_inconclusive():
    days = _sessions(F.WARMUP_SESSIONS + 1)
    recs = [_record(days[-1], i, "REACHED" if i % 2 else "RECLAIMED") for i in range(F.CAP_BREAKS)]
    st = F.evaluate(recs, days)
    assert st["edge"]["crossed_at"] is None and st["futility"]["crossed_at"] is None
    assert st["status"] == "FORWARD_INCONCLUSIVE"
    # Hits after the cap never change the verdict.
    more = recs + [_record(days[-1], F.CAP_BREAKS + i, "REACHED") for i in range(100)]
    assert F.evaluate(more, days)["status"] == "FORWARD_INCONCLUSIVE"


def test_append_only_check_flags_relabels_and_missing_events():
    a, b = _record("2026-12-15", 1, "REACHED"), _record("2026-12-15", 2, "RECLAIMED")
    assert F.append_only_changes([a, b], [a, b, _record("2026-12-16", 3, "REACHED")]) == []
    changed = F.append_only_changes([a, b], [a, {**b, "follow": "REACHED"}])
    assert changed[0]["change"] == "relabelled" and "follow" in changed[0]["fields"]
    assert F.append_only_changes([a, b], [a])[0]["change"] == "missing"


def test_chain_is_order_and_content_sensitive():
    x, y = {"k": 1}, {"k": 2}
    assert F.chain(F.chain("0" * 64, x), y) != F.chain(F.chain("0" * 64, y), x)
    assert F.chain("0" * 64, x) == F.chain("0" * 64, {"k": 1})


def _minutes(n_sessions, seed=1):
    """Synthetic 1-minute rows: a drifting walk with volume bursts, full 09:30-15:59 sessions."""
    rnd, rows, px = random.Random(seed), [], 500.0
    for day in _sessions(n_sessions, date(2025, 3, 3)):
        d = date.fromisoformat(day)
        for m in range(390):
            t = datetime(d.year, d.month, d.day, 9, 30, tzinfo=ET) + timedelta(minutes=m)
            step = rnd.gauss(-0.004, 0.12)
            o, c = px, px + step
            rows.append({"t": int(t.astimezone(timezone.utc).timestamp() * 1000), "o": o, "c": c,
                         "h": max(o, c) + abs(rnd.gauss(0, 0.05)), "l": min(o, c) - abs(rnd.gauss(0, 0.05)),
                         "v": 1000 * (4 if rnd.random() < 0.08 else 1)})
            px = c
    return rows


def test_build_events_on_synthetic_bars_is_causal_day_by_day():
    from src.research import qqq_mtf_data as D

    rows = _minutes(14)
    ses = D.minutes_by_session(rows, "2025-01-01", "2025-12-31")
    adm, refused = D.admit(ses)
    assert len(adm) == 14 and refused == []

    def recs(days):
        agg = D.aggregate(ses, days)
        return [F.record(e) for e in F.build_events(agg["5m"], agg["1D"], agg["1W"])]

    full = recs(adm)
    assert full and all(r["features"].keys() == set(F.FLAG) for r in full)
    assert any(r["flagged"] for r in full)
    # Adding a later session never changes events already recorded for earlier sessions.
    assert F.append_only_changes(recs(adm[:-1]), full) == []


def test_download_plan_and_ready_time():
    import importlib.util
    from pathlib import Path

    p = Path(__file__).resolve().parents[1] / "scripts/research/qqq_follow_shadow_download.py"
    spec = importlib.util.spec_from_file_location("dl", p)
    dl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dl)
    assert dl.completed_through(datetime(2026, 12, 1, 19, 59, tzinfo=ET)) == date(2026, 11, 30)
    assert dl.completed_through(datetime(2026, 12, 1, 20, 0, tzinfo=ET)) == date(2026, 12, 1)
    assert dl.plan("2026-12-04", date(2026, 12, 8), {"2026-12-07"}) == ["2026-12-04", "2026-12-08"]   # weekend skipped
    with pytest.raises(SystemExit):
        dl.first_session([])                                                   # unregistered: refuses


def test_collection_gate_refuses_without_authorization_and_keeps_the_h2_guard():
    from src.data_acquisition import protected
    from src.data_acquisition.forward_collection import ForwardCollectionRefused, assert_collection_authorized

    with pytest.raises(ForwardCollectionRefused):
        assert_collection_authorized("QQQ", "massive", date(2026, 12, 1), date(2026, 12, 1), today=date(2026, 12, 2), rows=[])
    with pytest.raises(protected.ProtectedWindow):
        protected.assert_permitted("QQQ", date(2026, 12, 1), date(2026, 12, 1))


def test_first_forward_session_is_after_registration():
    import importlib.util
    from pathlib import Path

    p = Path(__file__).resolve().parents[1] / "scripts/research/qqq_follow_shadow_register.py"
    spec = importlib.util.spec_from_file_location("reg", p)
    reg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reg)
    assert reg.first_forward_session(datetime(2026, 11, 30, 22, 40, tzinfo=ET)) == "2026-12-01"
    assert reg.first_forward_session(datetime(2026, 12, 1, 9, 29, tzinfo=ET)) == "2026-12-01"
    assert reg.first_forward_session(datetime(2026, 12, 1, 9, 30, tzinfo=ET)) == "2026-12-02"
    assert reg.first_forward_session(datetime(2026, 12, 4, 16, 0, tzinfo=ET)) == "2026-12-07"   # Friday -> Monday
