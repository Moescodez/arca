#!/usr/bin/env python3
"""Pattern census parity: engineering verification of tradingview/pine/arca_pattern_census_v2.pine against
src/research/causal_patterns_v2.py. Not a trial; no outcomes are scored here.

    .venv/bin/python scripts/tradingview/pattern_census_parity.py reference              # MNQ dev bars -> expected census
    .venv/bin/python scripts/tradingview/pattern_census_parity.py compare EXPORT.csv     # owner-exported List of trades

- **Reference:** the admitted MNQ development binding, read through research_workbench.binding(). These dates were
  consumed by earlier studies. They are rebuilt into RTH 5-minute bars and passed through the Python lifecycle
  detector. Only counts, timestamps and levels are produced.
- **Compare:** match each Pine record to a Python event on (pattern, state, direction, armed time, resolved time).
  Report matches and each side's extras, by pattern. Differences are reported, never tuned away. TradingView's bars
  and ARCA's Massive bars can differ by a tick, as G1 parity showed.
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT/'reports/tradingview_packets/pattern_census_parity_v2'
ET = ZoneInfo('America/New_York')
WINDOW = ('2025-03-17', '2026-01-02')
SESSION_END = 975          # 16:15 ET, TradingView's MNQ1! RTH close
MARKET = 'mnq'
XAU = {'out': ROOT/'reports/tradingview_packets/pattern_census_parity_v2_xauusd', 'window': ('2024-11-11', '2025-12-31'),
       'compare': ('202502030000', '202512300000'), 'source': ROOT/'data/historical/massive_fx/XAUUSD/derived/XAUUSD_1m.csv.gz',
       'source_sha256': '1a51a93e3def32f2c88772bd62b82842dd7eb04103cb401c78c060c954eb94d3'}


def configure(market: str) -> None:
    """Switch the module to a market. MNQ is the default; XAUUSD uses DATA-MASSIVE_FX-XAUUSD-v2."""
    global OUT, WINDOW, COMPARE, MARKET
    if market == 'xauusd':
        OUT, WINDOW, COMPARE, MARKET = XAU['out'], XAU['window'], XAU['compare'], 'xauusd'


def reference_xauusd() -> dict:
    """XAUUSD reference from DATA-MASSIVE_FX-XAUUSD-v2. These are indicative, quote-built bars, and their "volume" is a
    quote count, so the RVOL and volume-ratio features are not comparable with OANDA's tick volume.
    - Sessions run 18:00-17:00 ET, labelled with the closing date (the TradingView census gold convention).
    - Only sessions up to 2025-12-31 (warm-up and development) are kept, and the protected window is checked first.
    - 5-minute bars are clock-aligned. A bar is built from whatever minutes exist, since TradingView prints a bar on any tick."""
    import pandas as pd
    from src.backtest import research_workbench as w
    from src.data_acquisition import protected
    from src.research.causal_patterns_v2 import VERSION, CensusDetector
    from src.research.pattern_census_reference import features, outcome
    from datetime import date
    protected.assert_permitted('XAUUSD', date.fromisoformat(WINDOW[0]), date.fromisoformat(WINDOW[1]))
    if w.sha(XAU['source']) != XAU['source_sha256']:
        raise SystemExit('XAUUSD source hash mismatch')
    f = pd.read_csv(XAU['source'], usecols=['session', 'ts_ms', 'et_wall', 'open', 'high', 'low', 'close', 'quote_count_v'])
    f = f[f.session.astype(str).between(*WINDOW)].copy()
    et = pd.to_datetime(f.et_wall.str[:19])
    f['m'] = et.dt.hour * 60 + et.dt.minute
    f['bucket'] = (f.ts_ms // 300000) * 300
    g = f.sort_values('ts_ms').groupby(['session', 'bucket'])
    b5 = g.agg(open=('open', 'first'), high=('high', 'max'), low=('low', 'min'), close=('close', 'last'), volume=('quote_count_v', 'sum'),
               m=('m', 'min')).reset_index().sort_values('bucket')
    b5['m'] = b5.m - b5.m % 5
    det = CensusDetector(or_start=-1, or_end=-1)
    bars = [{'session': str(r.session), 'end_utc': int(r.bucket) + 300, 'minute': int(r.m), 'open': float(r.open), 'high': float(r.high),
             'low': float(r.low), 'close': float(r.close), 'volume': float(r.volume)} for r in b5.itertuples()]
    for bar in bars:
        det.add_bar(bar)
    det.add_bar({'session': 'END', 'end_utc': 2**40, 'minute': 0, 'open': 0., 'high': 0., 'low': 0., 'close': 0.})
    feats = features(bars, lambda x: ((x['minute'] + 1440 - 1080) % 1440) // 5)
    at = {bar['end_utc']: i for i, bar in enumerate(bars)}
    ev = []
    for e in det.events:
        if e.session == 'END':
            continue
        ia, ir = at[e.armed_utc], at[e.resolved_utc]
        rec = {'pattern': _name(e), 'state': e.state, 'direction': e.direction, 'armed': _t(e.armed_utc), 'resolved': _t(e.resolved_utc),
               'breakout': e.breakout, 'invalidation': e.invalidation, 'target': e.target, 'session': e.session,
               'F': {k: v for k, v in feats[ia].items() if k != 'atr'}}
        if e.state == 'CONFIRMED':
            rec['G'] = {k: v for k, v in feats[ir].items() if k != 'atr'}
            rec['O'] = outcome(bars, ir, e.direction, e.invalidation, e.target, feats[ir]['atr'])
        ev.append(rec)
    by = {}
    for (pt, st), n in Counter((x['pattern'], x['state']) for x in ev).items():
        by.setdefault(pt, {})[st] = n
    rep = {'kind': 'ENGINEERING_PARITY_REFERENCE_NOT_A_TRIAL', 'market': 'XAUUSD', 'detector': VERSION, 'window': WINDOW,
           'source': 'DATA-MASSIVE_FX-XAUUSD-v2', 'source_sha256': XAU['source_sha256'], 'sessions': int(b5.session.nunique()),
           'bars5': len(bars), 'armed_total': det.armed_total, 'events': len(ev), 'by_pattern': dict(sorted(by.items())), 'records': ev,
           'bars': [{'t': _t(bar['end_utc']), 'o': bar['open'], 'h': bar['high'], 'l': bar['low'], 'c': bar['close'], 'v': bar['volume'],
                     'atr': feats[i]['atr'], 'F': {k: v for k, v in feats[i].items() if k != 'atr'}} for i, bar in enumerate(bars)]}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/'reference.json').write_text(json.dumps(rep, default=str))
    return rep


def _t(utc: int) -> str:
    return datetime.fromtimestamp(utc, timezone.utc).astimezone(ET).strftime('%Y%m%d%H%M')


def _name(e) -> str:
    if e.pattern in ('SWEEP_REVERSAL', 'BREAKOUT_RETEST'):
        return f"{e.pattern}_{e.extra.get('level')}"
    return e.pattern


def reference() -> dict:
    import pandas as pd
    from src.backtest import research_workbench as w
    from src.data_acquisition import protected
    from src.research.causal_patterns_v2 import VERSION, CensusDetector
    b = w.binding()
    if w.sha(ROOT/b['snapshot']) != b['sha256']:
        raise SystemExit('Snapshot hash mismatch')
    protected.assert_permitted('MNQ', datetime.fromisoformat(WINDOW[0]).date(), datetime.fromisoformat(WINDOW[1]).date())
    # TradingView's MNQ1! "regular trading hours" run 09:30-16:15 ET (run 1a0861ad: bars at 16:00-16:10), while the
    # admitted snapshot holds 09:30-16:00. The reference therefore reads the binding's own source file (sha-checked;
    # it covers only the development dates 2025-03-17..2026-01-02) and keeps 09:30-16:15. The 16:00-16:15 minutes are
    # outside the admission check and are used here for engineering parity only.
    src = ROOT/b['source']
    if w.sha(src) != b['source_sha256']:
        raise SystemExit('Source hash mismatch')
    f = pd.read_csv(src)
    f = f[f.session_end_date.astype(str).between(*WINDOW)].copy()
    # Early-close sessions (2025-07-03, 2025-12-24) are excluded from admission but present on TradingView's chart, so the
    # parity reference keeps every scheduled session (run 1a0861ad: TradingView-only records on 12-24 and 12-26).
    f = f[f.session_end_date.astype(str).isin(set(b['scheduled_sessions']))]
    f['bar_start_utc'] = pd.to_datetime(f.timestamp_utc, utc=True)
    et = f.bar_start_utc.dt.tz_convert('America/New_York')
    f['m'] = et.dt.hour * 60 + et.dt.minute
    f = f[(f.m >= 570) & (f.m < SESSION_END) & (et.dt.date.astype(str) == f.session_end_date.astype(str))]
    f['slot'] = (f.m - 570) // 5
    f['utc'] = (pd.to_datetime(f.bar_start_utc, utc=True) - pd.Timestamp('1970-01-01', tz='UTC')) // pd.Timedelta(seconds=1)
    g = f.groupby([f.session_end_date.astype(str), 'slot'])
    bars5 = g.agg(open=('open', 'first'), high=('high', 'max'), low=('low', 'min'), close=('close', 'last'), volume=('volume', 'sum'),
                  n=('close', 'size'), start=('utc', 'min'), m=('m', 'min')).reset_index()
    bars5 = bars5[bars5.n == 5].sort_values('start')
    from src.research.pattern_census_reference import features, outcome
    det = CensusDetector()
    bars = [{'session': r.session_end_date, 'end_utc': int(r.start) + 300, 'minute': int(r.m), 'open': float(r.open), 'high': float(r.high),
             'low': float(r.low), 'close': float(r.close), 'volume': float(r.volume)} for r in bars5.itertuples()]
    for bar in bars:
        det.add_bar(bar)
    feats = features(bars, lambda x: x['minute'] // 5 % 288)
    at = {bar['end_utc']: i for i, bar in enumerate(bars)}
    per_bar = Counter()
    det.add_bar({'session': 'END', 'end_utc': 2**40, 'minute': 570, 'open': 0., 'high': 0., 'low': 0., 'close': 0.})   # closes the last session
    ev = []
    for e in det.events:
        if e.session == 'END':
            continue
        ia, ir = at[e.armed_utc], at[e.resolved_utc]
        rec = {'pattern': _name(e), 'state': e.state, 'direction': e.direction, 'armed': _t(e.armed_utc), 'resolved': _t(e.resolved_utc),
               'breakout': e.breakout, 'invalidation': e.invalidation, 'target': e.target, 'session': e.session,
               'F': {k: v for k, v in feats[ia].items() if k != 'atr'}}
        if e.state == 'CONFIRMED':
            rec['G'] = {k: v for k, v in feats[ir].items() if k != 'atr'}
            rec['O'] = outcome(bars, ir, e.direction, e.invalidation, e.target, feats[ir]['atr'])
        ev.append(rec)
        per_bar[rec['resolved']] += 1
    counts = Counter((e['pattern'], e['state']) for e in ev)
    by = {}
    for (p, s), n in counts.items():
        by.setdefault(p, {})[s] = n
    rep = {'kind': 'ENGINEERING_PARITY_REFERENCE_NOT_A_TRIAL', 'detector': VERSION, 'window': WINDOW, 'snapshot_sha256': b['sha256'],
           'sessions': int(bars5.session_end_date.nunique()), 'bars5': int(len(bars5)), 'armed_total': det.armed_total,
           'events': len(ev), 'by_pattern': dict(sorted(by.items())),
           'max_records_resolved_on_one_bar': max(per_bar.values()) if per_bar else 0, 'records': ev,
           'bars': [{'t': _t(bar['end_utc']), 'o': bar['open'], 'h': bar['high'], 'l': bar['low'], 'c': bar['close'], 'v': bar['volume'],
                     'atr': feats[i]['atr'], 'F': {k: v for k, v in feats[i].items() if k != 'atr'}} for i, bar in enumerate(bars)]}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/'reference.json').write_text(json.dumps(rep, indent=1, default=str))
    return rep


def parse(path: Path) -> list[dict]:
    rows = list(csv.DictReader(path.open(encoding='utf-8-sig')))
    out = []
    for r in rows:
        if not r.get('Type', '').lower().startswith('entry'):
            continue
        sig = r.get('Signal', '')
        if not sig.startswith('PC2|') or '|P=BAR|' in sig:
            continue
        parts = sig.split('|')
        kv = dict(x.split('=', 1) for x in parts[1:] if '=' in x)
        num = lambda x: None if x in (None, 'na', '') else float(x)
        feat = lambda x: {k[:2] if k[:2] in ('rv', 'vr', 'rs', 'vw', 'vs', 'ea', 'es', 'ap') else k[:1]: num(k[2:] if k[:2] in ('rv', 'vr', 'rs', 'vw', 'vs', 'ea', 'es', 'ap') else k[1:])
                          for k in x.split(',')} if x else None
        o = None
        if 'O' in kv:
            f = kv['O'].split(',')
            o = {'why': f[0], 'first': f[1], 'first_n': int(f[2]), 'h6': None if f[3] == 'h6na' else int(f[3][2:]),
                 'h12': None if f[4] == 'h12na' else int(f[4][3:]), 'mfe': num(f[5][3:]), 'mae': num(f[6][3:]), 'n': int(f[7][1:])}
            if len(f) >= 10:                     # census v3: entry close and exit close
                o['c'], o['x'] = num(f[8][1:]), num(f[9][1:])
        out.append({'seq': int(kv['N']), 'terminated': parts[-1] == 'E', 'pattern': kv['P'], 'state': kv['S'], 'direction': int(kv['D']),
                    'armed': kv['A'], 'resolved': kv['R'], 'breakout': num(kv.get('B')), 'invalidation': num(kv.get('I')),
                    'target': num(kv.get('T')), 'F': feat(kv.get('F')), 'G': feat(kv.get('G')), 'O': o, 'raw': sig})
    return out


# Compared window. Records armed from the first evaluation session (Python indicators warmed on the 20 warm-up sessions)
# and resolved by 2025-12-29, so the final sessions' markers (filled on the next bar) cannot fall outside the run.
COMPARE = ('202504140000', '202512300000')


def all_seqs(path: Path) -> list[int]:
    """Sequence numbers of every census record in the export, bar-audit records included."""
    out = []
    for r in csv.DictReader(path.open(encoding='utf-8-sig')):
        sig = r.get('Signal', '')
        if r.get('Type', '').lower().startswith('entry') and sig.startswith('PC2|N='):
            out.append(int(sig.split('|')[1][2:]))
    return out


def bar_audit(path: Path) -> list[dict]:
    """TradingView's own values at owner-listed bar times, set beside ARCA's bar and its Python-mirrored indicators."""
    ref = json.loads((OUT/'reference.json').read_text())
    bars = {b['t']: b for b in ref.get('bars', [])}
    out = []
    for r in csv.DictReader(path.open(encoding='utf-8-sig')):
        sig = r.get('Signal', '')
        if r.get('Type', '').lower().startswith('entry') and '|P=BAR|' in sig:
            kv = dict(x.split('=', 1) for x in sig.split('|')[1:] if '=' in x)
            out.append({'t': kv['A'], 'tv': {k: kv[k] for k in ('O', 'H', 'L', 'C', 'V', 'X', 'F')}, 'arca': bars.get(kv['A'])})
    return out


def compare(path: Path, window=None) -> dict:
    window = window or COMPARE
    ref_path = OUT/'reference.json'
    ref = json.loads(ref_path.read_text()) if ref_path.exists() else (reference_xauusd() if MARKET == 'xauusd' else reference())
    tv_all = parse(path)
    twins_all = [r for r in tv_all if r['pattern'].startswith('RAND_')]
    tv_all = [r for r in tv_all if not r['pattern'].startswith('RAND_')]
    inside = lambda e: window[0] <= e['armed'] and e['resolved'] < window[1]
    tv = [r for r in tv_all if inside(r)]
    ref = {**ref, 'records': [r for r in ref['records'] if inside(r)]}
    key = lambda e: (e['pattern'], e['state'], e['direction'], e['armed'], e['resolved'])
    a, b = Counter(map(key, ref['records'])), Counter(map(key, tv))
    both, aonly, bonly = a & b, a - b, b - a
    per = {}
    for k, n in both.items():
        per.setdefault(k[0], [0, 0, 0])[0] += n
    for k, n in aonly.items():
        per.setdefault(k[0], [0, 0, 0])[1] += n
    for k, n in bonly.items():
        per.setdefault(k[0], [0, 0, 0])[2] += n
    seqs = sorted(all_seqs(path))
    integrity = {'records': len(tv), 'seq_min': seqs[0] if seqs else None, 'seq_max': seqs[-1] if seqs else None,
                 'missing_seq': sorted(set(range(seqs[0], seqs[-1] + 1)) - set(seqs))[:50] if seqs else [],
                 'duplicate_seq': len(seqs) - len(set(seqs)), 'unterminated': sum(not r['terminated'] for r in tv_all),
                 'compared_window': window}
    fields = field_diffs(ref['records'], tv)
    twin_report = verify_twins(twins_all, tv_all, ref, window) if twins_all else None
    rep = {'kind': 'ENGINEERING_PARITY_NOT_A_TRIAL', 'export_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
           'integrity': integrity, 'fields': fields, 'twins': twin_report,
           'arca_records': sum(a.values()), 'tv_records': len(tv), 'matched': sum(both.values()),
           'by_pattern': {p: {'matched': v[0], 'arca_only': v[1], 'tv_only': v[2]} for p, v in sorted(per.items())},
           'arca_only_sample': [list(k) for k in list(aonly)[:25]], 'tv_only_sample': [list(k) for k in list(bonly)[:25]]}
    (OUT/'comparison.json').write_text(json.dumps(rep, indent=1))
    return rep


def verify_twins(twins, originals, ref, window):
    """Census v3 random twins:
    - (1) Accounting: one twin, scored or DROPPED, per CONFIRMED original whose stop and target distances are positive.
    - (2) Each scored twin is re-scored on ARCA's bars from its start bar, with its recorded stop and target, and compared
      field by field with TradingView's scoring."""
    from src.research.pattern_census_reference import outcome
    bars = ref.get('bars', [])
    at = {b['t']: i for i, b in enumerate(bars)}
    orig_conf = [r for r in originals if r['state'] == 'CONFIRMED']
    scored = [t for t in twins if t['state'] == 'CONFIRMED']
    dropped = [t for t in twins if t['state'] == 'DROPPED']
    eligible = [r for r in orig_conf if r['O'] and r['O'].get('c') is not None and r['invalidation'] is not None and r['target'] is not None
                and abs(r['O']['c'] - r['invalidation']) > 0 and abs(r['target'] - r['O']['c']) > 0]
    agree, compared, start_close_ok, examples = 0, 0, 0, []
    for t in scored:
        if not (window[0] <= t['armed'] and t['resolved'] < window[1]) or t['resolved'] not in at:
            continue
        i = at[t['resolved']]
        compared += 1
        bars_s = [{'session': x.get('session', x['t'][:8]), 'open': x['o'], 'high': x['h'], 'low': x['l'], 'close': x['c']} for x in bars[i:i + 300]]
        sess = bars[i].get('session')
        if sess is None:
            from datetime import datetime, timedelta
            key = lambda x: x['t'][:8] if MARKET == 'mnq' else (datetime.strptime(x['t'], '%Y%m%d%H%M') - timedelta(minutes=5) + timedelta(hours=6)).strftime('%Y%m%d')
            for x, b in zip(bars[i:i + 300], bars_s):
                b['session'] = key(x)
        start_close_ok += abs(bars[i]['c'] - (t['O'] or {}).get('c', float('nan'))) <= TOL['level']
        o = outcome(bars_s, 0, t['direction'], t['invalidation'], t['target'], bars[i]['atr'])
        same = all(o[k] == t['O'][k] for k in ('why', 'first', 'first_n', 'h6', 'h12', 'n'))
        agree += same
        if not same and len(examples) < 100:
            examples.append({'twin': t['pattern'], 'start': t['resolved'], 'arca': {k: o[k] for k in ('first', 'first_n', 'h12', 'n')},
                             'tv': {k: t['O'][k] for k in ('first', 'first_n', 'h12', 'n')}})
    return {'twins_scored': len(scored), 'twins_dropped': len(dropped), 'originals_confirmed': len(orig_conf),
            'originals_twin_eligible': len(eligible), 'accounting_ok': len(scored) + len(dropped) == len(eligible),
            'rescored_in_window': compared, 'rescored_agree': agree, 'start_close_matches_arca_bar': start_close_ok, 'examples': examples}


