"""FLOWTREND-CL-v1 engine, calendar, gate and scripts. Synthetic bars only: no test opens a real price file, the
registry or the network."""
from __future__ import annotations

import ast
import copy
import importlib.util
import json
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.data_acquisition import protected
from src.research import flowtrend_cl as ft

ROOT = Path(__file__).resolve().parents[1]
SLOTS = ft.PARAMS.slots


def script(name: str):
    path = ROOT / "scripts/research" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_{name}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def eia_rows(prep) -> list[dict]:
    return ft.eia_fallback_calendar(date.fromisoformat(str(prep.dates[0])), date.fromisoformat(str(prep.dates[-1])))


def build(minute, with_minutes=True):
    prep = ft.prepare(minute, with_minutes=with_minutes)
    return prep, ft.build_table(prep, eia_rows(prep))


@pytest.fixture(scope="module")
def world():
    minute = ft.synthetic_minutes(seed=1, sessions=330)
    prep, table = build(minute)
    return {"minute": minute, "prep": prep, "table": table, "result": ft.run_discovery(prep, table)}


# --- calendars ---------------------------------------------------------------------------------------------------------

def test_session_calendar_rules():
    assert ft.easter(2016) == date(2016, 3, 27) and ft.easter(2019) == date(2019, 4, 21) and ft.easter(2011) == date(2011, 4, 24)
    reason = ft.non_decision_reason
    assert reason(date(2015, 7, 3)) == "federal holiday: Independence Day"          # 4 July on a Saturday
    assert reason(date(2010, 12, 31)) == "federal holiday: New Year's Day"          # 1 January 2011 on a Saturday
    assert reason(date(2015, 10, 12)) == "federal holiday: Columbus Day"
    assert reason(date(2021, 6, 18)) == "federal holiday: Juneteenth" and reason(date(2020, 6, 19)) is None
    assert reason(date(2016, 3, 25)) == "Good Friday"
    assert reason(date(2015, 11, 27)) == "day after Thanksgiving"
    assert reason(date(2014, 12, 24)) == "24 December"
    assert all(reason(d) == "April 2020 negative-price dates" for d in ft.APRIL_2020)
    assert reason(date(2015, 3, 14)) == "weekend" and reason(date(2015, 3, 11)) is None and reason(date(2020, 4, 23)) is None


def test_eia_fallback_calendar():
    assert ft.EIA_VARIANT == "literal" and ft.EIA_RULE == ft.eia_rule("literal")       # the owner's literal rule is frozen
    rows = ft.eia_fallback_calendar(date(2013, 12, 1), date(2016, 2, 1))
    by_date: dict[str, list[dict]] = {}
    for r in rows:
        assert set(r) == {"date", "skip_from", "skip_until", "reason"}
        by_date.setdefault(r["date"], []).append(r)
    span = lambda d: [(r["skip_from"], r["skip_until"]) for r in by_date.get(d, [])]
    # known Wednesdays, including the weeks after both clock changes
    for d in ("2015-03-11", "2015-11-04", "2014-06-18", "2016-01-20"):
        assert span(d) == [("09:00", "11:10")]
    # a Monday-holiday week (Martin Luther King Jr. Day, 2016-01-18): Thursday morning only, no Friday rule
    assert span("2016-01-21") == [("09:00", "11:10")] and span("2016-01-22") == []
    assert span("2016-01-19") == [] and span("2016-01-14") == [] and span("2016-01-15") == []
    # Wednesday holidays, 2013-12-25 and 2014-01-01: the Thursday morning; the Friday release is NOT cleared (labelled)
    assert span("2013-12-26") == span("2014-01-02") == [("09:00", "11:10")]
    assert span("2013-12-27") == span("2014-01-03") == []
    assert span("2013-12-25") == span("2014-01-01") == [("09:00", "11:10")]
    # a Friday holiday (2015-07-03 observed) does not trigger the holiday-week rule
    assert span("2015-07-02") == [] and span("2015-07-03") == []
    # the mask is in ET bar ends: 09:00..11:10 skipped, decisions resume at 11:15
    dates = np.array(["2015-03-11", "2015-11-04", "2016-01-21", "2016-01-19", "2016-01-22"], dtype="datetime64[D]")
    mask = ft.eia_mask(dates, rows, SLOTS)
    for k in (0, 1, 2):
        assert mask[k, :SLOTS.index(670) + 1].all() and not mask[k, SLOTS.index(675):].any() and mask[k].sum() == 27
    assert not mask[3].any() and not mask[4].any()
    # ET slots map to different UTC hours on either side of a clock change
    t = ft.decision_times_ns(np.array(["2015-03-04", "2015-03-11", "2015-10-28", "2015-11-04"], dtype="datetime64[D]"), SLOTS)
    hours = [pd.Timestamp(x, tz="UTC").hour for x in t[:, 0]]
    assert hours == [14, 13, 13, 14]


def test_wide_variant_is_the_one_line_alternative():
    wide = ft.eia_rule("wide")
    assert wide["holiday_week"] == ft.EIA_HOLIDAY_WEEK_WIDE and wide["wednesday"] == ft.EIA_RULE["wednesday"]
    span = lambda a, b: {(r["date"], r["skip_from"], r["skip_until"]) for r in ft.eia_fallback_calendar(a, b, wide)}
    assert span(date(2016, 1, 18), date(2016, 1, 22)) == {("2016-01-20", "09:00", "11:10"), ("2016-01-21", "09:00", "13:30"),
                                                          ("2016-01-22", "09:00", "13:30")}
    assert span(date(2013, 12, 23), date(2013, 12, 27)) == {("2013-12-25", "09:00", "11:10"), ("2013-12-26", "09:00", "13:30"),
                                                            ("2013-12-27", "09:00", "13:30")}
    assert span(date(2015, 6, 29), date(2015, 7, 3)) == {("2015-07-01", "09:00", "11:10")}       # Friday holiday: no trigger
    dates = np.array(["2016-01-20", "2016-01-21", "2016-01-22"], dtype="datetime64[D]")
    mask = ft.eia_mask(dates, ft.eia_fallback_calendar(date(2016, 1, 18), date(2016, 1, 22), wide), SLOTS)
    assert mask[0].sum() == 27 and mask[1].all() and mask[2].all()
    literal, wide_doc = ft.calendar_document(), ft.calendar_document(wide)
    assert (literal["variant"], wide_doc["variant"]) == ("literal", "wide") and len(wide_doc["rows"]) > len(literal["rows"])
    assert "not excluded" in literal["label"] and "not excluded" not in wide_doc["label"]


def test_calendar_document_is_deterministic_and_matches_the_frozen_file():
    doc = ft.calendar_document()
    assert doc == ft.calendar_document() and doc["coverage"] == ["2010-06-06", "2021-06-30"]
    assert all(date.fromisoformat(r["date"]).weekday() in (2, 3) for r in doc["rows"])
    assert all((r["skip_from"], r["skip_until"]) == ("09:00", "11:10") for r in doc["rows"])
    assert doc["variant"] == "literal" and doc["rule"] == ft.EIA_RULE
    assert doc["owner_words"] == "fallback EIA calendar (skipping Wednesday mornings and holiday-week Thursday mornings from 09:00–11:15 ET)"
    assert doc["non_decision_weekdays"]["2020-04-20"] == "April 2020 negative-price dates"
    frozen = ROOT / ft.CALENDAR_REL
    if frozen.exists():
        assert json.loads(frozen.read_text()) == doc


# --- guards -------------------------------------------------------------------------------------------------------------

def tiny(stamps, iid=1, price=50.0):
    return pd.DataFrame({"ts": pd.to_datetime(stamps, utc=True), "instrument_id": iid, "open": price, "high": price + 0.05,
                         "low": price - 0.05, "close": price, "volume": 10})


