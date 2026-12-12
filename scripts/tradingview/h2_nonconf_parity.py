#!/usr/bin/env python3
"""Verify arca_h2_nonconfirmation_v1.pine (engineering, not a trial).

    .venv/bin/python scripts/tradingview/h2_nonconf_parity.py index EXPORT.csv   # MNQ vs MES 2025, against ARCA bars
    .venv/bin/python scripts/tradingview/h2_nonconf_parity.py gold EXPORT.csv    # XAU vs XAG, against TradingView's own bar audit

- **index:** ARCA MNQ and MES development bars (bindings in reports/futures/trade_first/micro_extension_v1/DATA_BINDINGS.json,
  source files sha-checked), 09:30-16:15 ET, 5-minute bars built only from complete minutes. Tests logic and feed.
- **gold:** ARCA holds no XAGUSD bars, so the mirror runs on the K=B bar-audit records exported by the same run. Tests the
  logic only, not the feed.
- Compared: NC and CF events (side, bar, stop), skips, entry, target, exit reason and R; twins re-simulated from their
  recorded entry bar and distances.
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research.h2_nonconf_exec import events, trade, twin  # noqa: E402

OUT = ROOT/'reports/tradingview_packets/h2_nonconf_parity_v1'
BINDINGS = ROOT/'reports/futures/trade_first/micro_extension_v1/DATA_BINDINGS.json'
WINDOW_IDX = ('20250317', '20251231')


def calendar_lists():
    pine = (ROOT/'tradingview/pine/arca_h2_nonconfirmation_v1.pine').read_text()
    get = lambda name: frozenset(pine.split(f'string {name} = "', 1)[1].split('"', 1)[0].split(','))
    return get('NFD'), get('HOL')


def parse(path):
    out, seqs, unterminated = [], [], 0
    for r in csv.DictReader(open(path, encoding='utf-8-sig')):
        sig = r.get('Signal', '')
        if not (r.get('Type', '').lower().startswith('entry') and sig.startswith('H2N|')):
            continue
        parts = sig.split('|')
        unterminated += parts[-1] != 'E'
        kv = dict(x.split('=', 1) for x in parts[1:] if '=' in x)
        seqs.append(int(kv['N']))
        num = lambda k: None if kv.get(k) in (None, 'na', 'NaN', '') else float(kv[k])
        if kv['K'] == 'B':
            out.append({'kind': 'B', 't': kv['t'], 'o': num('o'), 'h': num('h'), 'l': num('l'), 'c': num('c'), 'qh': num('qh'), 'ql': num('ql')})
        else:
            out.append({'kind': kv['K'], 'pat': kv['P'], 'd': int(kv['D']), 'sig': kv.get('S'), 'reason': kv.get('XR'), 'entry': num('EP'), 'stop': num('SP'),
                        'tgt': num('TP'), 'exit': num('XP'), 'R': num('R'), 'xt': kv.get('XT'), 'pair': kv.get('Q'), 'F': kv.get('F', '')})
    return out, seqs, unterminated


def arca_index_bars():
    import pandas as pd
    from src.data_acquisition import protected
    b = json.loads(BINDINGS.read_text())
    frames = {}
    for prod in ('MNQ', 'MES'):
        info = b[prod]
        if info.get('backtest_permitted') is not True:
            raise SystemExit(f'{prod} binding not admitted')
        src = ROOT/info['source']
        if hashlib.sha256(src.read_bytes()).hexdigest() != info['source_sha256']:
            raise SystemExit(f'{prod} source hash mismatch')
        protected.assert_permitted(prod, datetime(2025, 3, 17).date(), datetime(2025, 12, 31).date())
        f = pd.read_csv(src)
        f = f[f.session_end_date.astype(str).between('2025-03-17', '2025-12-31')].copy()
        f['ts'] = pd.to_datetime(f.timestamp_utc, utc=True)
        et = f.ts.dt.tz_convert('America/New_York')
        f['m'] = et.dt.hour * 60 + et.dt.minute
        f = f[(f.m >= 570) & (f.m < 975) & (et.dt.date.astype(str) == f.session_end_date.astype(str))]
        f['slot_start'] = et.dt.floor('5min')
        g = f.groupby('slot_start').agg(o=('open', 'first'), h=('high', 'max'), l=('low', 'min'), c=('close', 'last'), n=('close', 'size'))
        frames[prod] = g[g.n == 5]
    p, q = frames['MNQ'], frames['MES']
    bars = []
    for ts, r in p.iterrows():
        qr = q.loc[ts] if ts in q.index else None
        bars.append({'t': (ts + pd.Timedelta(minutes=5)).strftime('%Y%m%d%H%M'), 'o': float(r.o), 'h': float(r.h), 'l': float(r.l), 'c': float(r.c),
                     'qh': None if qr is None else float(qr.h), 'ql': None if qr is None else float(qr.l)})
    return bars


def close(a, b, tol):
    return (a is None and b is None) or (a is not None and b is not None and abs(a - b) <= tol)


def main(family, path):
    recs, seqs, unterminated = parse(path)
    s = sorted(seqs)
    integrity = {'records': len(s), 'missing': len(set(range(s[0], s[-1] + 1)) - set(s)) if s else None, 'dups': len(s) - len(set(s)), 'unterminated': unterminated}
    nfd, hol = calendar_lists()
    if family == 'index':
        bars, tick, cost = arca_index_bars(), .25, .225
        inside = lambda t: t and WINDOW_IDX[0] <= t[:8] <= WINDOW_IDX[1]
    else:
        bars = sorted([r for r in recs if r['kind'] == 'B'], key=lambda r: r['t'])
        tick, cost = .001, .30
        first = bars[0]['t'] if bars else ''
        inside = lambda t: bool(t) and t >= first
    at = {b['t']: i for i, b in enumerate(bars)}
    evs = events(bars, family, nfd, hol, tick=tick)
    arca = {}
    for e in evs:
        res = trade(bars, e, family, tick=tick, cost=cost)
        arca[(e['pat'], e['d'], e['sig'])] = {**res, 'stop': e['stop']}
    tv = {(r['pat'], r['d'], r['sig']): r for r in recs if r['kind'] == 'C' and inside(r['sig'])}
    arca = {k: v for k, v in arca.items() if inside(k[2])}
    both = set(arca) & set(tv)
    tol = tick / 2
    same_n, rows = 0, []
    for k in sorted(both):
        a, t = arca[k], tv[k]
        same = a['reason'] == t['reason'] and close(a.get('stop'), t['stop'], tol) and close(a.get('entry'), t['entry'], tol) and \
            (a['R'] is None) == (t['R'] is None) and (a['R'] is None or abs(a['R'] - t['R']) < 1e-3)
        same_n += same
        if not same:
            rows.append({'key': k, 'arca': {x: a.get(x) for x in ('reason', 'entry', 'stop', 'tgt', 'exit', 'R')}, 'tv': {x: t[x] for x in ('reason', 'entry', 'stop', 'tgt', 'exit', 'R')}})
    tw = [r for r in recs if r['kind'] == 'T' and r['reason'] != 'DROPPED' and inside(r['sig'])]
    t_same, t_rows = 0, []
    for r in tw:
        i = at.get(r['sig'])
        if i is None or i + 1 >= len(bars):
            t_rows.append({'twin': r['pair'], 'start': r['sig'], 'arca': 'bar missing'})
            continue
        sim = twin(bars, i + 1, r['d'], abs(r['entry'] - r['stop']), abs(r['tgt'] - r['entry']), family, tick=tick, cost=cost)
        same = close(sim['entry'], r['entry'], tol) and sim['reason'] == r['reason'] and (sim['R'] is None or (r['R'] is not None and abs(sim['R'] - r['R']) < 1e-3))
        t_same += same
        if not same:
            t_rows.append({'twin': r['pair'], 'start': r['sig'], 'arca': {x: sim.get(x) for x in ('reason', 'entry', 'R')}, 'tv': {x: r[x] for x in ('reason', 'entry', 'R')}})
    rep = {'kind': 'ENGINEERING_PARITY_NOT_A_TRIAL', 'family': family, 'reference': 'ARCA MNQ/MES bindings' if family == 'index' else 'TradingView bar audit (logic only)',
           'integrity': integrity, 'bars': len(bars),
           'events': {'arca': len(arca), 'tv': len(tv), 'matched': len(both), 'identical': same_n, 'arca_only': sorted(set(arca) - set(tv))[:30],
                      'tv_only': sorted(set(tv) - set(arca))[:30], 'by_pattern_tv': dict(Counter(k[0] for k in tv)), 'differences': rows[:40]},
           'twins': {'n': len(tw), 'identical': t_same, 'differences': t_rows[:30]},
           'reasons_tv': dict(Counter(r['kind'] + ':' + (r.get('reason') or '') for r in recs if r['kind'] != 'B')),
           'checked_at': datetime.now(timezone.utc).isoformat()}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/f'comparison_{family}.json').write_text(json.dumps(rep, indent=1, default=str))
    print(json.dumps({'integrity': integrity, 'bars': len(bars), 'events': {k: rep['events'][k] for k in ('arca', 'tv', 'matched', 'identical')},
                      'twins': {k: rep['twins'][k] for k in ('n', 'identical')}}, default=str))
    return rep


if __name__ == '__main__':
    main(sys.argv[1], Path(sys.argv[2]))
