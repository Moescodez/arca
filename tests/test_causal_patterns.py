"""CAUSAL_PATTERNS_V1: timestamps, prefix invariance, failures kept, forward outcomes evaluated only after the fact."""
import numpy as np

from src.research.causal_patterns import CausalPatternDetector, forward_outcome


def bars_from(values, t0=1_700_000_000, step=300):
    return [{'end_utc': t0 + (i + 1) * step, 'high': v + .25, 'low': v - .25, 'close': v} for i, v in enumerate(values)]


WAVE = [105, 108, 110, 108, 105, 102, 100, 102, 105, 108, 110.1, 108, 105, 102, 100.2, 102, 105, 108]


def run(bars, **cfg):
    det = CausalPatternDetector(**cfg)
    for b in bars:
        det.add_bar(b)
    return det


def test_rectangle_breakout_is_confirmed_on_the_breakout_close_with_ordered_timestamps():
    bars = bars_from(WAVE + [109, 112])
    det = run(bars)
    rect = [e for e in det.events if e['pattern'] == 'RECTANGLE']
    assert rect and rect[0]['status'] == 'CONFIRMED' and rect[0]['direction'] == 1
    e = rect[0]
    assert e['confirmation_utc'] == bars[-1]['end_utc']
    assert e['formation_start_utc'] < e['first_detectable_utc'] < e['confirmation_utc']
    assert e['breakout_level'] == 110.35 and e['invalidation_level'] == 99.75
    assert e['source'] == 'ARCA_CAUSAL'


def test_first_detectable_time_is_never_before_the_last_pivot_is_confirmed():
    det = run(bars_from(WAVE + [109, 112]))
    for e in det.events:
        # the detector arms only at the bar where a new pivot became known (2 bars after it formed)
        assert e['first_detectable_utc'] >= e['formation_start_utc'] + 2 * 300


def test_triple_top_breaks_its_neckline_short():
    vals = [100, 104, 110, 104, 101, 104, 110.2, 104, 101.2, 104, 110.1, 104, 101, 99, 97, 96]
    det = run(bars_from(vals))
    tt = [e for e in det.events if e['pattern'] == 'TRIPLE_TOP' and e['status'] == 'CONFIRMED']
    assert tt and tt[0]['direction'] == -1


def test_failures_and_expiries_are_recorded_not_dropped():
    det = run(bars_from(WAVE + [105] * 30))
    assert any(e['status'] == 'EXPIRED' for e in det.events)


def random_walk(n=3000, seed=3):
    rng = np.random.default_rng(seed)
    v = np.round((100 + rng.normal(0, 1, n).cumsum()) * 4) / 4
    return bars_from(list(v))


def test_detector_is_prefix_invariant():
    bars = random_walk()
    full = run(bars).events
    for cut in (500, 1700, 2999):
        part = run(bars[:cut]).events
        assert part == [e for e in full if e['resolved_utc'] <= bars[cut - 1]['end_utc']]
    assert len(full) > 10


def test_forward_outcome_uses_only_bars_after_confirmation_and_is_conservative():
    bars = bars_from(WAVE + [109, 112])
    e = [x for x in run(bars).events if x['pattern'] == 'RECTANGLE'][0]
    later = [{'end_utc': e['confirmation_utc'] + 300, 'high': 130.0, 'low': 90.0, 'close': 100.0}]
    out = forward_outcome(e, later)
    assert out['first'] == 'INVALIDATION' and out['net_r'] == -1.0
    try:
        forward_outcome(e, bars[-1:])
        raise AssertionError('accepted a bar at or before confirmation')
    except ValueError:
        pass