def test_end_time_and_protected_window_guards(monkeypatch):
    ok = tiny(["2021-06-30T20:58:00Z", "2021-06-30T20:59:00Z"])
    assert len(ft.guard_frame(ok)) == 2
    late = tiny(["2021-06-30T20:59:00Z", "2021-06-30T21:00:00Z"])
    with pytest.raises(ft.WindowViolation):
        ft.guard_frame(late)
    with pytest.raises(ft.WindowViolation):
        ft.prepare(late)
    with pytest.raises(ft.WindowViolation):
        ft.guard_frame(tiny(["2026-07-01T14:00:00Z"]))
    # the protected-window guard is independent of the end-time guard
    monkeypatch.setattr(ft, "_END", pd.Timestamp("2030-01-01T00:00:00Z"))
    with pytest.raises(protected.ProtectedWindow):
        ft.guard_frame(tiny(["2026-07-01T14:00:00Z"]))
    with pytest.raises(protected.ProtectedWindow):
        ft.guard_frame(tiny(["2026-06-30T23:30:00Z"]))         # 19:30 ET belongs to trade date 2026-07-01


def test_loader_guards_and_format(tmp_path):
    def write(name, stamps, price="50.250000000"):
        lines = ["ts_event,rtype,publisher_id,instrument_id,open,high,low,close,volume,symbol"]
        lines += [f"{s},33,1,77,{price},{price},{price},{price},5,CL.v.0" for s in stamps]
        (tmp_path / name).write_text("\n".join(lines) + "\n")

    with pytest.raises(FileNotFoundError):
        ft.load_raw(tmp_path)
    write("ohlcv-1m_2021-01-01_x.csv", ["2021-06-30T20:58:00.000000000Z", "2021-06-30T20:59:00.000000000Z"])
    frame = ft.load_raw(tmp_path)
    assert list(frame.columns) == ["ts", "instrument_id", "open", "high", "low", "close", "volume"] and frame.close.eq(50.25).all()
    write("ohlcv-1m_2021-06-30_y.csv", ["2021-06-30T21:00:00.000000000Z"])
    with pytest.raises(ft.WindowViolation):
        ft.load_raw(tmp_path)
    (tmp_path / "ohlcv-1m_2021-06-30_y.csv").unlink()
    write("ohlcv-1m_2020-01-01_z.csv", ["2020-03-02T15:00:00.000000000Z"], price="50250000000")
    with pytest.raises(ValueError, match="pretty_px"):
        ft.load_raw(tmp_path)
    with pytest.raises(ValueError, match="tick grid"):
        ft.prepare(tiny(["2020-03-02T15:00:00Z"], price=50.255))
    with pytest.raises(ValueError, match="duplicate"):
        ft.guard_frame(tiny(["2020-03-02T15:00:00Z", "2020-03-02T15:00:00Z"]))


def test_loader_fails_closed_on_missing_columns_and_reused_instrument_ids(tmp_path):
    header = "ts_event,rtype,publisher_id,instrument_id,open,high,low,close,volume,symbol"
    row = lambda stamp, iid: f"{stamp},33,1,{iid},50.25,50.25,50.25,50.25,5,CL.v.0"
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "ohlcv-1m_2015.csv").write_text("ts_event,instrument_id,open,high,low,close\n2015-03-02T15:00:00.000000000Z,7,1,1,1,1\n")
    with pytest.raises(ValueError, match=r"ohlcv-1m_2015.csv lacks expected column\(s\) \['volume'\]"):
        ft.load_raw(bad)
    # one id seen 401 days apart, across two yearly chunks: the vendor reused it, so the no-roll-back rule cannot hold
    reused = tmp_path / "reused"
    reused.mkdir()
    (reused / "ohlcv-1m_2015.csv").write_text("\n".join([header, row("2015-03-02T15:00:00.000000000Z", 77)]) + "\n")
    (reused / "ohlcv-1m_2016.csv").write_text("\n".join([header, row("2016-04-06T15:00:00.000000000Z", 77)]) + "\n")
    with pytest.raises(ValueError, match="instrument_id reuse suspected"):
        ft.load_raw(reused)
    (reused / "ohlcv-1m_2016.csv").write_text("\n".join([header, row("2016-04-05T15:00:00.000000000Z", 77)]) + "\n")
    assert len(ft.load_raw(reused)) == 2                                               # exactly 400 days is allowed
    frame = ft.guard_frame(pd.concat([tiny(["2012-01-03T15:00:00Z"], iid=5), tiny(["2013-02-07T15:01:00Z"], iid=5),
                                      tiny(["2013-02-07T15:00:00Z"], iid=6)]))
    with pytest.raises(ValueError, match="first: 5, 401 days"):
        ft.assert_instrument_spans(frame)
    ft.assert_instrument_spans(frame[frame.instrument_id == 6])
    ft.assert_instrument_spans(ft.synthetic_minutes(seed=0, sessions=60))              # a listed contract lives for weeks


def test_trade_date_clock():
    wall = ["2015-03-08 18:00", "2015-03-09 09:00", "2015-03-09 16:59", "2015-03-09 17:05", "2015-03-09 18:00"]
    stamps = pd.DatetimeIndex(wall).tz_localize(ft.ET).tz_convert("UTC")
    prep = ft.prepare(tiny(stamps))
    assert [str(d) for d in prep.dates] == ["2015-03-09", "2015-03-10"] and prep.dropped_break_rows == 1


# --- held contract, roll, trend, risk unit ----------------------------------------------------------------------------

def test_held_contract_rule_and_no_roll_back():
    days = [{1: 10, 2: 5}, {1: 10, 2: 20}, {1: 30, 2: 5}, {1: 30, 2: 5}, {2: 1, 3: 9}, {2: 5, 3: 5}, {3: 7}]
    assert ft.held_contracts(days) == [None, 1, 2, 2, 2, 3, 3]
    assert ft.held_contracts([{1: 5, 2: 5}, {1: 5, 2: 5}, {}]) == [None, 1, 1]       # tie: lowest id, then keep the held one


def test_roll_gap_changes_neither_trend_nor_risk_and_never_rolls_back():
    wide, flat = (ft.synthetic_minutes(seed=4, sessions=200, gap_ticks=g) for g in (500, 0))
    (pa, ta), (pb, tb) = build(wide), build(flat)
    assert len(pa.rolls) >= 8 and all(r["gap_ticks"] == 500 and not r["irregular"] for r in pa.rolls)
    assert pb.offset.max() == 0 and pa.offset[-1] == 500 * len(pa.rolls)
    for name in ("d1", "d4", "D", "r_ticks", "v30", "m30", "cnt_v", "cnt_m", "signal", "clean", "eligible"):
        assert np.array_equal(getattr(ta, name), getattr(tb, name), equal_nan=True), name
    assert (ta.D != 0).any() and ta.clean.any()
    assert np.nanmax(np.abs(ta.limit - tb.limit)) >= 500                             # orders use the raw held contract
    # the old contract out-trades the new one the day after a roll: the held contract must not go back
    k = next(i for i, d in enumerate(pa.dates) if str(d) == pa.rolls[2]["trade_date"])
    old = pa.rolls[2]["old"]
    wall = pd.DatetimeIndex(wide.ts).tz_convert(ft.ET).tz_localize(None)
    day = (wall + pd.Timedelta(hours=6)).normalize() == pd.Timestamp(str(pa.dates[k]))
    spiked = wide.copy()
    spiked.loc[day & (wide.instrument_id == old), "volume"] *= 1000
    held = ft.prepare(spiked).held
    assert np.array_equal(held, pa.held) and (np.diff(held[1:]) >= 0).all()


def test_trend_state_and_risk_unit():
    up = np.arange(80, dtype=float)
    state = ft.trend_state(up)
    assert (state[:ft.WARM] == 0).all() and (state[ft.WARM:] == 1).all()
    assert (ft.trend_state(-up)[ft.WARM:] == -1).all() and (ft.trend_state(np.full(80, 5.0)) == 0).all()
    rng = np.random.default_rng(3)
    walk = np.cumsum(rng.normal(0, 5, 400)).round()
    assert np.array_equal(ft.trend_state(walk), ft.trend_state(walk + 12345))        # additive roll offset is harmless
    assert ft.risk_unit_ticks([100] * 14) == 30 and ft.risk_unit_ticks([101] * 14) == 31 and ft.risk_unit_ticks([10] * 14) == 20
    assert ft.risk_unit_ticks([395, 400] * 7) == math.ceil(0.30 * 397.5)


# --- look-ahead -------------------------------------------------------------------------------------------------------

