#!/usr/bin/env python3
"""Verification of arca_wedge_validation_v1.pine on consumed MNQ 2025 data (engineering, not a trial).

    .venv/bin/python scripts/tradingview/wedge_validation_parity.py EXPORT.csv

- **Integrity:** gap-free N, terminated records.
- **Candidates:** TradingView's candidate signals vs ARCA's census reference.
  - A: RISING_WEDGE with G.rv ≥ 1.5. B: FALLING_WEDGE with G.vs > 0.
  - Compared over 2025-04-14..12-29.
- **Execution:**
  - Each matched candidate is re-simulated on ARCA bars with ARCA's own stop and target levels, then compared on
    entry, exit reason, exit price and R.
  - Each twin is re-simulated from its recorded start bar with its recorded stop and target.
"""
from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research.wedge_validation_exec import simulate  # noqa: E402

REF = ROOT/'reports/tradingview_packets/pattern_census_parity_v2/reference.json'
WINDOW = ('202504140000', '202512300000')


def parse(path):
    out, seqs, unterminated = [], [], 0
    for r in csv.DictReader(open(path, encoding='utf-8-sig')):
        sig = r.get('Signal', '')
        if not (r.get('Type', '').lower().startswith('entry') and sig.startswith('WV1|')):
            continue
        parts = sig.split('|')
        unterminated += parts[-1] != 'E'
        kv = dict(x.split('=', 1) for x in parts[1:] if '=' in x)
        seqs.append(int(kv['N']))
        f = lambda k: None if kv.get(k) in (None, 'na', 'NaN', '') else float(kv[k])
        out.append({'kind': kv['K'], 'pat': kv['P'], 'd': int(kv['D']), 'sig': kv.get('S'), 'reason': kv.get('XR'), 'entry': f('EP'), 'stop': f('SP'),
                    'tgt': f('TP'), 'exit': f('XP'), 'n': int(kv['n']) if kv.get('n') not in (None, 'na') else None, 'R': f('R'), 'pair': kv.get('Q'),
                    'xt': kv.get('XT'), 'F': kv.get('F')})
    return out, seqs, unterminated


def main(path):
    recs, seqs, unterminated = parse(path)
    s = sorted(seqs)
    integrity = {'records': len(s), 'missing': len(set(range(s[0], s[-1] + 1)) - set(s)) if s else None, 'dups': len(s) - len(set(s)), 'unterminated': unterminated}
    ref = json.loads(REF.read_text())
    bars = []
    for b in ref['bars']:
        end = datetime.strptime(b['t'], '%Y%m%d%H%M')
        st = end - timedelta(minutes=5)
        bars.append({'t': b['t'], 'session': b['t'][:8], 'minute': st.hour * 60 + st.minute, 'open': b['o'], 'high': b['h'], 'low': b['l'], 'close': b['c']})
    at = {b['t']: i for i, b in enumerate(bars)}
    inside = lambda t: t and WINDOW[0] <= t < WINDOW[1]
    # Several formations of one pattern can confirm on the same bar (different pivots), so records are keyed by
    # (candidate, signal time, stop rounded to a tick) and the stop distinguishes them.
    arca = {}
    rk = lambda v: None if v is None else round(v * 4) / 4
    for r in ref['records']:
        if r['state'] != 'CONFIRMED' or not inside(r['resolved']) or not r.get('G'):
            continue
        c = (r.get('O') or {}).get('c')
        # the Pine eligibility rule: a candidate needs a positive stop distance and a positive target distance from the
        # confirmation close (diagnostic 148e1dea: 2025-05-28 14:55 closed exactly on its target)
        if c is None or abs(c - r['invalidation']) <= 0 or abs(r['target'] - c) <= 0:
            continue
        if r['pattern'] == 'RISING_WEDGE' and r['direction'] == -1 and (r['G'].get('rv') or 0) >= 1.5:
            arca[('A_RW_RVOL', r['resolved'], rk(r['invalidation']))] = r
        if r['pattern'] == 'FALLING_WEDGE' and r['direction'] == 1 and (r['G'].get('vs') or 0) > 0:
            arca[('B_FW_VWAPSLOPE', r['resolved'], rk(r['invalidation']))] = r
    tvc = {(x['pat'], x['sig'], rk(x['stop'])): x for x in recs if x['kind'] == 'C' and inside(x['sig'])}
    both = set(arca) & set(tvc)
    exec_same, exec_rows = 0, []
    for k in sorted(both):
        r, t = arca[k], tvc[k]
        sim = simulate(bars, at[k[1]], r['direction'], r['invalidation'], r['target'])
        same = sim['reason'] == t['reason'] and (sim['R'] is None) == (t['R'] is None) and (sim['R'] is None or abs(sim['R'] - t['R']) < 0.01)
        exec_same += same
        if not same:
            exec_rows.append({'key': k, 'arca': {x: sim[x] for x in ('reason', 'entry', 'exit', 'R')}, 'tv': {x: t[x] for x in ('reason', 'entry', 'exit', 'R')}})
    twins = [x for x in recs if x['kind'] == 'T' and x['reason'] != 'DROPPED' and inside(x['sig'])]
    tw_same, tw_rows = 0, []
    for t in twins:
        if t['sig'] not in at:
            continue
        sim = simulate(bars, at[t['sig']], t['d'], t['stop'], t['tgt'])
        same = sim['reason'] == t['reason'] and (sim['R'] is None or (t['R'] is not None and abs(sim['R'] - t['R']) < 0.01))
        tw_same += same
        if not same:
            tw_rows.append({'twin': t['pair'], 'start': t['sig'], 'arca': {x: sim[x] for x in ('reason', 'R')}, 'tv': {x: t[x] for x in ('reason', 'R')}})
    rep = {'kind': 'ENGINEERING_PARITY_NOT_A_TRIAL', 'integrity': integrity,
           'candidates': {'arca': len(arca), 'tv': len(tvc), 'matched': len(both), 'arca_only': sorted(set(arca) - set(tvc))[:20],
                          'tv_only': sorted(set(tvc) - set(arca))[:20]},
           'execution_matched_identical': f'{exec_same}/{len(both)}', 'execution_differences': exec_rows[:20],
           'twins_resimulated_identical': f'{tw_same}/{len(twins)}', 'twin_differences': tw_rows[:20],
           'twin_accounting': Counter(x['reason'] == 'DROPPED' for x in recs if x['kind'] == 'T'),
           'reasons_tv': Counter(x['reason'] for x in recs)}
    out = ROOT/'reports/tradingview_packets/wedge_validation_parity_v1'
    out.mkdir(parents=True, exist_ok=True)
    (out/'comparison.json').write_text(json.dumps(rep, indent=1, default=str))
    print(json.dumps(rep, indent=1, default=str))


if __name__ == '__main__':
    main(Path(sys.argv[1]))