TOL = {'rv': .02, 'vr': .02, 'r': .2, 'rs': .2, 'vw': .02, 'vs': .02, 'es': .02, 'ap': 1.5, 'mfe': .02, 'mae': .02, 'level': .26}


def field_diffs(ref_records, tv):
    """For matched records: levels, F, G and O compared field by field. Every difference beyond rounding is listed by field."""
    key = lambda e: (e['pattern'], e['state'], e['direction'], e['armed'], e['resolved'])
    tvmap = {}
    for r in tv:
        tvmap.setdefault(key(r), []).append(r)
    stats, examples = {}, {}
    for e in ref_records:
        r = (tvmap.get(key(e)) or [None])[0]
        if r is None:
            continue
        pairs = [('level_' + k, e.get(k), r.get(k), TOL['level']) for k in ('breakout', 'invalidation', 'target')]
        for blk in ('F', 'G'):
            if e.get(blk) and r.get(blk):
                pairs += [(f'{blk}.{k}', e[blk].get(k), r[blk].get(k), TOL.get(k, 0)) for k in ('rv', 'vr', 'r', 'rs', 'vw', 'vs', 'ea', 'es', 'ap', 'm')]
        if e.get('O') and r.get('O'):
            pairs += [(f'O.{k}', e['O'][k], r['O'][k], TOL.get(k, 0)) for k in ('why', 'first', 'first_n', 'h6', 'h12', 'mfe', 'mae', 'n')]
            if 'c' in r['O'] and 'c' in e['O']:
                pairs += [(f'O.{k}', e['O'][k], r['O'][k], TOL['level']) for k in ('c', 'x')]
        for name, x, y, tol in pairs:
            st = stats.setdefault(name, {'compared': 0, 'within': 0, 'both_na': 0, 'one_na': 0})
            if x is None and y is None:
                st['both_na'] += 1
                continue
            if x is None or y is None:
                st['one_na'] += 1
                ok = False
            else:
                st['compared'] += 1
                ok = (abs(float(x) - float(y)) <= tol + 1e-9) if isinstance(x, (int, float)) and not isinstance(x, bool) else x == y
                st['within'] += ok
            if not ok:
                examples.setdefault(name, []).append({'key': key(e), 'arca': x, 'tv': y}) if len(examples.get(name, [])) < 10 else None
    return {'by_field': stats, 'examples': examples}