FIELDS = ("eligible", "eia", "v30", "m30", "limit", "d1", "d4", "D", "cnt_v", "cnt_m", "signal", "clean")
CUTS = [(205, 660), (262, 540), (301, 810), (240, 600), (283, 630)]


def assert_same_up_to(full: ft.Table, part: ft.Table, i: int, slot: int):
    """Everything decided on dates before i, and on date i at bar ends up to `slot`, must be identical."""
    j = SLOTS.index(slot) + 1
    assert np.array_equal(full.dates[:i + 1], part.dates[:i + 1])
    for name in ("r_ticks", "held", "prior_ok"):
        assert np.array_equal(getattr(full, name)[:i + 1], getattr(part, name)[:i + 1]), name
    for name, a, b in [(n, getattr(full, n), getattr(part, n)) for n in FIELDS] + [(n, full.trend_ref[n], part.trend_ref[n]) for n in full.trend_ref]:
        assert np.array_equal(a[:i], b[:i], equal_nan=True) and np.array_equal(a[i, :j], b[i, :j], equal_nan=True), name
    inside = lambda key: key[0] < i or (key[0] == i and key[1] < j)
    assert {k: v for k, v in full.twins.items() if inside(k)} == {k: v for k, v in part.twins.items() if inside(k)}


def cut_and_perturbed(minute: pd.DataFrame, full: ft.Table, i: int, slot: int):
    """The bars cut at the decision time, and the same bars with everything from that time on replaced: prices moved,
    a fifth of the rows removed, and the volume handed to the contract that is not held."""
    cut = pd.Timestamp(ft.decision_times_ns(full.dates[i:i + 1], [slot])[0, 0], tz="UTC")
    later = np.asarray(pd.DatetimeIndex(minute.ts) >= cut)
    rng = np.random.default_rng(i)
    noisy = minute.copy()
    shift = np.where(later, rng.integers(-400, 400, len(minute)), 0) * ft.TICK
    for col in ("open", "high", "low", "close"):
        noisy[col] = (noisy[col] + shift).round(2)
    noisy["volume"] = np.where(later, np.where(minute.instrument_id > full.held[i], 100_000, 1), minute.volume)
    return minute[~later], noisy[~(later & (rng.random(len(minute)) < 0.2))]


@pytest.mark.parametrize("i,slot", CUTS)
def test_no_look_ahead_when_later_bars_are_cut_or_perturbed(world, i, slot):
    full = world["table"]
    cut, noisy = cut_and_perturbed(world["minute"], full, i, slot)
    assert_same_up_to(full, build(cut)[1], i, slot)
    changed = build(noisy)[1]
    assert_same_up_to(full, changed, i, slot)
    assert not np.array_equal(full.v30[i + 1:], changed.v30[i + 1:])                 # the perturbation did reach later bars
    assert not np.array_equal(full.held[i + 1:], changed.held[i + 1:])


def _late_trend(monkeypatch):
    honest = ft._asof
    monkeypatch.setattr(ft, "_asof", lambda ends, values, t: honest(ends, values, t + ft.HOUR_NS))


def _same_day_held(monkeypatch):
    honest = ft.held_contracts
    monkeypatch.setattr(ft, "held_contracts", lambda days: honest(days[1:] + days[-1:]))


def _rank_with_today(monkeypatch):
    def leaky(x, eligible, lookback):
        out = np.full(x.shape, -1, np.int64)
        for j in range(x.shape[1]):
            e = np.flatnonzero(eligible[:, j])
            if len(e) > lookback + 1:
                v = x[e, j]
                ahead = np.lib.stride_tricks.sliding_window_view(v, lookback)[2:]
                out[e[lookback:-1], j] = (ahead < v[lookback:-1, None]).sum(axis=1)
        return out
    monkeypatch.setattr(ft, "_rank_counts", leaky)


@pytest.mark.parametrize("leak", [_late_trend, _same_day_held, _rank_with_today])
def test_the_look_ahead_test_catches_planted_leaks(world, monkeypatch, leak):
    """Each planted leak (a trend bar read an hour early, the held contract chosen from the same day's volume, a rank
    window that slides one session ahead) must break the comparison at one cut or another."""
    leak(monkeypatch)
    full = build(world["minute"])[1] if leak is not _late_trend else None
    caught = 0
    for i, slot in CUTS:
        try:
            if leak is _late_trend:
                with pytest.raises(RuntimeError, match="look-ahead"):
                    build(world["minute"])
                caught += 1
                continue
            cut, noisy = cut_and_perturbed(world["minute"], full, i, slot)
            assert_same_up_to(full, build(cut)[1], i, slot)
            assert_same_up_to(full, build(noisy)[1], i, slot)
        except (AssertionError, KeyError):       # a same-day held contract can also name one with no close the day before
            caught += 1
    assert caught >= 1


# --- twins and spacing ------------------------------------------------------------------------------------------------

def test_twin_candidates_rule():
    eligible = np.arange(10, 400)
    d = np.zeros(400, int)
    d[[150, 180, 200, 230, 260, 261, 262, 263, 270, 280, 290, 299]] = 1
    assert ft.twin_candidates(eligible, d, 300, 1) == [180, 200, 230, 260, 261, 262, 263, 270, 280, 290, 299]   # 120 back = 180
    d2 = d.copy()
    d2[[200, 230, 260]] = 0                                                           # 8 in the window: extend back by 2
    d2[[40, 90, 120]] = 1
    assert ft.twin_candidates(eligible, d2, 300, 1) == [120, 150, 180, 261, 262, 263, 270, 280, 290, 299]
    d3 = np.zeros(400, int)
    d3[[20, 50, 299]] = 1
    assert ft.twin_candidates(eligible, d3, 300, 1) is None                           # fewer than 10 in all history
    d4 = d.copy()
    d4[300:] = 1                                                                      # nothing at or after the signal counts
    assert ft.twin_candidates(eligible, d4, 300, 1) == ft.twin_candidates(eligible, d, 300, 1)
    assert ft.twin_candidates(eligible, d, 300, -1) is None


def test_twins_on_the_table_are_causal_same_trend_and_eligible(world):
    t = world["table"]
    tested = ft.tested_signals(t)
    assert len(tested) >= 40
    for i, j in tested:
        twins, e = t.twins[(i, j)], np.flatnonzero(t.eligible[:, j])
        assert len(twins) >= ft.PARAMS.twin_min and max(twins) < i and twins == sorted(set(twins))
        assert all(t.eligible[k, j] and not t.eia[k, j] and t.D[k, j] == t.D[i, j] for k in twins)
        window = e[e < i][-ft.PARAMS.twin_sessions:]
        assert set(twins) == {int(k) for k in window if t.D[k, j] == t.D[i, j]}
        assert t.prior_ok[i] >= ft.PARAMS.eval_warmup
    assert not (t.signal & t.eia).any() and not (t.clean & ~t.signal).any()


def test_spacing_holds_when_a_signal_is_not_filled(world):
    prep, t = world["prep"], world["table"]
    assert (t.clean.sum(axis=1) <= ft.PARAMS.max_signals).all()
    for i in np.flatnonzero(t.clean.any(axis=1)):
        times = [SLOTS[j] for j in np.flatnonzero(t.clean[i])]
        assert all(b - a >= ft.PARAMS.spacing_min for a, b in zip(times, times[1:]))
    # a session whose first signal blocks a later band-and-trend bar
    i = next(int(k) for k in np.flatnonzero(t.signal.sum(axis=1) > t.clean.sum(axis=1)) if t.clean[k].sum() == 1)
    j = int(np.flatnonzero(t.clean[i])[0])
    side, limit = int(t.D[i, j]), int(t.limit[i, j])
    away = limit + side * 40
    mod = prep.minutes[i][0]
    path = [list(x) for x in prep.minutes[i]]
    for k, m in enumerate(mod):
        if SLOTS[j] <= m < SLOTS[j] + 5:
            path[1][k] = path[2][k] = path[3][k] = path[4][k] = away                  # price runs away: the limit never fills
    unfilled = copy.copy(prep)
    unfilled.minutes = {**prep.minutes, i: tuple(path)}
    rows = [x for x in ft.run_discovery(unfilled, t)["ledger"] if x["date_index"] == i]
    assert len(rows) == 1 and rows[0]["slot"] == ft._hhmm(SLOTS[j]) and rows[0]["filled"] is False and rows[0]["net_r"] is None
    # signals are fixed without any minute path at all
    blind = build(world["minute"], with_minutes=False)[1]
    assert np.array_equal(blind.clean, t.clean) and blind.twins == t.twins


