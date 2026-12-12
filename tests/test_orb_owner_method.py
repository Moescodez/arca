"""ORB_OWNER_METHOD_V1, CAUSAL_CONTEXT_V1 and STRUCTURAL_EXIT_V1: synthetic, causality and end-to-end tests (no market data)."""
import numpy as np
import pandas as pd
import pytest

from src.backtest import evaluation_modes as modes
from src.backtest import replay_engine as engine
from src.backtest.causal_context import CausalContext
from src.backtest.orb_owner_method import ORBOwnerMethod, OrderFlowUnavailable
from src.backtest.structural_exit_engine import StructuralFundedEngine, StructuralMarketEdgeEngine
from tests.test_orb15_break_retest import BREAK_UP, FLAT, RETEST_UP, session_frame

BASE = {'id': 'TEST_ORB_OWNER', 'family': 'ORB_OWNER', 'tf': 5, 'exit': 'STRUCTURAL'}
CALM = (95.0, 95.0, 95.0, 95.0)


def prior_day(day, spike=110.0):
    return session_frame(day, [CALM] * 27 + [(95.0, spike, 95.0, 95.0)], after=95.0, or_hi=96.0, or_lo=94.0)


def two_days(rally_to=111.0, spike=110.0, with_prior=True):
    tail = [(100.75, 102.0, 100.5, 101.5), (101.5, rally_to, 101.25, rally_to - .5)]
    d2 = session_frame('2025-01-15', [FLAT, BREAK_UP, RETEST_UP] + tail, after=rally_to - .5)
    return pd.concat([prior_day('2025-01-14', spike), d2], ignore_index=True) if with_prior else d2


def run_strategy(frame, cfg, sessions=('2025-01-15',)):
    data = engine.MinuteData(frame)
    s = ORBOwnerMethod({**BASE, **cfg}, list(sessions))
    out = []
    for i in range(data.n):
        sig = s.on_minute(data.bar(i), lambda *a, **k: None)
        if sig:
            out.append(sig)
    return s, out


def test_structural_target_is_the_nearest_known_level_beyond_the_limit():
    s, out = run_strategy(two_days(), {})
    assert len(out) == 1
    sig = out[0]
    assert sig['signal_time'].endswith('10:00:00-05:00')
    assert sig['limit'] == 101.0 and sig['stop'] == 99.75 and sig['target_price'] == 110.0
    assert sig['initial_rr'] == pytest.approx(9 / 1.25)
    assert sig['prev_session']['high'] == 110.0 and sig['retest_touches'] == 1


def test_unattractive_reward_is_no_trade_and_farther_targets_are_not_searched():
    s, out = run_strategy(two_days(), {'min_rr': 8.0})
    assert out == [] and s.no_trades[0]['result'] == 'NO_TRADE_RR'


def test_no_structural_target_means_no_trade():
    s, out = run_strategy(two_days(with_prior=False), {})
    assert out == [] and s.no_trades[0]['result'] == 'NO_TRADE_NO_TARGET'


def test_relative_volume_fails_closed_without_a_20_session_baseline():
    s, out = run_strategy(two_days(), {'rvol_min': 1.5})
    assert out == []


def test_order_flow_variant_is_not_testable_without_aggressor_data():
    with pytest.raises(OrderFlowUnavailable):
        ORBOwnerMethod({**BASE, 'confirmation': 'order_flow'}, ['2025-01-15'])


def test_unknown_filter_is_rejected():
    with pytest.raises(ValueError):
        ORBOwnerMethod({**BASE, 'filters': ['magic']}, ['2025-01-15'])


def test_filters_fail_closed_on_unknown_context():
    # 200-bar EMA exists from the first bar in this recursion, but daily EMA needs a completed prior session in the window
    s, out = run_strategy(two_days(with_prior=True), {'filters': ['hourly_trend']})
    assert out == [] and s.no_trades[0]['result'] == 'FILTERED'


def test_clean_retest_only_rejects_a_second_touch():
    touch_at_level = (100.5, 100.75, 100.0, 100.0)          # touches, closes exactly at the level: alive, 1 touch
    d2 = session_frame('2025-01-15', [FLAT, BREAK_UP, touch_at_level, RETEST_UP, (101.5, 111, 101.25, 110.5)], after=110.5)
    frame = pd.concat([prior_day('2025-01-14'), d2], ignore_index=True)
    _, loose = run_strategy(frame, {})
    _, clean = run_strategy(frame, {'clean_retest_only': True})
    assert len(loose) == 1 and loose[0]['retest_touches'] == 2 and clean == []


