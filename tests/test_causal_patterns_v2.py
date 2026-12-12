"""CAUSAL_PATTERNS_V2: lifecycle accounting (every armed formation resolves exactly once), overlaps, causality."""
import numpy as np
import pytest

from src.research.causal_patterns_v2 import CensusDetector


def bars(values, session='2025-01-15', t0=1_736_951_400, start_minute=570, spread=.25, sessions=None):
    out = []
    for i, v in enumerate(values):
        o, c = v if isinstance(v, tuple) else (v, v)
        out.append({'session': sessions[i] if sessions else session, 'end_utc': t0 + (i + 1) * 300, 'minute': start_minute + 5 * (i % 78),
                    'open': o, 'high': max(o, c) + spread, 'low': min(o, c) - spread, 'close': c})
    return out


def run(bs, **p):
    d = CensusDetector(**p)
    for b in bs:
        d.add_bar(b)
    return d


def random_walk(n=4000, seed=5, per_session=78):
    rng = np.random.default_rng(seed)
    v = np.round((1000 + rng.normal(0, 1.2, n).cumsum()) * 4) / 4
    sess = [f's{i // per_session:04d}' for i in range(n)]
    out = []
    for i in range(n):
        o = v[i - 1] if i else v[0]
        c = v[i]
        out.append({'session': sess[i], 'end_utc': 1_700_000_000 + (i + 1) * 300, 'minute': 570 + 5 * (i % per_session), 'open': o,
                    'high': max(o, c) + .25 * rng.integers(0, 4), 'low': min(o, c) - .25 * rng.integers(0, 4), 'close': c})
    return out


def test_every_armed_formation_resolves_exactly_once():
    bs = random_walk()
    d = run(bs)
    # close the last session explicitly by starting a new one
    d.add_bar({**bs[-1], 'session': 'zzzz', 'end_utc': bs[-1]['end_utc'] + 300})
    resolved = len(d.events)
    still = len(d.armed)
    assert d.armed_total == resolved + still
    states = {e.state for e in d.events}
    assert {'CONFIRMED', 'FAILED'} <= states and ('EXPIRED' in states or 'EXPIRED_SESSION_END' in states)
    assert len({e.pattern for e in d.events}) >= 8          # many families appear on a random walk


def test_counts_include_failures_and_overlaps():
    d = run(random_walk(seed=9))
    by = {}
    for e in d.events:
        by.setdefault(e.pattern, {}).setdefault(e.state, 0)
        by[e.pattern][e.state] += 1
    assert any('FAILED' in v for v in by.values())
    # overlaps: several formations armed on the same bar
    from collections import Counter
    assert max(Counter(e.armed_utc for e in d.events).values()) >= 2


def test_prefix_invariance():
    bs = random_walk(3000, seed=2)
    full = run(bs).events
    for cut in (700, 1900):
        part = run(bs[:cut]).events
        assert [e.__dict__ for e in part] == [e.__dict__ for e in full if e.resolved_utc <= bs[cut - 1]['end_utc']]


def test_timestamps_are_ordered_and_never_before_pivot_confirmation():
    for e in run(random_walk(seed=4)).events:
        assert e.armed_utc <= e.resolved_utc
        if e.state == 'CONFIRMED':
            assert e.resolved_utc > e.armed_utc        # never confirmed on its own arming bar


def test_double_top_confirms_on_the_neckline_close():
    warm = [100, 100.5] * 8                                    # 16 bars warm ATR without forming strict pivots
    vals = warm + [100, 103, 106, 109, 112, 109, 106, 103, 105, 108, 111.9, 108, 105, 102, 99, 96]
    d = run(bars(vals), tol_atr=.5)
    dt = [e for e in d.events if e.pattern == 'DOUBLE_TOP' and e.state == 'CONFIRMED']
    assert dt and dt[0].direction == -1 and dt[0].breakout == 102.75     # neckline = low of the 103 pivot


def test_sweep_reversal_of_previous_session_high():
    prev = bars([100, 101, 102, 101, 100], session='a')
    t = prev[-1]['end_utc']
    today = bars([100, 100.5, 101, 101.5, 101.5, 101.5, 101.5, 101.5, 101.5, 101.5, 101.5, 101.5, 101.5, 101.5, 101.5, 104, 101, 100], session='b', t0=t + 3600)
    d = run(prev + today)
    sw = [e for e in d.events if e.pattern == 'SWEEP_REVERSAL']
    assert sw and sw[0].direction == -1 and sw[0].extra['level'] == 'PREV_SESSION_HIGH'


def test_session_end_expires_open_formations():
    d = run(random_walk(600, seed=7))
    assert any(e.state == 'EXPIRED_SESSION_END' for e in d.events)