# --- fills and exits --------------------------------------------------------------------------------------------------

def mins(*rows):
    return tuple(list(col) for col in zip(*rows))


def trade(rows, side=1, slot=600, limit=1000, r=50):
    return ft.simulate_trade(mins(*rows), slot, side, limit, r)


QUIET = (601, 1002, 1004, 1001, 1003)


def test_entry_rules():
    assert trade([(600, 1000, 1005, 999, 1003), QUIET])["fill_kind"] == "AT_OPEN"                 # opens at the limit
    gap = trade([(600, 990, 995, 985, 992), (601, 992, 993, 991, 992), (690, 1010, 1010, 1010, 1010)])
    assert gap["fill_kind"] == "AT_OPEN" and gap["gross_ticks"] == 10                              # filled at 1000, not 990
    assert trade([(600, 1003, 1005, 1000, 1002), QUIET])["filled"] is False                        # touch is not a fill
    assert trade([(600, 1003, 1005, 999, 1002), QUIET])["fill_kind"] == "THROUGH"                  # one tick through
    assert trade([(600, 1003, 1005, 1001, 1002), (604, 1003, 1004, 999, 1002)])["fill_mod"] == 604
    assert trade([(600, 1003, 1005, 1001, 1002), (605, 1000, 1004, 990, 1002)])["filled"] is False  # the order rested 5 minutes
    assert trade([(599, 1000, 1000, 990, 1000), (606, 990, 990, 990, 990)])["filled"] is False     # nothing before the decision
    short = trade([(600, 997, 1001, 996, 998), QUIET], side=-1)
    assert short["fill_kind"] == "THROUGH" and trade([(600, 997, 1000, 996, 998)], side=-1)["filled"] is False
    assert ft.simulate_trade(None, 600, 1, 1000, 50) == {"filled": False}


def test_fill_minute_rules():
    stop = trade([(600, 1003, 1005, 940, 990), QUIET])
    assert (stop["reason"], stop["exit_price"], stop["gross_ticks"]) == ("STOP", 950, -50)
    # the range passed the target but the close did not: it may predate the fill, so it is not counted
    waits = trade([(600, 1003, 1150, 999, 1100), (601, 1100, 1100, 1100, 1100), (690, 1020, 1020, 1020, 1020)])
    assert (waits["reason"], waits["exit_mod"], waits["gross_ticks"]) == ("TIME_90", 690, 20)
    took = trade([(600, 1003, 1150, 999, 1101), QUIET])
    assert (took["reason"], took["exit_price"], took["exit_mod"]) == ("TARGET", 1100, 600)
    both = trade([(600, 1003, 1150, 950, 1120), QUIET])
    assert (both["reason"], both["exit_price"]) == ("STOP", 950)                                    # stop reached = stop
    gapped = trade([(600, 940, 945, 930, 942), QUIET])
    assert (gapped["reason"], gapped["exit_price"], gapped["gross_ticks"]) == ("GAP_STOP", 940, -60)
    at_open = trade([(600, 1000, 1150, 999, 1100), (601, 1100, 1100, 1100, 1100), (690, 1020, 1020, 1020, 1020)])
    assert at_open["reason"] == "TIME_90"                                                           # same rule for at-open fills


def test_later_minute_rules():
    fill = (600, 1003, 1005, 999, 1002)
    both = trade([fill, (601, 1002, 1101, 950, 1000)])
    assert (both["reason"], both["exit_price"]) == ("STOP", 950)                                    # both in a minute: stop first
    gap = trade([fill, (601, 930, 935, 920, 931)])
    assert (gap["reason"], gap["exit_price"], gap["gross_ticks"]) == ("GAP_STOP", 930, -70)
    touch = trade([fill, (601, 1002, 1100, 1001, 1050), (602, 1050, 1101, 1040, 1060)])
    assert (touch["reason"], touch["exit_mod"], touch["gross_ticks"]) == ("TARGET", 602, 100)       # one tick through
    opened = trade([fill, (601, 1130, 1140, 1120, 1125)])
    assert (opened["reason"], opened["exit_price"]) == ("TARGET", 1100)                             # no price improvement
    stop_touch = trade([fill, (601, 1002, 1004, 950, 960)])
    assert (stop_touch["reason"], stop_touch["exit_price"]) == ("STOP", 950)
    short = trade([(600, 997, 1001, 996, 998), (601, 998, 1000, 899, 900)], side=-1)
    assert (short["reason"], short["exit_price"], short["gross_ticks"]) == ("TARGET", 900, 100)
    short_stop = trade([(600, 997, 1001, 996, 998), (601, 998, 1050, 899, 900)], side=-1)
    assert (short_stop["reason"], short_stop["exit_price"]) == ("STOP", 1050)


def test_time_exit_and_forced_flat():
    fill = (600, 1003, 1005, 999, 1002)
    on_time = trade([fill, (689, 1010, 1011, 1009, 1010), (690, 1012, 1090, 960, 1000)])
    assert (on_time["reason"], on_time["exit_mod"], on_time["exit_price"]) == ("TIME_90", 690, 1012)
    late = trade([fill, (689, 1010, 1011, 1009, 1010), (692, 1015, 1016, 1014, 1015)])
    assert (late["reason"], late["exit_mod"], late["exit_price"]) == ("TIME_90", 692, 1015)
    later_fill = trade([(600, 1003, 1005, 1001, 1002), (603, 1002, 1003, 999, 1001), (690, 1010, 1010, 1010, 1010),
                        (693, 1020, 1020, 1020, 1020)])
    assert (later_fill["fill_mod"], later_fill["exit_mod"]) == (603, 693)
    last = (810, 1003, 1005, 999, 1002)
    flat = trade([last, (864, 1010, 1011, 1009, 1010), (865, 1012, 1300, 900, 1000)], slot=810)
    assert (flat["reason"], flat["exit_mod"], flat["exit_price"]) == ("FLAT_1425", 865, 1012)
    ends = trade([last, (860, 1010, 1011, 1009, 1017)], slot=810)
    assert (ends["reason"], ends["exit_price"]) == ("FLAT_LAST_CLOSE", 1017)
    skipped = trade([last, (860, 1010, 1011, 1009, 1017), (866, 1030, 1030, 1030, 1030)], slot=810)
    assert (skipped["reason"], skipped["exit_price"]) == ("FLAT_LAST_CLOSE", 1017)


def test_direction_only_baseline():
    rows = [(599, 990, 990, 990, 990), (601, 1004, 1300, 700, 1002), (691, 1024, 1024, 1024, 1024)]
    b = ft.simulate_baseline(mins(*rows), 600, 1)
    assert b == {"filled": True, "gross_ticks": 20, "reason": "TIME_90"}                           # no stop, no target
    assert ft.simulate_baseline(mins(*rows), 600, -1)["gross_ticks"] == -20
    flat = ft.simulate_baseline(mins((810, 1000, 1000, 1000, 1000), (865, 1009, 1009, 1009, 1009)), 810, 1)
    assert (flat["gross_ticks"], flat["reason"]) == (9, "FLAT_1425")
    assert ft.simulate_baseline(mins((599, 1, 1, 1, 1)), 600, 1) == {"filled": False}


def test_cost_arithmetic(world):
    ledger = [x for x in world["result"]["ledger"] if x["filled"]]
    assert ledger
    for x in ledger:
        assert x["net_r"] == pytest.approx((x["gross_ticks"] - 4.12) / x["r_ticks"])
        assert x["net_r_stress"] == pytest.approx((x["gross_ticks"] - 6.12) / x["r_ticks"])
        assert x["net_r"] - x["net_r_stress"] == pytest.approx(2.0 / x["r_ticks"])
        assert x["mcl_contracts_at_400_usd"] == 400 // x["r_ticks"]
        assert x["d"] == pytest.approx(x["net_r"] - x["twin_mean_net_r"])
    assert ft.PARAMS.cost_ticks == 4.12 and ft.PARAMS.stress_cost_ticks == 6.12
    won = trade([(600, 1003, 1005, 999, 1002), (601, 1002, 1101, 1001, 1100)])
    assert (won["gross_ticks"] - 4.12) / 50 == pytest.approx(2 - 4.12 / 50)                        # a target is 2R less the cost


