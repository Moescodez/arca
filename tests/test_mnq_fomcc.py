"""TF-MNQ-FOMCC-v1: cycle arithmetic and signal. Every input is a hand-worked date or a synthetic minute; no market data."""
from __future__ import annotations

import json

import pandas as pd
from types import SimpleNamespace

import pytest

from src.research import mnq_fomcc as F

DAYS = F.statement_days()


@pytest.mark.parametrize("session, day, week, arm", [
    ("2021-01-27", 0, 0, "EVEN"),      # statement day
    ("2021-01-26", -1, 0, "EVEN"),     # day before: week 0 starts here
    ("2021-01-25", -2, -1, "ODD"),
    ("2021-01-19", -6, -1, "ODD"),     # Monday 18 Jan is a holiday but still a weekday in cycle time
    ("2021-01-28", 1, 0, "EVEN"),
    ("2021-02-01", 3, 0, "EVEN"),
    ("2021-02-02", 4, 1, "ODD"),
    ("2021-02-09", 9, 2, "EVEN"),
    ("2021-03-08", 28, 5, "ODD"),      # 28 weekdays after 2021-01-27; 2021-03-17 is 7 ahead, so counted from the last one
    ("2021-03-05", 27, 5, "ODD"),
    ("2021-02-26", 22, 4, "EVEN"),
    ("2021-03-09", -6, -1, "ODD"),     # 6 weekdays before 2021-03-17
])
def test_cycle_days_weeks_and_arms(session, day, week, arm):
    assert F.cycle_day(session, DAYS) == day
    assert F.cycle_week(day) == week
    assert F.arm_of_session(session, DAYS) == arm


def test_long_gaps_fall_outside_every_arm_and_unbracketed_dates_are_none():
    # 2020-07-29 -> 2020-09-16: 2020-09-04 is 27 weekdays after (week 5) and 8 before the next statement
    assert F.arm_of_session("2020-09-04", DAYS) == "ODD"
    assert F.cycle_week(34) == 7 and F.arm_of_session("2019-01-02", DAYS) is None   # before the first statement day


def test_calendar_rule_and_exceptions_are_frozen_in_the_file():
    cal = json.loads(F.CALENDAR.read_text())
    assert "2020-03-16" in cal["statement_days"] and "2019-10-04" not in cal["statement_days"]
    assert cal["statement_days"] == sorted(cal["statement_days"]) and len(cal["statement_days"]) == 57
    assert all(len(d) == 10 for d in cal["statement_days"])


def _minute(session, minute, close=16000.0):
    return SimpleNamespace(session=session, et_minute=minute, close=close, volume=1000.0, contract="NQH1",
                           iso_end_et=f"{session}T09:31:00-05:00")


def test_signal_only_at_the_0930_bar_on_the_arms_sessions_with_a_rounded_stop():
    events = []
    emit = lambda kind, **kw: events.append((kind, kw))  # noqa: E731
    even = F.FOMCCStrategy(DAYS, mode="EVEN", evaluation_sessions=["2021-01-26", "2021-01-25"])
    assert even.on_minute(_minute("2021-01-26", F.SIGNAL_MINUTE - 1), emit) is None
    sig = even.on_minute(_minute("2021-01-26", F.SIGNAL_MINUTE, close=16001.0), emit)
    assert sig["direction"] == 1 and sig["limit"] == 16001.0 and sig["cycle_arm"] == "EVEN"
    assert sig["stop"] == 15888.75                      # 16001 * 0.993 = 15888.993, rounded down to the 0.25 grid
    assert even.on_minute(_minute("2021-01-25", F.SIGNAL_MINUTE), emit) is None          # an ODD session
    assert even.on_minute(_minute("2021-01-28", F.SIGNAL_MINUTE), emit) is None          # not an evaluation session
    odd = F.FOMCCStrategy(DAYS, mode="ODD")
    assert odd.on_minute(_minute("2021-01-25", F.SIGNAL_MINUTE), emit)["cycle_arm"] == "ODD"
    every = F.FOMCCStrategy(DAYS, mode="ALL")
    assert every.on_minute(_minute("2021-01-25", F.SIGNAL_MINUTE), emit) and every.on_minute(_minute("2021-01-26", F.SIGNAL_MINUTE), emit)
    with pytest.raises(ValueError):
        F.FOMCCStrategy(DAYS, mode="SHORT")


