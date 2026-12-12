"""WEDGE-VALIDATION-EXEC-v1 mirror: entry, skip, stop-first, gap, target trade-through, time and session exits."""
import pytest

from src.research.wedge_validation_exec import simulate


def bars(rows, session='s', start=600):
    return [{'session': session, 'minute': start + 5 * i, 'open': o, 'high': h, 'low': l, 'close': c} for i, (o, h, l, c) in enumerate(rows)]


def test_long_target_needs_trade_through_and_cost_is_charged():
    b = bars([(100, 100, 100, 100), (100, 101, 99.5, 100.5), (100.5, 104.0, 100, 103.5), (103.5, 104.25, 103, 104)])
    out = simulate(b, 0, 1, 98.0, 104.0)
    assert out['entry'] == 100.25 and out['reason'] == 'TARGET' and out['n'] == 3
    assert out['R'] == pytest.approx((104.0 - 100.25 - .225) / 2.25)


def test_stop_first_when_both_in_one_bar():
    b = bars([(100, 100, 100, 100), (100, 100, 100, 100), (100, 105, 97, 100)])
    out = simulate(b, 0, 1, 98.0, 103.0)
    assert out['reason'] == 'STOP' and out['exit'] == 97.75


def test_gap_through_stop_after_entry_fills_at_open():
    b = bars([(100, 100, 100, 100), (100, 100.5, 99.5, 100), (97, 97.5, 96, 97)])
    out = simulate(b, 0, 1, 98.0, 104.0)
    assert out['reason'] == 'STOP_GAP' and out['exit'] == 96.75


def test_skips():
    b = bars([(100, 100, 100, 100), (97.5, 98, 97, 97.5)])   # entry 97.75 is through the stop
    assert simulate(b, 0, 1, 98.0, 104.0)['reason'] == 'SKIP_GAP_STOP'
    b = bars([(100, 100, 100, 100), (104.5, 105, 104, 104.5)])
    assert simulate(b, 0, 1, 98.0, 104.0)['reason'] == 'SKIP_GAP_TARGET'
    b = bars([(100, 100, 100, 100)]) + bars([(100, 100, 100, 100)], session='t')
    assert simulate(b, 0, 1, 98.0, 104.0)['reason'] == 'SKIP_SESSION'


def test_time_and_session_exits_short():
    b = bars([(100, 100, 100, 100)] + [(100, 100.5, 99.5, 99.75)] * 14)
    out = simulate(b, 0, -1, 102.0, 95.0)
    assert out['reason'] == 'TIME' and out['n'] == 12 and out['exit'] == 100.0
    b = bars([(100, 100, 100, 100)] + [(100, 100.5, 99.5, 99.75)] * 3, start=955)
    out = simulate(b, 0, -1, 102.0, 95.0)
    assert out['reason'] == 'SESSION_END' and out['n'] == 3
