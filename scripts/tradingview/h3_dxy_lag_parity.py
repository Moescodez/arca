#!/usr/bin/env python3
"""Verify arca_h3_dxy_lag_v1.pine (engineering, not a trial).

    .venv/bin/python scripts/tradingview/h3_dxy_lag_parity.py EXPORT.csv

ARCA holds no DXY bars, so the mirror runs on the K=B bar-audit records exported by the same run (logic only, not feed).
Compared: shock events (pattern, side, bar), the regression slope, entry, stop, exit reason, R and the 3-bar catch-up;
twins re-simulated from their recorded entry bar and stop distance. Also recomputes the DXY sigma from the audited DXY
returns as a cross-check of the partner-context stdev (bars where DXY printed but gold did not are invisible to the
audit, so small differences there are expected).
"""
from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research.h3_dxy_lag_exec import events, trade, twin  # noqa: E402

OUT = ROOT/'reports/tradingview_packets/h3_dxy_lag_parity_v1'
TICK, COST = .001, .30


def parse(path):
    out, seqs, unterminated = [], [], 0
    for r in csv.DictReader(open(path, encoding='utf-8-sig')):
        sig = r.get('Signal', '')
        if not (r.get('Type', '').lower().startswith('entry') and sig.startswith('H3L|')):
            continue
        parts = sig.split('|')
        unterminated += parts[-1] != 'E'
        kv = dict(x.split('=', 1) for x in parts[1:] if '=' in x)
        seqs.append(int(kv['N']))
        num = lambda k: None if kv.get(k) in (None, 'na', 'NaN', '') else float(kv[k])
        k = kv['K']
        if k == 'B':
            out.append({'kind': 'B', 't': kv['t'], 'o': num('o'), 'h': num('h'), 'l': num('l'), 'c': num('c'), 'a': num('a'), 'qc': num('qc'), 'qr': num('qr'), 'qs': num('qs')})
        elif k == 'U':
            out.append({'kind': 'U', 'pat': kv['P'], 'd': int(kv['D']), 'sig': kv['S'], 'cu': num('CU')})
        else:
            out.append({'kind': k, 'pat': kv['P'], 'd': int(kv['D']), 'sig': kv.get('S'), 'reason': kv.get('XR'), 'entry': num('EP'), 'stop': num('SP'),
                        'exit': num('XP'), 'R': num('R'), 'pair': kv.get('Q'), 'F': kv.get('F', '')})
    return out, seqs, unterminated


def close(a, b, tol):
    return (a is None and b is None) or (a is not None and b is not None and abs(a - b) <= tol)


def feat(f, key):
    for x in (f or '').split(','):
        if x.startswith(key):
            try:
                return float(x[len(key):])
            except ValueError:
                return None
    return None


def main(path):
    recs, seqs, unterminated = parse(path)
    s = sorted(seqs)
    integrity = {'records': len(s), 'missing': len(set(range(s[0], s[-1] + 1)) - set(s)) if s else None, 'dups': len(s) - len(set(s)), 'unterminated': unterminated}
    bars = sorted([r for r in recs if r['kind'] == 'B'], key=lambda r: r['t'])
    at = {b['t']: i for i, b in enumerate(bars)}
    # sigma cross-check (population stdev of the previous 1,000 audited DXY returns)
    q = [b['qr'] for b in bars if b['qr'] is not None]
    sig_rows, qi = [], 0
    for b in bars:
        if b['qr'] is None:
            continue
        if qi >= 1000 and b['qs'] is not None:
            sig_rows.append(abs(float(np.std(q[qi - 1000:qi])) / b['qs'] - 1))
        qi += 1
    sig = {'compared': len(sig_rows), 'within_1e-6': sum(x < 1e-6 for x in sig_rows), 'within_1pct': sum(x < .01 for x in sig_rows), 'max_rel_diff': max(sig_rows) if sig_rows else None}

    evs = events(bars)
    mirror = {}
    for e in evs:
        res = trade(bars, e, tick=TICK, cost=COST)
        mirror[(e['pat'], e['d'], e['sig'])] = {**res, 'beta': e['beta']}
    tv = {(r['pat'], r['d'], r['sig']): r for r in recs if r['kind'] == 'C'}
    cu_tv = {(r['pat'], r['d'], r['sig']): r['cu'] for r in recs if r['kind'] == 'U'}
    both = set(mirror) & set(tv)
    tol = TICK / 2
    same_n, rows = 0, []
    for k in sorted(both):
        a, t = mirror[k], tv[k]
        bt = feat(t['F'], 'b')
        same = (a['reason'] == t['reason'] and close(a.get('entry'), t['entry'], tol) and close(a.get('stop'), t['stop'], tol)
                and (a['R'] is None) == (t['R'] is None) and (a['R'] is None or abs(a['R'] - t['R']) < 1e-3)
                and close(a.get('cu'), cu_tv.get(k), 1e-6) and (bt is None or abs(round(a['beta'], 4) - bt) < 2e-4))
        same_n += same
        if not same:
            rows.append({'key': k, 'mirror': {x: a.get(x) for x in ('reason', 'entry', 'stop', 'exit', 'R', 'cu', 'beta')},
                         'tv': {**{x: t[x] for x in ('reason', 'entry', 'stop', 'exit', 'R')}, 'cu': cu_tv.get(k), 'F': t['F']}})
    tw = [r for r in recs if r['kind'] == 'T' and r['reason'] != 'DROPPED']
    t_same, t_rows = 0, []
    for r in tw:
        i = at.get(r['sig'])
        if i is None:
            t_rows.append({'twin': r['pair'], 'start': r['sig'], 'mirror': 'bar missing'})
            continue
        sim = twin(bars, i, r['d'], abs(r['entry'] - r['stop']), tick=TICK, cost=COST)
        same = close(sim['entry'], r['entry'], tol) and sim['reason'] == r['reason'] and (sim['R'] is None or (r['R'] is not None and abs(sim['R'] - r['R']) < 1e-3))
        t_same += same
        if not same:
            t_rows.append({'twin': r['pair'], 'start': r['sig'], 'mirror': {x: sim.get(x) for x in ('reason', 'entry', 'R')}, 'tv': {x: r[x] for x in ('reason', 'entry', 'R')}})
    rep = {'kind': 'ENGINEERING_PARITY_NOT_A_TRIAL', 'reference': 'TradingView bar audit (logic only)', 'integrity': integrity, 'bars': len(bars), 'sigma_check': sig,
           'events': {'mirror': len(mirror), 'tv': len(tv), 'matched': len(both), 'identical': same_n, 'mirror_only': sorted(set(mirror) - set(tv))[:30],
                      'tv_only': sorted(set(tv) - set(mirror))[:30], 'by_pattern_tv': dict(Counter(k[0] for k in tv)), 'differences': rows[:40]},
           'catch_up_records': len(cu_tv),
           'twins': {'n': len(tw), 'identical': t_same, 'differences': t_rows[:30]},
           'reasons_tv': dict(Counter(r['kind'] + ':' + (r.get('reason') or '') for r in recs if r['kind'] in ('C', 'T'))),
           'checked_at': datetime.now(timezone.utc).isoformat()}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/'comparison_gold.json').write_text(json.dumps(rep, indent=1, default=str))
    print(json.dumps({'integrity': integrity, 'bars': len(bars), 'sigma_check': sig, 'events': {k: rep['events'][k] for k in ('mirror', 'tv', 'matched', 'identical')},
                      'twins': {k: rep['twins'][k] for k in ('n', 'identical')}}, default=str))
    return rep


if __name__ == '__main__':
    main(Path(sys.argv[1]))
