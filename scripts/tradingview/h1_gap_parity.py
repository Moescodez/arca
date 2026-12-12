#!/usr/bin/env python3
"""Verify arca_h1_overnight_gap_v1.pine against ARCA MNQ 2025 cash bars (engineering, not a trial).

    .venv/bin/python scripts/tradingview/h1_gap_parity.py EXPORT.csv

- **Integrity:** gap-free N, terminated records.
- **Sessions (K=E):** eligibility, prior close, open and g, compared with the Python mirror. The roll flag comes from
  TradingView's back-adjustment and is reported, not re-derived.
- **Candidates (K=C):** reason, entry, stop, target, exit and R, compared with the mirror.
- **Twins (K=T):** each twin re-simulated from its recorded entry bar and distances.
"""
from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research.h1_gap_exec import candidates, sessions, twin  # noqa: E402

REF = ROOT/'reports/tradingview_packets/pattern_census_parity_v2/reference.json'
OUT = ROOT/'reports/tradingview_packets/h1_gap_parity_v1'
WINDOW = ('20250317', '20251231')


def calendar_lists():
    pine = (ROOT/'tradingview/pine/arca_h1_overnight_gap_v1.pine').read_text()
    get = lambda name: set(pine.split(f'string {name} = "', 1)[1].split('"', 1)[0].split(','))
    return get('NFD'), get('HOL')


def parse(path):
    out, seqs, unterminated = [], [], 0
    for r in csv.DictReader(open(path, encoding='utf-8-sig')):
        sig = r.get('Signal', '')
        if not (r.get('Type', '').lower().startswith('entry') and sig.startswith('H1G|')):
            continue
        parts = sig.split('|')
        unterminated += parts[-1] != 'E'
        kv = dict(x.split('=', 1) for x in parts[1:] if '=' in x)
        seqs.append(int(kv['N']))
        num = lambda k: None if kv.get(k) in (None, 'na', 'NaN', '') else float(kv[k])
        if kv['K'] == 'E':
            out.append({'kind': 'E', 'd8': kv['D8'], 'elig': kv['EL'], 'pc': num('PC'), 'open': num('O'), 'rs': num('RS'), 'F': kv.get('F', '')})
        else:
            out.append({'kind': kv['K'], 'pat': kv['P'], 'd': int(kv['D']), 'sig': kv['S'], 'reason': kv['XR'], 'entry': num('EP'), 'stop': num('SP'),
                        'tgt': num('TP'), 'exit': num('XP'), 'R': num('R'), 'n': kv.get('n'), 'xt': kv.get('XT'), 'pair': kv.get('Q'), 'F': kv.get('F', '')})
    return out, seqs, unterminated


def feat(f):
    d = {}
    for x in (f or '').split(','):
        for k in ('pd', 'ov', 'om', 'oh', 'ol', 'g', 'a'):
            if x.startswith(k):
                v = x[len(k):]
                d[k] = None if v in ('na', 'NaN', '') else float(v)
                break
    return d


def close(a, b, tol=1e-6):
    return (a is None and b is None) or (a is not None and b is not None and abs(a - b) <= tol)


