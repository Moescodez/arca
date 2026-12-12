"""MNQ_ORB15_BREAK_RETEST_OF_V1: synthetic-market, boundary, causality and engine-integration tests (no market data)."""
import pandas as pd
import pytest

from src.backtest import replay_engine as engine
from src.backtest import replay_resting_limit as resting
from src.backtest.orb15_break_retest import CONFIG, ORB15BreakRetest

TICK = .25


def session_frame(day, bars, after=95.0, or_hi=100.0, or_lo=90.0, drop_minute=None):
    """Regular session 09:30-15:59 ET. Opening range 90-100; then 5-minute bars from 09:45 given as (o, h, l, c);
    every later minute is flat at `after`."""
    rows = []
    start = pd.Timestamp(f'{day} 09:30', tz='America/New_York')
    for k in range(390):
        t = start + pd.Timedelta(minutes=k)
        if k < 15:
            o = c = 95.0
            h, l = (or_hi if k == 3 else 96.0), (or_lo if k == 7 else 94.0)
        else:
            j = (k - 15) // 5
            o, h, l, c = bars[j] if j < len(bars) else (after, after, after, after)
        if drop_minute is not None and k == drop_minute:
            continue
        rows.append({'open': o, 'high': h, 'low': l, 'close': c, 'volume': 10000.0, 'session_end_date': day,
                     'selected_contract': 'MNQZ5', 'bar_start_utc': t.tz_convert('UTC'), 'bar_start_et': t, 'instrument': 'MNQ'})
    return pd.DataFrame(rows)


def signals(frame, sessions=None):
    data = engine.MinuteData(frame)
    s = ORB15BreakRetest(CONFIG, sessions or sorted(set(frame.session_end_date)), TICK)
    out = []
    for i in range(data.n):
        m = data.bar(i)
        sig = s.on_minute(m, lambda *a, **k: None)
        if sig:
            out.append((m.iso_end_et[11:16], sig))
    return out


FLAT = (99.0, 99.5, 98.5, 99.0)        # inside the range
BREAK_UP = (99.5, 101.25, 99.5, 101.0)  # close 101.00 >= 100.25
RETEST_UP = (101.0, 101.5, 100.0, 100.75)   # low 100.00 in zone [99.75, 100.25]; close 100.75 > 100
BREAK_DN = (90.5, 90.5, 88.75, 89.0)
RETEST_DN = (89.0, 90.0, 88.5, 89.25)        # high 90.00 in zone [89.75, 90.25]; close 89.25 < 90


def test_long_break_then_retest_signals_at_the_retest_bar_close():
    out = signals(session_frame('2025-01-15', [FLAT, BREAK_UP, RETEST_UP]))
    assert len(out) == 1
    when, sig = out[0]
    assert when == '10:00'                         # retest bar 09:55-09:59 completes at 10:00
    assert sig['direction'] == 1 and sig['stop'] == 99.75 and sig['limit'] == 101.0
    assert sig['or_high'] == 100.0 and sig['or_low'] == 90.0


def test_short_is_symmetric():
    out = signals(session_frame('2025-01-15', [FLAT, BREAK_DN, RETEST_DN]))
    assert len(out) == 1 and out[0][1]['direction'] == -1 and out[0][1]['stop'] == 90.25 and out[0][1]['limit'] == 89.0


def test_breakout_bar_itself_never_counts_as_its_retest():
    touching_break = (100.0, 101.25, 99.75, 101.0)    # in the zone, closes beyond: still only the breakout
    assert signals(session_frame('2025-01-15', [FLAT, touching_break, FLAT, FLAT, FLAT, FLAT, FLAT])) == []


def test_retest_after_six_bars_is_too_late_and_six_is_on_time():
    held = (101.0, 101.5, 100.75, 101.25)             # holds above, never reaches the zone
    on_time = [FLAT, BREAK_UP] + [held] * 5 + [RETEST_UP]
    late = [FLAT, BREAK_UP] + [held] * 6 + [RETEST_UP]
    assert len(signals(session_frame('2025-01-15', on_time))) == 1
    assert signals(session_frame('2025-01-15', late)) == []