def test_spec_draft_is_consistent_with_the_module():
    spec, _ = F.load_spec(F.SPEC)
    assert set(spec["trials"]) == {f"{spec['id']}-{s}" for s in ("PRIMARY", "STRESS", "CONTROL", "ALL")}
    assert {r["strategy"] for r in spec["runs"].values()} == {"EVEN", "ODD", "ALL"}
    assert spec["strategy"]["flat_et_minute"] == 955 and spec["strategy"]["stop_fraction"] == F.STOP_FRACTION
    assert spec["data"]["stage_E"]["economics"]["point_value"] == 2.0 and "REUSED" in spec["data"]["stage_E"]["class"]
    # at the window's high (about 16,760) one contract's risk stays under the $250 cap: 0.70% stop + 3 reserve ticks + fee
    risk = (16760 * 0.007 + 3 * 0.25) * 2.0 + 1.22
    assert risk < spec["sizing_layers"]["Q1"]["rules"]["risk_cap_usd"]


def test_independent_check_reads_eastern_minutes_from_utc_nanoseconds():
    import pandas as pd

    ts = pd.Timestamp("2021-01-26 09:30", tz="America/New_York").tz_convert("UTC")
    et = pd.to_datetime(pd.Series([ts.value]), utc=True).dt.tz_convert("America/New_York")
    assert int((et.dt.hour * 60 + et.dt.minute).iloc[0]) == F.SIGNAL_MINUTE


# ------------------------------------------------------------------ dry run of the whole pipeline on synthetic bars
# Engineering fixture: made-up prices around the 2021-01-27 statement, never market data. It exercises run_stage (all
# four spec runs through the pinned engine), evaluate, descriptive and per_session_contrast before the real run.

def _synthetic_minutes(sessions):
    from datetime import date as _date

    from src.paper_execution.runner import minute_frame
    from src.research.prospective_futures_collector import _normalize

    frames = []
    for k, day in enumerate(sessions):
        drift = 0.25 if F.arm_of_session(day, DAYS) == "EVEN" else -0.25        # even sessions rise, odd ones fall
        et = pd.date_range(f"{day} 09:30", periods=390, freq="min", tz="America/New_York")
        closes = [12000.0 + 10 * k + drift * (i // 3) for i in range(390)]     # at most 32.5 points a day: inside the 0.70% stop
        opens = [closes[0]] + closes[:-1]
        rows = pd.DataFrame({"window_start": et.tz_convert("UTC").as_unit("ns").asi8, "open": opens,
                             "high": [max(o, c) + 0.25 for o, c in zip(opens, closes)], "low": [min(o, c) - 0.25 for o, c in zip(opens, closes)],
                             "close": closes, "volume": 1000, "session_end_date": day, "ticker": "NQH1", "transactions": 10,
                             "dollar_volume": 1.0})
        frames.append(_normalize(rows, "NQH1", _date.fromisoformat(day))[0])
    return minute_frame(pd.concat(frames, ignore_index=True), "NQ")


def test_dry_run_of_all_four_arms_through_the_pinned_engine(tmp_path):
    import numpy as np

    from src.paper_execution import topstep_rules as tr

    spec, spec_sha = F.load_spec(F.SPEC)
    sessions = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2021-01-19", "2021-02-12")]
    data = _synthetic_minutes(sessions)
    reports = F.run_stage(tmp_path, market="MNQ", data=data, spec=spec, spec_sha=spec_sha, calendar=tr.Calendar("synthetic"),
                          evaluation=sessions, feed={"kind": "synthetic", "sessions": sessions}, days=DAYS)
    assert set(reports) == set(spec["runs"])
    even = F.trades_of(spec, reports, spec["evaluation"]["primary"], sessions)
    odd = F.trades_of(spec, reports, spec["evaluation"]["control"], sessions)
    every = F.trades_of(spec, reports, f"{spec['id']}-ALL", sessions)
    stress = F.trades_of(spec, reports, spec["evaluation"]["stress"], sessions)
    assert {t["session"] for t in even} == {s for s in sessions if F.arm_of_session(s, DAYS) == "EVEN"}
    assert {t["session"] for t in odd} == {s for s in sessions if F.arm_of_session(s, DAYS) == "ODD"}
    assert len(every) == len(even) + len(odd) and len(stress) == len(even)
    for t in even + odd:
        assert t["side"] == 1 and t["exit_tag"] == "FORCED_FLAT"
        assert t["exit_at_ms"] - t["entry_at_ms"] == (955 - 571) * 60 * 1000          # filled at 09:31, flat at 15:55
    assert np.mean([t["net_cents"] for t in even]) > 0 > np.mean([t["net_cents"] for t in odd])
    assert sum(t["net_cents"] for t in stress) < sum(t["net_cents"] for t in even)       # 3 ticks cost more than 1
    result = F.evaluate(spec, reports, sessions)
    assert result["primary_trades"] == len(even) and "verdict" in result
    contrast = F.per_session_contrast(spec, reports, sessions, DAYS)
    assert contrast["even_trades"] == len(even) and contrast["difference_usd"] > 0
    desc = F.descriptive(spec, reports, sessions, "E")
    assert set(desc) == set(spec["trials"]) and all("by_year" in d for d in desc.values())
