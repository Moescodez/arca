"""The census parity tool, checked end to end on a synthetic export written exactly as Pine formats records.
It must report 100% agreement, and it must catch dropped, duplicated, truncated and altered records."""
import csv
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

from src.research.causal_patterns_v2 import CensusDetector
from src.research.pattern_census_reference import features, outcome

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('pcp', ROOT/'scripts/tradingview/pattern_census_parity.py')
pcp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pcp)


def walk(n=2400, seed=3):
    rng = np.random.default_rng(seed)
    v = np.round((20000 + rng.normal(0, 6, n).cumsum()) * 4) / 4
    out = []
    for i in range(n):
        o, c = (v[i - 1] if i else v[0]), v[i]
        out.append({'session': f'2025-05-{1 + i // 78:02d}' if i // 78 < 28 else f'2025-06-{i // 78 - 27:02d}', 'end_utc': 1_746_106_200 + (i // 78) * 86400 + (i % 78 + 1) * 300,
                    'minute': 570 + 5 * (i % 78), 'open': o, 'high': max(o, c) + .25 * rng.integers(0, 6), 'low': min(o, c) - .25 * rng.integers(0, 6),
                    'close': c, 'volume': float(rng.integers(100, 3000))})
    return out


def reference_records(bars):
    det = CensusDetector()
    for b in bars:
        det.add_bar(b)
    det.add_bar({**bars[-1], 'session': 'END', 'end_utc': bars[-1]['end_utc'] + 10**6})
    feats = features(bars, lambda x: x['minute'] // 5 % 288)
    at = {b['end_utc']: i for i, b in enumerate(bars)}
    recs = []
    for e in det.events:
        if e.session == 'END':
            continue
        ia, ir = at[e.armed_utc], at[e.resolved_utc]
        r = {'pattern': pcp._name(e), 'state': e.state, 'direction': e.direction, 'armed': pcp._t(e.armed_utc), 'resolved': pcp._t(e.resolved_utc),
             'breakout': e.breakout, 'invalidation': e.invalidation, 'target': e.target, 'F': {k: v for k, v in feats[ia].items() if k != 'atr'}}
        if e.state == 'CONFIRMED':
            r['G'] = {k: v for k, v in feats[ir].items() if k != 'atr'}
            r['O'] = outcome(bars, ir, e.direction, e.invalidation, e.target, feats[ir]['atr'])
        recs.append(r)
    return recs


def f_n(x, dp=2):
    if x is None:
        return 'na'
    s = f'{x:.{dp}f}'.rstrip('0').rstrip('.') if dp else f'{x:.0f}'
    return '0' if s in ('-0', '') else s


def feat(d):
    return ','.join([f"rv{f_n(d['rv'])}", f"vr{f_n(d['vr'])}", f"r{f_n(d['r'], 1)}", f"rs{f_n(d['rs'], 1)}", f"vw{f_n(d['vw'])}", f"vs{f_n(d['vs'])}",
                     f"ea{d['ea']}", f"es{f_n(d['es'])}", f"ap{f_n(d['ap'], 0)}", f"m{d['m']}"])


def pine_text(r, n):
    s = f"PC2|N={n}|P={r['pattern']}|S={r['state']}|D={r['direction']}|A={r['armed']}|R={r['resolved']}|B={f_n(r['breakout'])}|I={f_n(r['invalidation'])}|T={f_n(r['target'])}|F={feat(r['F'])}"
    if 'O' in r:
        o = r['O']
        s += f"|G={feat(r['G'])}|O={o['why']},{o['first']},{o['first_n']},h6{'na' if o['h6'] is None else o['h6']},h12{'na' if o['h12'] is None else o['h12']},mfe{f_n(o['mfe'])},mae{f_n(o['mae'])},n{o['n']}"
    return s + '|E'


def write_export(path, recs):
    with open(path, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['Trade number', 'Type', 'Date and time', 'Signal', 'Price USD', 'Net PnL USD'])
        for n, r in enumerate(recs, 1):
            w.writerow([n, 'Exit long', r['resolved'], 'M_EXIT', 1, 0])
            w.writerow([n, 'Entry long', r['resolved'], pine_text(r, n), 1, ''])


@pytest.fixture(scope='module')
def recs():
    return reference_records(walk())


def run_compare(tmp_path, recs, export_recs, monkeypatch):
    out = tmp_path/'out'
    out.mkdir()
    monkeypatch.setattr(pcp, 'OUT', out)
    (out/'reference.json').write_text(json.dumps({'records': recs}, default=str))
    p = tmp_path/'export.csv'
    write_export(p, export_recs)
    return pcp.compare(p, window=('000000000000', '999999999999'))


def test_identical_export_matches_every_record_and_field(tmp_path, recs, monkeypatch):
    rep = run_compare(tmp_path, recs, recs, monkeypatch)
    assert rep['matched'] == len(recs) and rep['arca_records'] == rep['tv_records']
    assert rep['integrity']['missing_seq'] == [] and rep['integrity']['unterminated'] == 0
    bad = {k: v for k, v in rep['fields']['by_field'].items() if v['within'] != v['compared'] or v['one_na']}
    assert bad == {}, bad
    assert len({r['pattern'] for r in recs}) >= 10


def test_dropped_duplicated_truncated_and_altered_records_are_caught(tmp_path, recs, monkeypatch):
    ex = list(recs)
    del ex[10]                                            # a dropped record leaves a sequence gap after renumbering? no: compare by key
    ex.append(ex[20])                                     # duplicate
    altered = dict(ex[30])
    altered['F'] = {**altered['F'], 'r': (altered['F']['r'] or 50) + 5}
    ex[30] = altered
    rep = run_compare(tmp_path, recs, ex, monkeypatch)
    assert rep['matched'] == len(recs) - 1
    assert rep['tv_records'] == len(recs)
    assert rep['fields']['by_field']['F.r']['within'] < rep['fields']['by_field']['F.r']['compared']
    # truncation: the |E terminator is missing
    p = tmp_path/'trunc.csv'
    write_export(p, recs[:5])
    rows = list(csv.reader(open(p)))
    rows[2][3] = rows[2][3][:-2]
    with open(p, 'w', newline='') as fh:
        csv.writer(fh).writerows(rows)
    parsed = pcp.parse(p)
    assert sum(not r['terminated'] for r in parsed) == 1


def test_sequence_gap_is_reported(tmp_path, recs, monkeypatch):
    out = tmp_path/'o2'
    out.mkdir()
    monkeypatch.setattr(pcp, 'OUT', out)
    (out/'reference.json').write_text(json.dumps({'records': recs}, default=str))
    p = tmp_path/'gap.csv'
    write_export(p, recs)
    rows = list(csv.reader(open(p)))
    del rows[5:7]                                         # remove trade 3 (both rows), keeping the others' N values
    with open(p, 'w', newline='') as fh:
        csv.writer(fh).writerows(rows)
    rep = pcp.compare(p, window=('000000000000', '999999999999'))
    assert rep['integrity']['missing_seq'] == [3]


def test_features_use_only_bars_up_to_the_decision_bar():
    bars = walk(900, seed=8)
    full = features(bars, lambda x: x['minute'] // 5 % 288)
    for cut in (100, 450, 899):
        assert features(bars[:cut], lambda x: x['minute'] // 5 % 288) == full[:cut]
    # changing a future bar never changes an earlier snapshot
    mutated = [dict(b) for b in bars]
    mutated[500] = {**mutated[500], 'close': mutated[500]['close'] + 50, 'high': mutated[500]['high'] + 50, 'volume': 99999.0}
    assert features(mutated, lambda x: x['minute'] // 5 % 288)[:500] == full[:500]


def test_rsi_and_rma_follow_pine_seeding():
    bars = [{'session': 's', 'open': 100 + i, 'high': 101 + i, 'low': 99 + i, 'close': 100 + i, 'volume': 1.0, 'minute': 570 + 5 * i} for i in range(30)]
    f = features(bars, lambda x: x['minute'] // 5)
    assert f[13]['r'] is None and f[14]['r'] == 100.0        # 14 changes needed; only gains -> 100
    assert f[12]['atr'] is None and f[13]['atr'] == pytest.approx(2.0)


def test_pine_inputs_match_the_python_reference_constants():
    import re
    from src.research.causal_patterns_v2 import P
    src = (ROOT/'tradingview/pine/arca_pattern_census_v2.pine').read_text()
    val = lambda name: float(re.search(rf'^{name}\s*=\s*input\.\w+\(([-\d.]+)', src, re.M).group(1))
    pairs = {'TOLA': P['tol_atr'], 'SEP': P['sep'], 'MAXB': P['max_bars'], 'FLAGB': P['flag_bars'], 'POLEB': P['pole_bars'],
             'POLEA': P['pole_atr'], 'RETR': P['retr'], 'ZONEA': P['zone_atr'], 'SWEEPB': P['sweep_bars'], 'RETESTB': P['retest_bars'],
             'RECTA': P['rect_min_atr']}
    assert {k: val(k) for k in pairs} == {k: float(v) for k, v in pairs.items()}
    assert 'int OR0 = fam == "index" ? 570' in src and 'int OR1 = fam == "index" ? 585' in src and (P['or_start'], P['or_end']) == (570, 585)
