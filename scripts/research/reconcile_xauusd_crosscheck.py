#!/usr/bin/env python3
"""Reconcile every disagreement of TV-XAUUSD-G1-CROSSCHECK-v1 run b1ace7cc (descriptive; the verdict is unchanged).

For each disagreeing session, G1's signal search is re-run on ARCA's own Massive 5-minute bars but with TradingView's
Asia high/low and ATR20 (read from TradingView's trade tags). If that reproduces TradingView's signal (or its absence),
the disagreement is explained by the two feeds' different Asia levels; otherwise it comes from different bar closes.
Also reports, per session, the minute that set each side's Asia extreme and whether it fell in the 18:00-18:15 ET
reopen after the daily break.
"""
import csv
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import pandas as pd  # noqa: E402
from src.research import g1_parity as gp, g1_xauusd_crosscheck as xc  # noqa: E402
from src.backtest.gold.session_engine import ET, LON, at  # noqa: E402

JOB = 'b1ace7cc24fd46f484953c66085c1aac'
F = ROOT/'reports/futures/native_workflow'/JOB
OUT = ROOT/'reports/research/tradingview_g1_parity/xauusd_reconciliation.json'
TICK, MS5 = 0.1, 300_000


def signal(bars, s, hi, lo):
    a08, a10 = at(s, '08:00', LON) // 10**6, at(s, '10:00', LON) // 10**6
    for b in bars[(bars.start5 > a08) & (bars.start5 + MS5 <= a10)].itertuples():
        d = 1 if b.close >= hi + TICK - 1e-9 else -1 if b.close <= lo - TICK + 1e-9 else 0
        if d:
            return d, int(b.start5 + MS5)
    return 0, None


def main():
    tv = {s['session']: s for s in gp.signals_from_export(list(csv.DictReader(io.StringIO((F/'native-trades.csv').read_bytes().decode('utf-8-sig')))))}
    ref = xc.reference()
    arca = {s['session']: s for s in ref['signals']}
    p = json.loads((F/'parity.json').read_text())
    timing = [r['session'] for r in p['rows'] if not r['signal_end_match']]
    sessions = sorted(set(timing) | set(p['missing']) | set(p['extra']))
    df = pd.concat([c[c.session.isin(sessions)] for c in pd.read_csv(ROOT/'data/historical/massive_fx/XAUUSD/derived/XAUUSD_1m.csv.gz',
                    usecols=['session', 'ts_ms', 'et_wall', 'high', 'low', 'close'], chunksize=200_000)])
    rows = []
    for s in sessions:
        g = df[df.session == s].sort_values('ts_ms').copy()
        g['start5'] = g.ts_ms - g.ts_ms % MS5
        bars = g.groupby('start5').agg(high=('high', 'max'), low=('low', 'min'), close=('close', 'last')).reset_index()
        so, a07 = at(s, '18:00', ET, -1) // 10**6, at(s, '07:00', LON) // 10**6
        asia = g[(g.ts_ms >= so) & (g.ts_ms < a07)]
        reopen_end = so + 15 * 60_000
        hi_row, lo_row = asia.loc[asia.high.idxmax()], asia.loc[asia.low.idxmin()]
        a, t = arca.get(s), tv.get(s)
        kind = 'timing' if s in timing else 'arca_only' if s in p['missing'] else 'tv_only'
        row = {'session': s, 'kind': kind,
               'arca': {k: a[k] for k in ('direction', 'signal_end', 'asia_high', 'asia_low')} if a else ref and None,
               'tv': {k: t[k] for k in ('direction', 'signal_end', 'asia_high', 'asia_low', 'atr20')} if t else None,
               'massive_asia_high_at': hi_row.et_wall, 'massive_asia_low_at': lo_row.et_wall,
               'extreme_in_reopen': bool(hi_row.ts_ms < reopen_end or lo_row.ts_ms < reopen_end)}
        if t:
            d, se = signal(bars, s, t['asia_high'], t['asia_low'])
            row['arca_bars_with_tv_levels'] = {'direction': d, 'signal_end_ms': se}
            row['explained_by_levels'] = (d == t['direction'] and se == t['signal_end_ms'])
        else:   # TradingView did not trade: does ARCA's bar series still signal with ARCA's levels? (yes by construction)
            row['explained_by_levels'] = None
        rows.append(row)
    expl = [r for r in rows if r['explained_by_levels']]
    out = {'job': JOB, 'verdict_unchanged': p['verdict'], 'agreement': p['agreement'], 'disagreements': len(rows),
           'explained_by_asia_levels': len(expl), 'with_reopen_extreme': sum(r['extreme_in_reopen'] for r in rows), 'rows': rows}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=1, default=str))
    for r in rows:
        print(f"{r['session']} {r['kind']:9} levels-explain={r['explained_by_levels']} reopen-extreme={r['extreme_in_reopen']} "
              f"hi@{r['massive_asia_high_at'][11:16]} lo@{r['massive_asia_low_at'][11:16]}")
    print(json.dumps({k: out[k] for k in ('disagreements', 'explained_by_asia_levels', 'with_reopen_extreme')}))


if __name__ == '__main__':
    main()
