import importlib.util
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
_s = importlib.util.spec_from_file_location('cpa', ROOT / 'scripts/research/confluence_phase_a.py')
cpa = importlib.util.module_from_spec(_s)
_s.loader.exec_module(cpa)

ALL_LONG = {'vw': 0.5, 'vs': 0.1, 'ea': 1.0, 'es': 0.2, 'rs': 3.0}


def test_score_all_aligned_long_and_none_short():
    assert cpa.score(ALL_LONG, 1) == 5
    assert cpa.score(ALL_LONG, -1) == 0


def test_score_zero_is_not_aligned():
    g = {'vw': 0.0, 'vs': 0.0, 'ea': 1.0, 'es': 0.0, 'rs': 0.0}
    assert cpa.score(g, 1) == 1
    assert cpa.score(g, -1) == 0


def test_score_missing_field_or_bad_direction_is_none():
    g = dict(ALL_LONG, rs=None)
    assert cpa.score(g, 1) is None
    assert cpa.score({k: v for k, v in ALL_LONG.items() if k != 'vw'}, 1) is None
    assert cpa.score(dict(ALL_LONG, vs=float('nan')), 1) is None
    assert cpa.score(ALL_LONG, 0) is None
    assert cpa.score(None, 1) is None


def test_mixed_score_short():
    g = {'vw': -0.3, 'vs': 0.2, 'ea': -1.0, 'es': -0.1, 'rs': 1.0}
    assert cpa.score(g, -1) == 3


def test_buckets():
    assert [cpa.bucket(s) for s in range(6)] == ['low', 'low', 'mid', 'mid', 'high', 'high']


def _b(lo, mid, hi, n=250, diff=0.05, p=0.01):
    return {'low': {'mean_r': lo, 'n': 500}, 'mid': {'mean_r': mid, 'n': 500},
            'high': {'mean_r': hi, 'n': n, 'twin_diff': diff, 'twin_p': p}}


def test_carry_requires_every_check_in_both_markets():
    good = _b(-0.1, 0.0, 0.12)
    assert cpa.carry({'nq': good, 'xauusd': good})['carry_to_phase_b'] is True
    for bad in (_b(-0.1, 0.2, 0.12), _b(-0.1, 0.0, 0.09), _b(-0.1, 0.0, 0.12, n=199),
                _b(-0.1, 0.0, 0.12, diff=-0.01), _b(-0.1, 0.0, 0.12, p=0.05)):
        assert cpa.carry({'nq': good, 'xauusd': bad})['carry_to_phase_b'] is False
        assert cpa.carry({'nq': bad, 'xauusd': good})['carry_to_phase_b'] is False


def test_summarise_twin_diff_and_stress():
    rng = np.random.default_rng(0)
    rows = [{'R': 1.0, 'R2': 0.9, 'sess': f'2020010{i % 5}', 'hit': True, 'twin': 0.0} for i in range(20)]
    s = cpa.summarise(rows, rng)
    assert s['n'] == 20 and s['mean_r'] == 1.0 and abs(s['stress_mean_r'] - 0.9) < 1e-12
    assert s['twin_diff'] == 1.0 and s['twin_p'] == 0.0 and s['twin_pairs'] == 20
    assert cpa.summarise([], rng) == {'n': 0}