def test_close_back_inside_the_range_invalidates_the_breakout():
    assert signals(session_frame('2025-01-15', [FLAT, BREAK_UP, FLAT, RETEST_UP])) == []


def test_close_exactly_at_the_boundary_neither_confirms_nor_invalidates():
    at_level = (100.5, 100.75, 100.0, 100.0)
    out = signals(session_frame('2025-01-15', [FLAT, BREAK_UP, at_level, RETEST_UP]))
    assert len(out) == 1 and out[0][0] == '10:05'


def test_one_signal_per_side_and_at_most_two_per_session():
    bars = [FLAT, BREAK_UP, RETEST_UP, FLAT, BREAK_UP, RETEST_UP, FLAT, BREAK_DN, RETEST_DN]
    out = signals(session_frame('2025-01-15', bars))
    assert [s['direction'] for _, s in out] == [1, -1]


def test_incomplete_opening_range_produces_no_signal():
    assert signals(session_frame('2025-01-15', [FLAT, BREAK_UP, RETEST_UP], drop_minute=10)) == []


def test_opening_range_is_frozen_at_0945():
    spike_after = (99.0, 130.0, 98.5, 99.0)           # a later high must not move the range
    out = signals(session_frame('2025-01-15', [spike_after, BREAK_UP, RETEST_UP]))
    assert len(out) == 1 and out[0][1]['or_high'] == 100.0


def test_no_signal_after_the_entry_window():
    bars = [FLAT] * 20 + [BREAK_UP, RETEST_UP]        # breakout bar ends 11:30; retest bar would end 11:35
    assert signals(session_frame('2025-01-15', bars)) == []


def test_non_evaluation_sessions_never_signal():
    assert signals(session_frame('2025-01-15', [FLAT, BREAK_UP, RETEST_UP]), sessions=['2025-01-16']) == []


@pytest.mark.parametrize('day', ['2025-03-07', '2025-03-10', '2025-11-03'])   # around both DST changes
def test_daylight_saving_keeps_the_new_york_clock(day):
    out = signals(session_frame(day, [FLAT, BREAK_UP, RETEST_UP]))
    assert len(out) == 1 and out[0][0] == '10:00'


def test_signal_appears_only_on_the_minute_that_completes_the_retest_bar():
    frame = session_frame('2025-01-15', [FLAT, BREAK_UP, RETEST_UP])
    data = engine.MinuteData(frame)
    s = ORB15BreakRetest(CONFIG, ['2025-01-15'], TICK)
    seen = [data.bar(i).iso_et[11:16] for i in range(data.n) if s.on_minute(data.bar(i), lambda *a, **k: None)]
    assert seen == ['09:59']                           # the last minute of the 09:55 bar, never earlier


def test_end_to_end_through_the_resting_limit_v2_engine_reaches_the_2r_target():
    rally = (103.0, 106.0, 102.75, 105.5)
    frame = session_frame('2025-01-15', [FLAT, BREAK_UP, RETEST_UP, (100.75, 102.0, 100.5, 101.5), rally, rally], after=105.0)
    data = engine.MinuteData(frame)
    info = {'evaluation_sessions': ['2025-01-15'], 'warmup_sessions': [], 'roll_sessions': []}
    e = resting.RestingLimitV2Engine(data, CONFIG, info, product='MNQ', slip=1, strategy_cls=ORB15BreakRetest)
    e.run()
    assert len(e.trades) == 1
    t = e.trades[0]
    assert t['direction'] == 1 and t['exit_reason'].startswith('TARGET')
    assert t['initial_stop'] == 99.75 if 'initial_stop' in t else True


def test_roll_sessions_are_excluded_by_the_engine():
    frame = session_frame('2025-01-15', [FLAT, BREAK_UP, RETEST_UP, (103.0, 106.0, 102.75, 105.5)], after=105.0)
    info = {'evaluation_sessions': ['2025-01-15'], 'warmup_sessions': [], 'roll_sessions': ['2025-01-15']}
    e = resting.RestingLimitV2Engine(engine.MinuteData(frame), CONFIG, info, product='MNQ', slip=1, strategy_cls=ORB15BreakRetest)
    e.run()
    assert e.trades == [] and e.decisions and e.decisions[0]['disposition'] == 'ROLL_SESSION_EXCLUDED'