# --- statistic --------------------------------------------------------------------------------------------------------

def plant(minute: pd.DataFrame, table: ft.Table) -> pd.DataFrame:
    """After every tested signal: from 5 minutes after the bar, price moves 2.6R with the signal over 30 minutes, then
    gives it all back by minute 85. A bracket takes the target; a 90-minute hold keeps nothing."""
    ts = pd.DatetimeIndex(minute.ts).as_unit("ns").asi8.astype(float)
    when, shift = ft.decision_times_ns(table.dates, SLOTS), np.zeros(len(minute))
    for i, j in ft.tested_signals(table):
        minutes = (ts - when[i, j]) / ft.MIN_NS - 5
        shape = np.clip(np.minimum(minutes / 30, (80 - minutes) / 50), 0, 1)
        shift += int(table.D[i, j]) * 2.6 * int(table.r_ticks[i]) * shape
    out = minute.copy()
    for col in ("open", "high", "low", "close"):
        out[col] = (out[col] + np.rint(shift) * ft.TICK).round(2)
    return out


def test_planted_continuation_is_supported(world):
    prep, table = build(plant(world["minute"], world["table"]))
    r = ft.run_discovery(prep, table)
    assert r["counts"]["filled"] >= 30 and r["counts"]["exit_reasons"].get("TARGET", 0) >= 20
    assert r["primary"]["mean_d"] > 0.5 and r["primary"]["t_adjusted"] >= 3.0
    assert r["primary"]["t_unadjusted"] > r["primary"]["t_adjusted"]
    assert r["primary"]["mean_net_r"] > r["primary"]["baseline_mean_net_r"]
    assert all(r["conditions"].values()) and r["verdict"] == "SUPPORTED_IN_DISCOVERY"


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_zero_edge_random_walk_is_not_established(world, seed):
    r = world["result"] if seed == 1 else ft.run_discovery(*build(ft.synthetic_minutes(seed=seed, sessions=330)))
    assert r["counts"]["filled"] >= 30
    assert abs(r["primary"]["t_adjusted"]) < abs(r["primary"]["t_unadjusted"]) < 3.0 and abs(r["primary"]["mean_d"]) < 0.25
    assert r["verdict"] == "NOT_ESTABLISHED" and r["conditions"]["t_adjusted_at_least_3"] is False
    assert abs(r["twin_trades"]["mean_gross_r"]) < 0.10                                # about zero once costs are removed
    assert r["twin_trades"]["mean_net_r"] < r["twin_trades"]["mean_gross_r"]


def test_twin_session_weights_by_hand():
    # A has filled twins in sessions 1 and 2; B in sessions 2, 3, 4 and 5.
    # w_1 = 1/2, w_2 = 1/2 + 1/4, w_3 = w_4 = w_5 = 1/4; sum w = 2 = P; sum w^2 = 1/4 + 9/16 + 3/16 = 1; N_eff = 4 / 1.
    w = ft.twin_session_weights([[1, 2], [2, 3, 4, 5]])
    assert w["weights"] == {1: 0.5, 2: 0.75, 3: 0.25, 4: 0.25, 5: 0.25} and w["signals"] == 2
    assert sum(w["weights"].values()) == 2 and w["sum_w2"] == 1.0 and w["n_eff"] == 4.0
    # nothing shared: P x K sessions; everything shared: K sessions
    assert ft.twin_session_weights([[1, 2, 3], [4, 5, 6], [7, 8, 9]])["n_eff"] == pytest.approx(9)
    assert ft.twin_session_weights([[1, 2, 3]] * 5)["n_eff"] == pytest.approx(3)
    assert ft.twin_session_weights([])["n_eff"] == 0.0
    # with P = 2 and N_eff = 4 the SE grows by sqrt(1 + 2/4)
    assert math.sqrt(1 + w["signals"] / w["n_eff"]) == pytest.approx(math.sqrt(1.5))


def test_adjusted_t_carries_the_shared_twin_sessions(world):
    r, table = world["result"], world["table"]
    adj = r["primary"]["twin_adjustment"]
    pairs = [x for x in r["ledger"] if x["d"] is not None]
    assert adj["pairs_P"] == len(pairs) == r["counts"]["pairs_in_statistic"]
    assert all(1 <= x["twins_filled"] <= x["twin_candidates"] for x in pairs)
    assert 0 < adj["N_eff"] < sum(x["twins_filled"] for x in pairs)                    # shared sessions: fewer than the twins
    assert adj["N_eff"] <= len(table.dates)
    assert adj["se_inflation"] == pytest.approx(math.sqrt(1 + adj["pairs_P"] / adj["N_eff"])) and adj["se_inflation"] > 1
    for part in ("primary", "stress"):
        assert r[part]["t_adjusted"] == pytest.approx(r[part]["t_unadjusted"] / adj["se_inflation"])
        assert r[part]["t_adjusted"] == pytest.approx(r[part]["mean_d"] / (r[part]["se_block_bootstrap"] * adj["se_inflation"]))
    assert set(r["conditions"]) == {"t_adjusted_at_least_3", "mean_net_r_positive", "mean_net_r_above_baseline"}


def test_block_bootstrap_and_verdict_inputs(world):
    r = world["result"]
    boot = ft.block_bootstrap_t([0.5] * 40, list(range(20)) * 2, 20, 2000, 7)
    assert boot["mean"] == 0.5 and boot["se"] == pytest.approx(0, abs=1e-12) and boot["t"] is None
    rng = np.random.default_rng(5)
    values, blocks = rng.normal(0.3, 1.0, 400), np.repeat(np.arange(40), 10)
    a, b = (ft.block_bootstrap_t(values, blocks, 40, 5000, ft.PARAMS.seed) for _ in range(2))
    assert a == b and a["se"] == pytest.approx(1.0 / math.sqrt(400), rel=0.25)        # seeded and about sigma / sqrt(n)
    assert ft.block_bootstrap_t([1.0], [0], 1, 100, 1)["t"] is None
    evaluated = int((world["table"].session_ok & (world["table"].prior_ok >= ft.PARAMS.eval_warmup)).sum())
    assert r["primary"]["bootstrap"]["blocks"] == math.ceil(evaluated / ft.PARAMS.block_sessions)
    assert set(r["cost_fragility"]) == {"sharpe_at_4_12", "sharpe_at_6_12", "drop_share", "label"}
    assert r["stress"]["mean_net_r"] < r["primary"]["mean_net_r"]


def test_g2_risk_unit_keeps_r_stable(world):
    r, table = world["result"], world["table"]
    assert r["primary"]["sd_net_r"] < 5 and r["twin_trades"]["sd_net_r"] < 5
    used = table.r_ticks[table.session_ok]
    assert used.min() >= ft.PARAMS.r_floor_ticks and len(used) > 250


def test_neighbours_are_report_only(world):
    prep, table = world["prep"], world["table"]
    out = ft.run_neighbours(prep, eia_rows(prep))
    assert set(out) == set(ft.NEIGHBOURS) and all(v["label"].startswith("report only") for v in out.values())
    again = ft.run_discovery(prep, table)
    assert again["verdict"] == world["result"]["verdict"] and again["primary"]["t_adjusted"] == world["result"]["primary"]["t_adjusted"]
    assert all({"t_adjusted", "t_unadjusted"} <= set(v) for v in out.values())


# --- stage 0 ----------------------------------------------------------------------------------------------------------