def main(path):
    recs, seqs, unterminated = parse(path)
    s = sorted(seqs)
    integrity = {'records': len(s), 'missing': len(set(range(s[0], s[-1] + 1)) - set(s)) if s else None, 'dups': len(s) - len(set(s)), 'unterminated': unterminated}
    bars = json.loads(REF.read_text())['bars']
    at = {b['t']: i for i, b in enumerate(bars)}
    nfd, hol = calendar_lists()
    info = sessions(bars, nfd, hol)
    inside = lambda d8: WINDOW[0] <= d8 <= WINDOW[1]
    tv_e = {r['d8']: r for r in recs if r['kind'] == 'E' and inside(r['d8'])}
    sess_same, sess_rows, rolls = 0, [], []
    for d8, t in sorted(tv_e.items()):
        a = info.get(d8)
        if a is None:
            sess_rows.append({'d8': d8, 'arca': None, 'tv': t['elig']})
            continue
        want = a['elig']
        if t['elig'] == 'ROLL':
            rolls.append({'d8': d8, 'roll_step': t['rs'], 'arca_elig': want})
            want = 'ROLL' if want == 'OK' else want
        tg = feat(t['F']).get('g')
        same = t['elig'] == want and close(t['pc'], a['pc']) and close(t['open'], a['open']) and (a['g'] is None or tg is None or abs(a['g'] - tg) < 1e-3)
        sess_same += same
        if not same:
            sess_rows.append({'d8': d8, 'arca': {k: a.get(k) for k in ('elig', 'pc', 'open', 'g')}, 'tv': {'elig': t['elig'], 'pc': t['pc'], 'open': t['open'], 'g': tg}})
    arca_only = sorted(d for d in info if inside(d) and d not in tv_e and 'i_dec' in info[d])
    # candidates: ARCA mirror on sessions TradingView also judged eligible (the roll flag is TradingView's)
    arca_c = {}
    for d8, t in tv_e.items():
        if t['elig'] == 'OK' and d8 in info:
            for c in candidates(bars, info[d8]):
                arca_c[(c['pat'], c['sig'])] = c
    tv_c = {(r['pat'], r['sig']): r for r in recs if r['kind'] == 'C' and inside(r['sig'][:8])}
    both = set(arca_c) & set(tv_c)
    c_same, c_rows = 0, []
    for k in sorted(both):
        a, t = arca_c[k], tv_c[k]
        same = a['reason'] == t['reason'] and close(a.get('entry'), t['entry']) and close(a.get('stop'), t['stop']) and \
            (a['R'] is None) == (t['R'] is None) and (a['R'] is None or abs(a['R'] - t['R']) < 1e-3)
        c_same += same
        if not same:
            c_rows.append({'key': k, 'arca': {x: a.get(x) for x in ('reason', 'entry', 'stop', 'tgt', 'exit', 'R')}, 'tv': {x: t[x] for x in ('reason', 'entry', 'stop', 'tgt', 'exit', 'R')}})
    tw = [r for r in recs if r['kind'] == 'T' and inside(r['sig'][:8])]
    t_same, t_rows = 0, []
    for r in tw:
        i = at.get(r['sig'])
        if i is None or i + 1 >= len(bars):
            t_rows.append({'twin': r['pair'], 'start': r['sig'], 'arca': 'bar missing'})
            continue
        sim = twin(bars, i + 1, r['d'], abs(r['entry'] - r['stop']), abs(r['tgt'] - r['entry']))
        same = close(sim['entry'], r['entry']) and sim['reason'] == r['reason'] and (sim['R'] is None or (r['R'] is not None and abs(sim['R'] - r['R']) < 1e-3))
        t_same += same
        if not same:
            t_rows.append({'twin': r['pair'], 'start': r['sig'], 'arca': {x: sim.get(x) for x in ('reason', 'entry', 'R')}, 'tv': {x: r[x] for x in ('reason', 'entry', 'R')}})
    rep = {'kind': 'ENGINEERING_PARITY_NOT_A_TRIAL', 'integrity': integrity,
           'sessions': {'tv': len(tv_e), 'identical': sess_same, 'differences': sess_rows[:30], 'arca_only_sessions': arca_only[:30], 'tv_roll_sessions': rolls},
           'candidates': {'arca': len(arca_c), 'tv': len(tv_c), 'matched': len(both), 'identical': c_same, 'arca_only': sorted(set(arca_c) - set(tv_c))[:20],
                          'tv_only': sorted(set(tv_c) - set(arca_c))[:20], 'differences': c_rows[:30]},
           'twins': {'n': len(tw), 'identical': t_same, 'differences': t_rows[:30]},
           'reasons_tv': dict(Counter(r['kind'] + ':' + (r.get('reason') or r.get('elig') or '') for r in recs))}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/'comparison.json').write_text(json.dumps(rep, indent=1, default=str))
    print(json.dumps({k: rep[k] for k in ('integrity',)} | {'sessions': {k: rep['sessions'][k] for k in ('tv', 'identical')},
                     'candidates': {k: rep['candidates'][k] for k in ('arca', 'tv', 'matched', 'identical')}, 'twins': {k: rep['twins'][k] for k in ('n', 'identical')}}, default=str))
    return rep


if __name__ == '__main__':
    main(Path(sys.argv[1]))