if __name__ == '__main__':
    if '--market' in sys.argv:
        i = sys.argv.index('--market')
        configure(sys.argv[i + 1])
        del sys.argv[i:i + 2]
    if len(sys.argv) >= 2 and sys.argv[1] == 'reference':
        r = reference_xauusd() if MARKET == 'xauusd' else reference()
        print(json.dumps({k: r.get(k) for k in ('window', 'sessions', 'bars5', 'armed_total', 'events', 'max_records_resolved_on_one_bar')}, indent=1))
        print(json.dumps(r['by_pattern'], indent=1))
    elif len(sys.argv) == 3 and sys.argv[1] == 'audit':
        for row in bar_audit(Path(sys.argv[2])):
            tvv, ar = row['tv'], row['arca'] or {}
            diffs = [f"{k}:{tvv[K]}vs{ar.get(k)}" for k, K in (('o', 'O'), ('h', 'H'), ('l', 'L'), ('c', 'C'), ('v', 'V'))
                     if ar and abs(float(tvv[K]) - float(ar.get(k) or 0)) > 1e-6]
            print(row['t'], 'SAME_BAR' if not diffs else 'DIFF ' + ' '.join(diffs), '| atr tv', tvv['X'][:8], 'arca', round(ar.get('atr') or 0, 4))
    elif len(sys.argv) == 3 and sys.argv[1] == 'compare':
        r = compare(Path(sys.argv[2]))
        print(json.dumps({k: r[k] for k in ('integrity', 'arca_records', 'tv_records', 'matched', 'by_pattern')}, indent=1))
        print(json.dumps({k: v for k, v in r['fields']['by_field'].items()}, indent=1))
    else:
        raise SystemExit(__doc__)