def test_gate_lines():
    assert ft.gate_verdict(0.20) == "RUN" and ft.gate_verdict(0.20 + 1e-9) == "OWNER_DECIDES"
    assert ft.gate_verdict(0.25) == "OWNER_DECIDES" and ft.gate_verdict(0.25 + 1e-9) == "WITHDRAW"
    assert ft.gate_delta(1000, 3000) == pytest.approx(4.2 * math.sqrt(1 / 800 + 1 / 3000))
    assert ft.gate_verdict(ft.gate_delta(1000, 3000)) == "RUN"
    assert ft.gate_verdict(ft.gate_delta(547, 5 * 547)) == "OWNER_DECIDES"            # the repair pass's own expectation
    assert ft.gate_verdict(ft.gate_delta(300, 600)) == "WITHDRAW"
    assert ft.gate_verdict(ft.gate_delta(0, 100)) == "WITHDRAW" and ft.gate_verdict(ft.gate_delta(100, 0)) == "WITHDRAW"
    assert 4.2 ** 2 / 0.2 ** 2 == pytest.approx(441)
    assert ft.thinned_twin_count({(1, 0), (1, 10), (1, 24), (2, 0), (2, 23)}, SLOTS, 120) == 3


def test_stage0_cannot_reach_the_simulator(world, monkeypatch):
    blind_prep, blind_table = build(world["minute"], with_minutes=False)
    assert blind_prep.minutes == {} and blind_prep.has_minutes is False
    with pytest.raises(ft.OutcomeBlindViolation):
        ft.run_discovery(blind_prep, blind_table)
    reached = []
    for name in ("simulate_trade", "simulate_baseline", "run_discovery", "run_neighbours"):
        monkeypatch.setattr(ft, name, lambda *a, _n=name, **k: reached.append(_n))
    s0 = ft.stage0(blind_table, roll_bounds=None)
    assert reached == [] and s0 == ft.stage0(world["table"], roll_bounds=None)
    monkeypatch.undo()
    with ft.outcome_blind():
        with pytest.raises(ft.OutcomeBlindViolation):
            ft.simulate_trade(mins((600, 1000, 1000, 1000, 1000)), 600, 1, 1000, 50)
        with pytest.raises(ft.OutcomeBlindViolation):
            ft.simulate_baseline(mins((600, 1000, 1000, 1000, 1000)), 600, 1)
        with pytest.raises(ft.OutcomeBlindViolation):
            ft.run_discovery(world["prep"], world["table"])
    assert ft.simulate_trade(mins((600, 1000, 1000, 1000, 1000)), 600, 1, 1000, 50)["filled"]      # unlocked again
    # the stage-0 script never names the simulator, and no table field holds a price after its own bar
    names = {n.attr if isinstance(n, ast.Attribute) else getattr(n, "id", None)
             for n in ast.walk(ast.parse((ROOT / "scripts/research/flowtrend_cl_stage0.py").read_text()))}
    assert not names & {"simulate_trade", "simulate_baseline", "run_discovery", "run_neighbours"}
    assert "lock_simulator" in names


def test_stage0_counts_and_three_outcomes(world, monkeypatch):
    table = world["table"]
    s0 = ft.stage0(table, roll_bounds=None)
    n = len(ft.tested_signals(table))
    assert s0["signals"]["n"] == n == world["result"]["counts"]["tested_signals"]
    assert sum(s0["signals"]["by_year"].values()) == sum(s0["signals"]["by_side"].values()) == sum(s0["signals"]["by_slot"].values()) == n
    by_hand = ft.twin_session_weights([table.twins[key] for key in ft.tested_signals(table)])
    assert by_hand["signals"] == n and sum(by_hand["weights"].values()) == pytest.approx(n)
    assert s0["twins"]["N_tw"] == s0["gate"]["N_tw"] == pytest.approx(n * n / by_hand["sum_w2"], abs=1e-6)
    assert s0["twins"]["N_tw"] <= len(by_hand["weights"]) <= s0["twins"]["candidates_total"]   # at most the sessions used
    assert s0["twins"]["thinned_distinct_bars_report_only"] <= s0["twins"]["distinct_bars"] <= s0["twins"]["candidates_total"]
    assert s0["gate"]["delta50_R"] == pytest.approx(ft.gate_delta(n, s0["twins"]["N_tw"]), abs=1e-6)
    assert s0["gate"]["verdict"] == ft.gate_verdict(ft.gate_delta(n, s0["twins"]["N_tw"])) == "WITHDRAW"   # 63 signals: starved
    assert s0["eia_rule"]["otherwise_eligible_bars_removed"] > 0 and s0["rolls"]["count"] == len(world["prep"].rolls)
    assert s0["sessions"]["evaluated_sessions"] == s0["sessions"]["eligible_sessions"] - ft.PARAMS.eval_warmup
    assert "ledger" not in s0 and "net_r" not in json.dumps(ft.jsonable(s0))
    stopped = ft.stage0(table)                                                          # 15 rolls is outside 110..150
    assert stopped["gate"]["verdict"] == "STOP_ROLL_COUNT_OUT_OF_RANGE" and "signals" not in stopped
    for delta, verdict in ((0.19, "RUN"), (0.22, "OWNER_DECIDES"), (0.30, "WITHDRAW")):
        monkeypatch.setattr(ft, "gate_delta", lambda n, n_tw, _d=delta: _d)
        assert ft.stage0(table, roll_bounds=None)["gate"]["verdict"] == verdict


# --- scripts: synthetic paths and refusals ----------------------------------------------------------------------------

def registration(digest="abc"):
    return {"event_type": "experiment_registration", "strategy_id": ft.ID, "spec_sha256": digest}


def decision(name, **payload):
    return {"event_type": "research_decision", "name": name, "payload": payload}


def test_stage0_and_run_scripts_on_synthetic_bars(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ft, "_SIM_LOCKED", False)
    stage0, run = script("flowtrend_cl_stage0"), script("flowtrend_cl_run")
    assert run.main(["--synthetic", "--out", str(tmp_path / "run"), "--seed", "2", "--sessions", "260"]) == 0
    result = json.loads((tmp_path / "run/RESULT.json").read_text())
    assert result["synthetic"] is True and result["verdict"] == "NOT_ESTABLISHED" and set(result["neighbours_report_only"]) == set(ft.NEIGHBOURS)
    printed = capsys.readouterr().out
    assert (tmp_path / "run/ledger.csv").exists() and printed.startswith("Fills: ")
    assert "t adjusted" in printed and "fill kind (report only)" in printed and "deflated Sharpe (report only) at 5" in printed
    saved = result["from_saved_ledger_report_only"]
    assert saved["label"].startswith("report only") and set(saved["deflated_sharpe"]) == {"1", "5"}
    assert sum(v["filled"] for v in saved["by_fill_kind"].values()) == result["counts"]["filled"]
    assert set(saved["by_fill_kind"]) <= {"AT_OPEN", "THROUGH"} and result["counts"]["fill_kinds"] == {k: v["filled"] for k, v in saved["by_fill_kind"].items()}
    for module in (stage0, run):
        with pytest.raises(SystemExit, match="outside the repository"):
            module.main(["--synthetic", "--out", str(ROOT / "reports/research/flowtrend_cl/x")])
        with pytest.raises(SystemExit, match="--out"):
            module.main(["--synthetic"])
    assert stage0.main(["--synthetic", "--out", str(tmp_path / "s0"), "--sessions", "260"]) == 0
    saved = json.loads((tmp_path / "s0/STAGE0_SYNTHETIC.json").read_text())
    assert saved["synthetic"] is True and saved["gate"]["verdict"] in ("RUN", "OWNER_DECIDES", "WITHDRAW")
    with pytest.raises(ft.OutcomeBlindViolation):                                       # the stage-0 process stays locked
        ft.simulate_trade(mins((600, 1000, 1000, 1000, 1000)), 600, 1, 1000, 50)


