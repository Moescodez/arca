from pathlib import Path

import pytest

from src.research.alpha_attribution import attribute

ROOT = Path(__file__).resolve().parents[1]


def t(R, d=1, key=None, reason='TIME'):
    return {'R': R, 'd': d, 'key': key, 'reason': reason}


def test_complete_coverage_and_increments():
    trades = [t(1.0, key='a'), t(-1.0, key='b'), t(0.5, d=-1, key='c')]
    out = attribute(trades, {'a': 0.0, 'b': 0.0, 'c': 0.5}, cost_r=lambda c: 0.1)
    assert out['twins']['status'] == 'COMPLETE' and out['twins']['coverage'] == 1.0
    assert abs(out['twins']['increment_fair'] - (0.5 / 3 - 0.5 / 3)) < 1e-12
    assert abs(out['gross_mean_r'] - out['mean_r'] - 0.1) < 1e-12
    assert out['by_side']['-1']['n'] == 1


def test_bias_suspect_when_missing_twins_are_the_losers():
    trades = [t(0.5, key=str(i)) for i in range(20)] + [t(-1.0, key=None) for _ in range(5)]
    out = attribute(trades, {str(i): 0.2 for i in range(20)})
    tw = out['twins']
    assert tw['status'] == 'BIAS_SUSPECT' and tw['unpaired_n'] == 5
    assert tw['increment_paired'] > tw['increment_fair']


def test_incomplete_when_missing_twins_are_not_worse():
    trades = [t(0.0, key=str(i)) for i in range(20)] + [t(0.1, key=None)]
    assert attribute(trades, {str(i): 0.0 for i in range(20)})['twins']['status'] == 'INCOMPLETE'


@pytest.mark.skipif(not (ROOT/'reports/research/d1_h5_validation_v1/export_NQ-D1-H5-VAL.csv').exists(), reason='saved export not present')
def test_reproduces_h5_validation_reconciliation():
    import sys
    sys.path.insert(0, str(ROOT/'scripts/research'))
    sys.path.insert(0, str(ROOT/'scripts/tradingview'))
    from attribution_report import d1_rows
    row = d1_rows(ROOT/'reports/research/d1_h5_validation_v1/export_NQ-D1-H5-VAL.csv', ('20130102', '20221028'), 'NQ', 'V', ('H5',))['V H5']
    tw = row['twins']
    assert row['n'] == 108 and tw['paired_n'] == 101 and tw['unpaired_n'] == 7
    assert round(row['mean_r'], 3) == 0.104 and round(tw['twin_mean_r'], 3) == 0.071
    assert round(tw['increment_paired'], 3) == 0.073 and round(tw['increment_fair'], 3) == 0.033
    assert round(tw['unpaired_mean_r'], 3) == -0.465 and tw['status'] == 'BIAS_SUSPECT'