@pytest.mark.parametrize('cls', [StructuralMarketEdgeEngine, StructuralFundedEngine])
def test_end_to_end_exits_at_the_structural_target(cls):
    data = engine.MinuteData(two_days())
    info = {'evaluation_sessions': ['2025-01-15'], 'warmup_sessions': ['2025-01-14'], 'roll_sessions': []}
    e = cls(data, BASE, info, strategy_cls=ORBOwnerMethod).run()
    assert len(e.trades) == 1
    t = e.trades[0]
    assert t['exit_reason'] == 'TARGET_STRUCTURAL' and t['exit'] == 110.0 and t['initial_stop'] == 99.75
    assert (t['quantity'] == 1) == (cls is StructuralMarketEdgeEngine)


def test_modes_share_signals_for_the_owner_method():
    data = engine.MinuteData(two_days())
    info = {'evaluation_sessions': ['2025-01-15'], 'warmup_sessions': ['2025-01-14'], 'roll_sessions': []}
    out = modes.evaluate_both(data, BASE, info, strategy_cls=ORBOwnerMethod, funded_cls=StructuralFundedEngine, edge_cls=StructuralMarketEdgeEngine)
    assert out['signals'] == 1


def random_walk(n_sessions=24, seed=7):
    rng = np.random.default_rng(seed)
    frames, px = [], 100.0
    for day in pd.bdate_range('2025-02-03', periods=n_sessions):
        start = pd.Timestamp(f'{day.date()} 09:30', tz='America/New_York')
        rows = []
        for k in range(390):
            o = px
            px = round((px + rng.normal(0, .5)) * 4) / 4
            h, l = max(o, px) + .25 * rng.integers(0, 3), min(o, px) - .25 * rng.integers(0, 3)
            t = start + pd.Timedelta(minutes=k)
            rows.append({'open': o, 'high': h, 'low': l, 'close': px, 'volume': float(rng.integers(50, 500)), 'session_end_date': str(day.date()),
                         'selected_contract': 'MNQH5', 'bar_start_utc': t.tz_convert('UTC'), 'bar_start_et': t, 'instrument': 'MNQ'})
        frames.append(pd.DataFrame(rows))
    return pd.concat(frames, ignore_index=True)


def snapshots(frame, upto=None):
    data = engine.MinuteData(frame)
    c, out = CausalContext(), []
    for i in range(data.n if upto is None else upto):
        c.add_minute(data.bar(i))
        snap = c.snapshot()
        snap['pivots'] = [dict(p) for p in c.known_pivots(snap['as_of_utc'])]
        out.append(snap)
    return out


def test_context_is_prefix_invariant():
    frame = random_walk()
    full = snapshots(frame)
    for cut in (391, 4000, 8000):
        part = snapshots(frame.iloc[:cut].reset_index(drop=True))
        assert part == full[:cut]


def test_pivots_become_known_only_after_two_right_hand_bars():
    snaps = snapshots(random_walk(6))
    last = snaps[-1]['pivots']
    assert last
    same_session = 0
    for p in last:
        assert p['known_utc'] - p['formed_utc'] >= 15 * 60     # formed bar (5m) + two right-hand bars, never sooner
        if p['known_utc'] - p['formed_utc'] == 15 * 60:
            same_session += 1                                  # a pivot at a session's end is confirmed in the next session
    assert same_session >= len(last) - 6


def test_rvol_needs_twenty_complete_sessions_and_uses_only_prior_sessions():
    frame = random_walk(22)
    data = engine.MinuteData(frame)
    c = CausalContext()
    seen = []
    for i in range(data.n):
        m = data.bar(i)
        c.add_minute(m)
        if c.last_bar5 and c.last_bar5['end_utc'] == m.start_utc + 60 and c.last_bar5['slot'] == 3:
            seen.append((m.session, c.last_bar5['rvol']))
    assert all(v is None for _, v in seen[:20]) and all(v is not None for _, v in seen[20:])
    day21 = frame[frame.session_end_date == seen[20][0]]
    slot = day21[(day21.bar_start_et.dt.hour == 9) & (day21.bar_start_et.dt.minute.between(45, 49))].volume.sum()
    prior = [frame[(frame.session_end_date == s) & (frame.bar_start_et.dt.hour == 9) & (frame.bar_start_et.dt.minute.between(45, 49))].volume.sum() for s, _ in seen[:20]]
    assert seen[20][1] == pytest.approx(slot / np.median(prior))


def test_strategy_signals_are_prefix_invariant_on_a_random_walk():
    frame = random_walk(24, seed=11)
    sessions = sorted(set(frame.session_end_date))
    _, full = run_strategy(frame, {'min_rr': 0.5}, sessions)
    cut = len(frame) * 2 // 3
    _, part = run_strategy(frame.iloc[:cut].reset_index(drop=True), {'min_rr': 0.5}, sessions)
    strip = lambda xs: [(x['signal_time'], x['direction'], x['stop'], x['limit'], x['target_price']) for x in xs]
    assert strip(part) == strip(full)[:len(part)] and len(full) >= len(part)