def test_real_paths_refuse_without_registration_pins_or_stage0(tmp_path, monkeypatch):
    import src.research.experiment_registry as registry
    monkeypatch.setattr(ft, "_SIM_LOCKED", False)
    stage0, run = script("flowtrend_cl_stage0"), script("flowtrend_cl_run")
    opened = []
    monkeypatch.setattr(ft, "load_raw", lambda *a, **k: opened.append(a) or (_ for _ in ()).throw(AssertionError("bars opened")))
    # 1. no frozen spec, or a spec whose pins do not match
    monkeypatch.setattr(ft, "verify_pins", lambda root: (_ for _ in ()).throw(SystemExit("refused: pins")))
    for module in (stage0, run):
        with pytest.raises(SystemExit, match="refused: pins"):
            module.real()
    # 2. pins fine, not registered (or registered against another spec hash)
    monkeypatch.setattr(ft, "verify_pins", lambda root: ({"calendar": {"sha256": "c"}}, "abc"))
    for rows in ([], [registration("other")]):
        monkeypatch.setattr(registry, "read_registry", lambda rows=rows: rows)
        for module in (stage0, run):
            with pytest.raises(SystemExit, match="not registered"):
                module.real()
    # 3. registered: the run still needs a recorded stage-0 result that permits it
    for extra, message in (([], "no recorded stage-0 result"),
                           ([decision(ft.STAGE0_EVENT, verdict="WITHDRAW")], "not permitted"),
                           ([decision(ft.STAGE0_EVENT, verdict="STOP_ROLL_COUNT_OUT_OF_RANGE")], "not permitted"),
                           ([decision(ft.STAGE0_EVENT, verdict="OWNER_DECIDES")], "not permitted")):
        monkeypatch.setattr(registry, "read_registry", lambda rows=[registration(), *extra]: rows)
        with pytest.raises(SystemExit, match=message):
            run.real()
    assert ft.run_permitted([decision(ft.STAGE0_EVENT, verdict="RUN")])["payload"]["verdict"] == "RUN"
    assert ft.run_permitted([decision(ft.STAGE0_EVENT, verdict="OWNER_DECIDES"), decision(ft.STAGE0_OWNER_GO)])
    # 4. stage 0 is recorded once, and raw files must match their receipts
    monkeypatch.setattr(registry, "read_registry", lambda: [registration(), decision(ft.STAGE0_EVENT, verdict="RUN")])
    with pytest.raises(SystemExit, match="already recorded"):
        stage0.real()
    monkeypatch.setattr(registry, "read_registry", lambda: [registration()])
    with pytest.raises(SystemExit, match="do not match the acquisition receipts"):
        stage0.real()
    assert opened == []


def test_hash_pins_and_the_purchase_approval_line(tmp_path):
    files = {"src/research/flowtrend_cl.py": "engine\n", ft.FETCH_REL: "a = 1\nPURCHASE_APPROVAL = None\nb = 2\n"}
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    (tmp_path / ft.CALENDAR_REL).parent.mkdir(parents=True)
    (tmp_path / ft.CALENDAR_REL).write_text("{}\n")
    with pytest.raises(SystemExit, match="not frozen"):
        ft.verify_pins(tmp_path)
    spec = {"code_sha256": {"src/research/flowtrend_cl.py": ft.sha(tmp_path / "src/research/flowtrend_cl.py"),
                            ft.FETCH_REL: ft.approval_normalised_sha(tmp_path / ft.FETCH_REL)},
            "calendar": {"sha256": ft.sha(tmp_path / ft.CALENDAR_REL)}}
    spec_path = tmp_path / ft.SPEC_REL
    spec_path.parent.mkdir(parents=True)
    spec_path.write_text(json.dumps(spec))
    spec_path.with_suffix(".sha256").write_text(f"{ft.sha(spec_path)}  SPEC_v1.json\n")
    assert ft.verify_pins(tmp_path)[1] == ft.sha(spec_path)
    fetch = tmp_path / ft.FETCH_REL
    fetch.write_text("a = 1\nPURCHASE_APPROVAL = \"Owner 2026-12-09: 'approve the purchase'\"\nb = 2\n")
    assert ft.verify_pins(tmp_path)[1] == ft.sha(spec_path)                              # the approval line alone may change
    fetch.write_text("a = 1\nPURCHASE_APPROVAL = None\nb = 3\n")
    with pytest.raises(SystemExit, match="flowtrend_cl_fetch.py differs"):
        ft.verify_pins(tmp_path)
    fetch.write_text("a = 1\nPURCHASE_APPROVAL = None\nPURCHASE_APPROVAL = 'x'\nb = 2\n")
    with pytest.raises(SystemExit, match="exactly one line"):
        ft.verify_pins(tmp_path)
    fetch.write_text(files[ft.FETCH_REL])
    (tmp_path / ft.CALENDAR_REL).write_text("{\"rows\": []}\n")
    with pytest.raises(SystemExit, match="calendar differs"):
        ft.verify_pins(tmp_path)
    (tmp_path / ft.CALENDAR_REL).write_text("{}\n")
    (tmp_path / "src/research/flowtrend_cl.py").write_text("engine changed\n")
    with pytest.raises(SystemExit, match="flowtrend_cl.py differs"):
        ft.verify_pins(tmp_path)
    (tmp_path / "src/research/flowtrend_cl.py").write_text("engine\n")
    spec_path.write_text(json.dumps({**spec, "x": 1}))
    with pytest.raises(SystemExit, match="SPEC_v1.sha256"):
        ft.verify_pins(tmp_path)


def test_fetch_refuses_before_any_network_call(monkeypatch):
    fetch = script("flowtrend_cl_fetch")
    calls = []
    boom = lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError("network call"))
    monkeypatch.setattr(fetch.requests, "get", boom)
    monkeypatch.setattr(fetch.requests, "post", boom)
    monkeypatch.setattr(fetch, "key", lambda: "k")
    assert fetch.PURCHASE_APPROVAL is None and fetch.LIMIT_USD == 26.50
    assert fetch.CHUNKS[0] == ("2010-06-06", "2011-01-01") and fetch.CHUNKS[-1] == ("2021-01-01", "2021-06-30T21:00:00Z")
    assert len(fetch.CHUNKS) == 12 and all(a[1] == b[0] for a, b in zip(fetch.CHUNKS, fetch.CHUNKS[1:]))
    assert (fetch.SYMBOLS, fetch.SCHEMA, fetch.STYPE, fetch.DATASET) == ("CL.v.0,CL.v.1", "ohlcv-1m", "continuous", "GLBX.MDP3")
    fetch.check_window()
    acquisition = {"event_type": "dataset_acquisition_registration", "name": ft.ACQUISITION, "event_id": "e", "payload": {"spec_sha256": "abc"}}
    with pytest.raises(SystemExit, match="not approved"):                               # the file's own line is None
        fetch.fetch(rows=[registration(), acquisition])
    monkeypatch.setattr(fetch, "PURCHASE_APPROVAL", "Owner: approve")                   # the constant alone is not enough
    with pytest.raises(SystemExit, match="not approved"):
        fetch.fetch(rows=[registration(), acquisition])
    monkeypatch.setattr(fetch, "read_approval", lambda: "Owner: approve")
    monkeypatch.setattr(ft, "verify_pins", lambda root: ({}, "abc"))
    with pytest.raises(SystemExit, match="not registered"):
        fetch.fetch(rows=[acquisition])
    with pytest.raises(SystemExit, match="acquisition row"):
        fetch.fetch(rows=[registration()])
    with pytest.raises(SystemExit, match="acquisition row"):
        fetch.fetch(rows=[registration(), {**acquisition, "payload": {"spec_sha256": "other"}}])
    assert calls == []
    monkeypatch.setattr(fetch, "quote", lambda k: {"total_usd": 26.51, "rows": []})
    with pytest.raises(SystemExit, match="above the limit"):
        fetch.fetch(rows=[registration(), acquisition])
    assert calls == []
    monkeypatch.setattr(fetch, "CHUNKS", fetch.CHUNKS[:-1] + [("2021-01-01", "2021-07-01")])
    with pytest.raises(SystemExit, match="frozen window"):
        fetch.fetch(rows=[registration(), acquisition])


def test_purchase_approval_must_be_a_plain_string_literal(tmp_path):
    fetch = script("flowtrend_cl_fetch")
    path = tmp_path / "fetch.py"

    def approval(line: str) -> str:
        path.write_text(f"a = 1\n{line}\nb = 2\n")
        return fetch.read_approval(path)

    assert approval("PURCHASE_APPROVAL = \"Owner 2026-12-09: 'approve the CL purchase'\"") == "Owner 2026-12-09: 'approve the CL purchase'"
    assert approval("PURCHASE_APPROVAL = 'ok'  # recorded by the main session") == "ok"
    for line in ("PURCHASE_APPROVAL = None", "PURCHASE_APPROVAL = ''", "PURCHASE_APPROVAL = '   '", "PURCHASE_APPROVAL = 1",
                 "PURCHASE_APPROVAL = ['yes']"):
        with pytest.raises(SystemExit, match="not a non-empty string"):
            approval(line)
    for line in ("PURCHASE_APPROVAL = __import__('os').getcwd()", "PURCHASE_APPROVAL = 'a' + 'b'", "PURCHASE_APPROVAL = f'{1}'",
                 "PURCHASE_APPROVAL = 'x'; import os", "PURCHASE_APPROVAL = str(1)", "PURCHASE_APPROVAL = "):
        with pytest.raises(SystemExit, match="not a plain string literal"):
            approval(line)
    path.write_text("PURCHASE_APPROVAL = 'a'\nPURCHASE_APPROVAL = 'b'\n")
    with pytest.raises(SystemExit, match="exactly one line"):
        fetch.read_approval(path)
    with pytest.raises(SystemExit, match="not approved"):                               # the shipped file: None
        fetch.read_approval()


