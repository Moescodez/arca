#!/usr/bin/env python3
"""Verify arca_d1_longer_v1_*.pine (engineering, not a trial).

    .venv/bin/python scripts/tradingview/d1_longer_parity.py NQ EXPORT.csv
    .venv/bin/python scripts/tradingview/d1_longer_parity.py GC EXPORT.csv

The mirror runs on the K=B daily bar audit exported by the same run (logic only; the TradingView daily feed was compared
with ARCA MNQ bars in data-check step 2). Compared per real trade (pattern, side, signal day): entry day and price,
initial stop, exit day, reason, price, rolls and R. Twins are re-simulated from their recorded entry day.
"""
from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT/'scripts/tradingview'))
from src.research.d1_longer_exec import indicators, simulate, twin  # noqa: E402
from build_d1_longer_horizon import MARKETS, RUNS, tom_schedule  # noqa: E402

OUT = ROOT/'reports/tradingview_packets/d1_longer_parity_v1'
TICK = {'NQ': .25, 'GC': .1}


def parse(path):
    out, seqs, unterminated = [], [], 0
    for r in csv.DictReader(open(path, encoding='utf-8-sig')):
        sig = r.get('Signal', '')
        if not (r.get('Type', '').lower().startswith('entry') and sig.startswith('LH|')):
            continue
        parts = sig.split('|')
        unterminated += parts[-1] != 'E'
        kv = dict(x.split('=', 1) for x in parts[1:] if '=' in x)
        seqs.append(int(kv['N']))
        num = lambda k: None if kv.get(k) in (None, 'na', 'NaN', '') else float(kv[k])
        k = kv['K']
        if k == 'B':
            out.append({'kind': 'B', 'd': kv['d'], 'o': num('o'), 'h': num('h'), 'l': num('l'), 'c': num('c'), 'rc': num('rc')})
        elif k == 'Y':
            out.append({'kind': 'Y', 'y': kv['Y'], 'o': num('o'), 'c': num('c'), 'b': int(kv['b'])})
        else:
            out.append({'kind': k, 'pat': kv['P'], 'd': int(kv['D']), 'sig': kv.get('S'), 'en': kv.get('EN'), 'entry': num('EP'), 'stop': num('SP'),
                        'xd': kv.get('XD'), 'exit': num('XP'), 'reason': kv.get('XR'), 'n': int(kv['n']) if kv.get('n') else None,
                        'rolls': int(kv['RL']) if kv.get('RL') else None, 'R': num('R'), 'pair': kv.get('Q'), 'F': kv.get('F', '')})
    return out, seqs, unterminated


def close(a, b, tol):
    return (a is None and b is None) or (a is not None and b is not None and abs(a - b) <= tol)


def main(market, path):
    recs, seqs, unterminated = parse(path)
    s = sorted(seqs)
    integrity = {'records': len(s), 'missing': len(set(range(s[0], s[-1] + 1)) - set(s)) if s else None, 'dups': len(s) - len(set(s)), 'unterminated': unterminated}
    run = RUNS[f'{market.lower()}_check']
    frm, to = int(run[2]), int(run[3])
    m = MARKETS[market]
    cost, roll, settle, tick = float(m['cost']), float(m['roll']), float(m['settle']), TICK[market]
    bars = sorted([r for r in recs if r['kind'] == 'B'], key=lambda r: r['d'])
    at = {b['d']: i for i, b in enumerate(bars)}
    ind = indicators(bars, tick)
    sch = tom_schedule()
    tom = {a: b for a, b, _, _ in sch} if market == 'NQ' else {}
    tom_tw = {c: d for _, _, c, d in sch}
    mir = {(t['pat'], t['d'], t['sig']): t for t in simulate(bars, market=market, frm=frm, to=to, tick=tick, cost=cost, roll_cost=roll, settle=settle, tom=tom, ind=ind)}
    tv = {(r['pat'], r['d'], r['sig']): r for r in recs if r['kind'] == 'C'}
    both = set(mir) & set(tv)
    tol = tick / 2
    same_n, rows = 0, []
    for k in sorted(both):
        a, t = mir[k], tv[k]
        same = (a['en'] == t['en'] and a['xd'] == t['xd'] and a['reason'] == t['reason'] and a['rolls'] == t['rolls'] and close(a['entry'], t['entry'], tol)
                and close(a['stop'], t['stop'], tol) and close(a['exit'], t['exit'], tol) and t['R'] is not None and abs(a['R'] - t['R']) < 1e-3)
        same_n += same
        if not same:
            rows.append({'key': k, 'mirror': {x: a.get(x) for x in ('en', 'entry', 'stop', 'xd', 'exit', 'reason', 'rolls', 'R')},
                         'tv': {x: t.get(x) for x in ('en', 'entry', 'stop', 'xd', 'exit', 'reason', 'rolls', 'R')}})
    tw = [r for r in recs if r['kind'] == 'T' and r['reason'] != 'DROPPED']
    t_same, t_rows = 0, []
    for r in tw:
        j = at.get(r['en'])
        if j is None or j == 0:
            t_rows.append({'twin': r['pair'], 'start': r['en'], 'mirror': 'bar missing'})
            continue
        sim = twin(bars, j, r['pat'], r['d'], to=to, tick=tick, cost=cost, roll_cost=roll, settle=settle, exit_d=tom_tw.get(r['en'], 0), ind=ind)
        same = sim is not None and sim['reason'] == r['reason'] and sim['xd'] == r['xd'] and close(sim['entry'], r['entry'], tol) and abs(sim['R'] - r['R']) < 1e-3
        t_same += same
        if not same:
            t_rows.append({'twin': r['pair'], 'start': r['en'], 'mirror': None if sim is None else {x: sim.get(x) for x in ('reason', 'xd', 'entry', 'R')},
                           'tv': {x: r[x] for x in ('reason', 'xd', 'entry', 'R')}})
    rep = {'kind': 'ENGINEERING_PARITY_NOT_A_TRIAL', 'market': market, 'reference': 'TradingView daily bar audit (logic only)', 'integrity': integrity, 'bars': len(bars),
           'trades': {'mirror': len(mir), 'tv': len(tv), 'matched': len(both), 'identical': same_n, 'mirror_only': sorted(set(mir) - set(tv))[:30],
                      'tv_only': sorted(set(tv) - set(mir))[:30], 'by_pattern_tv': dict(Counter(k[0] for k in tv)), 'differences': rows[:40]},
           'twins': {'n': len(tw), 'identical': t_same, 'dropped': sum(1 for r in recs if r['kind'] == 'T' and r['reason'] == 'DROPPED'), 'differences': t_rows[:30]},
           'year_records': len([r for r in recs if r['kind'] == 'Y']),
           'checked_at': datetime.now(timezone.utc).isoformat()}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/f'comparison_{market}.json').write_text(json.dumps(rep, indent=1, default=str))
    print(json.dumps({'market': market, 'integrity': integrity, 'bars': len(bars), 'trades': {k: rep['trades'][k] for k in ('mirror', 'tv', 'matched', 'identical', 'by_pattern_tv')},
                      'twins': {k: rep['twins'][k] for k in ('n', 'identical', 'dropped')}}, default=str))
    return rep


if __name__ == '__main__':
    main(sys.argv[1].upper(), Path(sys.argv[2]))
