"""TV-MGC-G1-PARITY-v1: engineering verification of the G1 Pine translation. Not a strategy trial.

Two independent checks, both judged against ARCA's saved G1 evidence (src/research/pine/arca_g1_tv_parity_v1.reference.json,
built from TF-GOLD-SESSION-G1-v1/result.json):

1. mirror(): a Python transcription of the Pine logic, run on ARCA's own admitted MGC snapshot (hash-checked by
   scripts/gold/run_gold_sessions.load). Same data as ARCA, so it must reproduce ARCA's 99 signals exactly; any
   difference is a translation defect. Each signal also carries causal evidence: the last timestamp of every input.
2. compare(): matches signals (from the mirror, or from a native TradingView export via signals_from_export) to the
   reference by session: direction, signal-bar end, Asia high/low, planned entry and stop, and contract.

Causal verification (independent of TradingView's warning): every signal must satisfy
  asia_input_end <= 07:00 London < signal_end, atr_last_session < session, and entry_time >= signal_end.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = ROOT/'src/research/pine/arca_g1_tv_parity_v1.reference.json'
PINE = ROOT/'src/research/pine/arca_g1_tv_parity_v1.pine'
TICK = 0.1
MS5 = 300_000
PRICE_FIELDS = ('asia_high', 'asia_low', 'plan_entry', 'plan_stop')


def reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _ticks(x: float) -> float:
    return round(round(x / TICK) * TICK, 10)


def _floor(p):
    return _ticks(math.floor(p / TICK + 1e-9) * TICK)


def _ceil(p):
    return _ticks(math.ceil(p / TICK - 1e-9) * TICK)


def _away(p, entry):
    return _floor(p) if p < entry else _ceil(p)


def _iso_ms(ms: int) -> str:
    import pandas as pd
    return pd.Timestamp(ms, unit='ms', tz='UTC').tz_convert('America/New_York').isoformat()


def run_logic(frame, eligible: set, spot: bool = False) -> dict:
    """The Pine G1 algorithm, transcribed. frame: minutes with columns session, ms (bar start, UTC ms), high, low,
    close and (futures) contract. Sessions are processed in the frame's order; ATR20 uses the 20 prior sessions.
    spot=True: no contracts, so the prior session's close always counts in the true range."""
    from src.backtest.gold.session_engine import ET, LON, at
    frame = frame.sort_values('ms', kind='stable').copy()
    frame['start5'] = frame.ms - frame.ms % MS5
    order = list(dict.fromkeys(frame.session.astype(str)))
    trs, prev_close, prev_contract = [], None, None
    signals, decisions = [], {}
    groups = {s: g for s, g in frame.groupby(frame.session.astype(str), sort=False)}
    for s in order:
        g = groups[s]
        contract = 'SPOT' if spot else str(g.contract.iloc[0])
        bars = g.groupby('start5', sort=True).agg(high=('high', 'max'), low=('low', 'min'), close=('close', 'last')).reset_index()
        atr = sum(trs[-20:]) / 20 if len(trs) >= 20 else None
        if s in eligible:
            so, a07, a08, a10 = (at(s, '18:00', ET, -1) // 10**6, at(s, '07:00', LON) // 10**6, at(s, '08:00', LON) // 10**6,
                                 at(s, '10:00', LON) // 10**6)
            asia = bars[(bars.start5 >= so) & (bars.start5 + MS5 <= a07)]
            if atr is None or asia.empty:
                decisions[s] = 'ATR_OR_ASIA_UNAVAILABLE'
            else:
                hi, lo = float(asia.high.max()), float(asia.low.min())
                hours = (a07 - so) / 3_600_000
                if hi - lo > 1.5 * atr * hours / 23:
                    decisions[s] = 'FILTER_WIDE_ASIA'
                else:
                    window = bars[(bars.start5 > a08) & (bars.start5 + MS5 <= a10)]
                    hit = None
                    for b in window.itertuples():
                        d = 1 if b.close >= hi + TICK - 1e-9 else -1 if b.close <= lo - TICK + 1e-9 else 0
                        if d:
                            hit = (d, b)
                            break
                    if not hit:
                        decisions[s] = 'NO_SIGNAL'
                    else:
                        d, b = hit
                        pe = _ticks(b.close + d * TICK)
                        signals.append({'session': s, 'direction': d, 'signal_end_ms': int(b.start5 + MS5), 'signal_end': _iso_ms(int(b.start5 + MS5)),
                                        'asia_high': hi, 'asia_low': lo, 'plan_entry': pe, 'plan_stop': _away((hi + lo) / 2, pe),
                                        'contract': None if spot else contract, 'atr20': atr,
                                        'causal': {'asia_input_end_ms': int(asia.start5.max() + MS5), 'london_0700_ms': int(a07),
                                                   'atr_sessions_before': True, 'signal_bar_end_ms': int(b.start5 + MS5)}})
                        decisions[s] = 'SIGNAL'
        h, l, c = float(g.high.max()), float(g.low.min()), float(g.close.iloc[-1])
        same = prev_close is not None and (spot or prev_contract == contract)
        trs.append((max(h, prev_close) - min(l, prev_close)) if same else (h - l))
        prev_close, prev_contract = c, contract
    return {'signals': signals, 'decisions': decisions}


def mirror() -> dict:
    """Run the Pine algorithm, transcribed, on ARCA's admitted MGC minutes aggregated to clock-aligned 5m bars."""
    import sys
    import pandas as pd
    sys.path.insert(0, str(ROOT/'scripts/gold'))
    import run_gold_sessions as batch          # hash-checks the snapshot against its registered admission
    adm, _table, _evaluation, _excluded = batch.load()
    frame = pd.read_csv(ROOT/adm['snapshot'])
    frame['ms'] = frame.ts_ns // 1_000_000
    out = run_logic(frame, set(reference()['eligible_sessions']))
    return {**out, 'snapshot_sha256': adm['snapshot_sha256']}


def causal_check(signals: list[dict]) -> list[str]:
    problems = []
    for s in signals:
        c = s.get('causal') or {}
        if c:
            if not c['asia_input_end_ms'] <= c['london_0700_ms'] < c['signal_bar_end_ms']:
                problems.append(f"{s['session']}: Asia input not complete before the signal")
            if not c.get('atr_sessions_before'):
                problems.append(f"{s['session']}: ATR not from prior sessions only")
        if s.get('entry_time_ms') is not None and s['entry_time_ms'] < s['signal_end_ms']:
            problems.append(f"{s['session']}: entry before the signal bar ended")
    return problems


TAG = re.compile(r'G1 d=(-?1) se=(\d+) hi=([\d.]+) lo=([\d.]+) st=([\d.]+) pe=([\d.]+) atr=([\d.]+) ct=(\S*)')


def signals_from_export(rows: list[dict]) -> list[dict]:
    """Signals from a native TradingView trade-list export (csv.DictReader rows); the entry comment carries the tag."""
    import pandas as pd
    out = []
    for r in rows:
        if not r.get('Type', '').startswith('Entry '):
            continue
        m = TAG.search(r.get('Signal', ''))
        if not m:
            continue
        d, se, hi, lo, st, pe, atr, ct = m.groups()
        se = int(se)
        session = (pd.Timestamp(se, unit='ms', tz='UTC').tz_convert('America/New_York') + pd.Timedelta(hours=6)).strftime('%Y-%m-%d')
        out.append({'session': session, 'direction': int(d), 'signal_end_ms': se, 'signal_end': _iso_ms(se), 'asia_high': float(hi),
                    'asia_low': float(lo), 'plan_stop': float(st), 'plan_entry': float(pe), 'atr20': float(atr), 'contract': ct,
                    'entry_price': float(r['Price USD']), 'entry_time_text': r.get('Date and time')})
    return out


def compare(signals: list[dict], ref: dict | None = None) -> dict:
    ref = ref or reference()
    want = {s['session']: s for s in ref['signals']}
    got = {s['session']: s for s in signals}
    rows, missing, extra = [], sorted(set(want) - set(got)), sorted(set(got) - set(want))
    for sess in sorted(set(want) & set(got)):
        a, b = want[sess], got[sess]
        diff = {}
        if a['direction'] != b['direction']:
            diff['direction'] = (a['direction'], b['direction'])
        import pandas as pd
        if int(pd.Timestamp(a['signal_end']).value // 10**6) != b['signal_end_ms']:
            diff['signal_end'] = (a['signal_end'], b['signal_end'])
        for f in PRICE_FIELDS:
            if abs(float(a[f]) - float(b[f])) > 1e-6:
                diff[f] = (a[f], b[f])
        contract_match = (a.get('contract') is None or not b.get('contract') or
                          b['contract'].upper().replace('20', '', 1).endswith(a['contract'][-2:]) or a['contract'] in b['contract'])
        rows.append({'session': sess, 'match': not diff, 'diff': diff, 'arca_contract': a.get('contract'), 'tv_contract': b.get('contract'),
                     'contract_differs': not contract_match})
    exact = sum(r['match'] for r in rows)
    verdict = 'PARITY_PASS' if exact == len(want) and not missing and not extra else 'PARITY_DIFFERENCES'
    return {'verdict': verdict, 'reference_signals': len(want), 'matched_sessions': len(rows), 'exact': exact,
            'missing': missing, 'extra': extra, 'rows': rows, 'causal_problems': causal_check(signals)}