class FakeResponse:
    def __init__(self, status_code=200, headers=None, body=(b"ts_event,open\n", b"row\n")):
        self.status_code, self.headers, self.body, self.read = status_code, headers or {}, body, False

    def iter_content(self, size):
        self.read = True
        yield from self.body


def test_download_keeps_only_complete_unwarned_chunks(tmp_path, monkeypatch):
    import hashlib
    fetch = script("flowtrend_cl_fetch")
    monkeypatch.setattr(fetch.requests, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network call")))
    sent, answer = [], {}
    monkeypatch.setattr(fetch.requests, "post", lambda url, **kwargs: sent.append((url, kwargs)) or answer["r"])
    target = tmp_path / "ohlcv-1m_2010-06-06_2011-01-01.csv"
    for response in (FakeResponse(206), FakeResponse(200, {"x-warning": "['Warning: partial data']"}), FakeResponse(500),
                     FakeResponse(206, {"x-warning": "w"})):
        answer["r"] = response
        with pytest.raises(SystemExit, match="nothing was kept"):
            fetch.download_chunk("k", "2010-06-06", "2011-01-01", target)
        assert response.read is False and list(tmp_path.iterdir()) == []                # not a byte written
    answer["r"] = FakeResponse(200)
    got = fetch.download_chunk("k", "2010-06-06", "2011-01-01", target)
    assert target.read_bytes() == b"ts_event,open\nrow\n" and list(tmp_path.iterdir()) == [target]
    assert got == {"bytes": 18, "sha256": hashlib.sha256(target.read_bytes()).hexdigest(), "http_status": 200}
    url, kwargs = sent[-1]
    assert url.endswith("/timeseries.get_range") and kwargs["data"]["compression"] == "none"
    assert kwargs["data"] | {"start": "", "end": ""} == {"dataset": "GLBX.MDP3", "symbols": "CL.v.0,CL.v.1", "schema": "ohlcv-1m",
                                                        "start": "", "end": "", "stype_in": "continuous", "encoding": "csv",
                                                        "compression": "none", "pretty_px": "true", "pretty_ts": "true",
                                                        "map_symbols": "true"}


def test_saved_ledger_report(tmp_path):
    run = script("flowtrend_cl_run")
    path = tmp_path / "ledger.csv"
    path.write_text("trade_date,filled,fill_kind,net_r,d\n"
                    "2015-01-05,True,AT_OPEN,1.0,0.5\n2015-01-06,True,AT_OPEN,-1.0,\n2015-01-07,True,THROUGH,2.0,1.0\n"
                    "2015-01-08,True,THROUGH,-0.5,-1.5\n2015-01-09,True,THROUGH,0.0,0.5\n2015-01-12,False,,,\n")
    out = run.ledger_report(path)
    assert out["by_fill_kind"] == {"AT_OPEN": {"filled": 2, "mean_net_r": 0.0, "mean_d": 0.5},
                                   "THROUGH": {"filled": 3, "mean_net_r": 0.5, "mean_d": 0.0}}
    one, five = out["deflated_sharpe"]["1"], out["deflated_sharpe"]["5"]
    assert (one["n_trials"], five["n_trials"], one["observations"]) == (1, 5, 5)
    assert one["expected_max_sr_from_noise"] == 0 and five["expected_max_sr_from_noise"] > 0
    assert one["deflated_sharpe_ratio"] == one["psr_vs_zero"] > five["deflated_sharpe_ratio"]   # more configurations, lower DSR
    path.write_text("trade_date,filled,fill_kind,net_r,d\n2015-01-05,True,AT_OPEN,1.0,0.5\n")
    thin = run.ledger_report(path)["deflated_sharpe"]
    assert thin["1"]["deflated_sharpe_ratio"] is None and "at least 3 observations" in thin["1"]["reason"]


def test_freeze_spec_content_and_frozen_pins():
    freeze = script("flowtrend_cl_freeze")
    spec = json.loads(json.dumps(freeze.build_spec()))
    assert spec["id"] == ft.ID and spec["sleeve"] == "B" and spec["n_trials"] == 1 and spec["broker_execution_enabled"] is False
    assert spec["params"]["seed"] == 20261208 and spec["params"]["resamples"] == 10_000 and spec["params"]["cost_ticks"] == 4.12
    assert spec["data"]["end_exclusive"] == "2021-06-30T21:00:00Z" and spec["data"]["symbols"] == "CL.v.0,CL.v.1"
    assert spec["stage0"]["gate"]["roll_bounds"] == [110, 150] and len(spec["open_points"]) >= 10
    assert set(spec["code_sha256"]) == set(freeze.CODE) and ft.FETCH_REL in spec["code_sha256"]
    eia = spec["eia_fallback"]
    assert eia["variant"] == "literal" and eia["rule"] == json.loads(json.dumps(ft.EIA_RULE)) and "not excluded" in eia["label"]
    assert eia["owner_words"] == "fallback EIA calendar (skipping Wednesday mornings and holiday-week Thursday mornings from 09:00–11:15 ET)"
    assert eia["alternative_not_frozen"]["holiday_week"]["skip_weekdays"] == [3, 4]
    exact = spec["power"]["calendar_exact"]
    literal, wide = exact["variants"]["literal"], exact["variants"]["wide"]
    assert exact["frozen_variant"] == "literal" and exact["decision_bars"] == exact["decision_dates_by_rule"] * 55 == 150_975
    assert (literal["decision_bars_removed"], wide["decision_bars_removed"]) == (17_550, 24_631)
    assert (literal["expected_signals"], literal["expected_trades_at_80pct_fill"]) == (536, 429)
    assert (wide["expected_signals"], wide["expected_trades_at_80pct_fill"]) == (507, 406)
    assert literal["holiday_week_thursdays_on_decision_dates"] == 82 and literal["holiday_week_fridays_on_decision_dates"] == 0
    assert "536 after the frozen (literal) EIA rule" in spec["power"]["expected"] and "SUPERSEDED" in spec["power"]["superseded"]
    assert spec["power"]["run_requirement"].startswith("RUN needs n >= 552 ") and "OWNER_DECIDES" in spec["power"]["run_requirement"]
    assert spec["power"]["gates_v3_G3"].startswith("Met only by stage 0")
    assert "ex-post exclusion" in spec["session_calendar"]["note"] and "t_adjusted" in spec["verdict"]["SUPPORTED_IN_DISCOVERY"]
    review = spec["red_team_review"]
    assert review["reviewed_spec_sha256"] == "fafe9fdb1b526a249d929d98bc03bd5873630f2930bd304f461c413e9340bf7d"
    assert review["verdict"] == "FIX-BEFORE-FREEZE" and "not re-reviewed" in review["status"]
    assert "unsent" in spec["data"]["purchase"]["licence"] and spec["data"]["purchase"]["approved"] is False
    payload = freeze.acquisition_payload("abc")
    assert payload["limit_usd"] == 26.50 and payload["end_exclusive"] == ft.DATA_END_EXCLUSIVE and "NOT approved" in payload["purchase"]
    assert "funded account" in payload["licence"] and "unsent" in payload["licence"] and "9.3" in payload["licence"]
    if (ROOT / ft.SPEC_REL).exists():                                                   # once frozen, nothing pinned may drift
        frozen, digest = ft.verify_pins(ROOT)
        assert frozen["id"] == ft.ID and digest == (ROOT / ft.SPEC_REL).with_suffix(".sha256").read_text().split()[0]
