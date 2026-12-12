"""Python mirror of tradingview/pine/arca_h1_overnight_gap_v1.pine (H1-OVERNIGHT-GAP-v1). Verification only: it
re-derives sessions, eligibility (except the roll flag, which comes from TradingView's back-adjustment), gaps,
candidates and simulated execution from ARCA cash-session bars, so the Pine layer can be checked on consumed data.

`bars`: dicts with t (bar CLOSE time yyyymmddHHMM, ET), o, h, l, c, v; cash-session bars only (09:30-16:15).
"""
from __future__ import annotations

import statistics
from datetime import datetime, timedelta

TICK, COST, GMIN, MINRISK = .25, .225, .25, .10


def _start_minute(t):
    s = datetime.strptime(t, '%Y%m%d%H%M') - timedelta(minutes=5)
    return s.hour * 60 + s.minute


def sessions(bars, non_full, closed=()):
    """Per cash session (date yyyymmdd): eligibility without the roll check, gap and opening-range features, and the
    bar index of the 09:40 decision bar. Mirrors the Pine bookkeeping exactly."""
    out, rng, orv = {}, [], []
    cur = None
    for i, b in enumerate(bars):
        d8, m = b['t'][:8], _start_minute(b['t'])
        if d8 in closed:          # NYSE closure: no cash session (TradingView may still show Globex bars)
            continue
        if m == 570:
            prev_full = bool(cur) and cur['n'] == 81 and cur['last_m'] == 970 and cur['d8'] not in non_full
            if prev_full:
                rng.append(cur['hi'] - cur['lo'])
                rng[:] = rng[-14:]
                orv.append(cur['orv'])
                orv[:] = orv[-20:]
            atr = sum(rng) / len(rng) if len(rng) >= 14 else None
            pc = cur['close'] if prev_full else None
            info = {'d8': d8, 'pc': pc, 'p_open': cur['open'] if prev_full else None, 'atr': atr,
                    'or_med': statistics.median(orv) if len(orv) >= 20 else None,
                    'elig': 'TODAY_NOT_FULL' if d8 in non_full else 'PRIOR_NOT_FULL' if not prev_full else 'WARMUP' if atr is None else 'OK',
                    'open': b['o'], 'g': None if pc is None or atr is None else (b['o'] - pc) / atr}
            out[d8] = info
            cur = {'d8': d8, 'n': 0, 'open': b['o'], 'hi': b['h'], 'lo': b['l'], 'or_hi': b['h'], 'or_lo': b['l'], 'orv': 0.0,
                   'touched': False, 'info': info, 'last_m': -1, 'close': None}
        if cur is None:
            continue
        cur['n'] += 1
        cur['last_m'] = m
        cur['hi'], cur['lo'], cur['close'] = max(cur['hi'], b['h']), min(cur['lo'], b['l']), b['c']
        if m < 585 and cur['d8'] == d8:
            cur['or_hi'], cur['or_lo'] = max(cur['or_hi'], b['h']), min(cur['or_lo'], b['l'])
            cur['orv'] += b['v']
            pc = cur['info']['pc']
            if pc is not None:
                cur['touched'] = cur['touched'] or (b['l'] <= pc <= b['h'])
        if m == 580 and cur['d8'] == d8:
            cur['info'].update(i_dec=i, or_hi=cur['or_hi'], or_lo=cur['or_lo'], or_vol=cur['orv'], touched=cur['touched'])
    return out


def _hold(bars, j, d, entry, stop, tgt, cost, tick):
    n, risk = 0, abs(entry - stop)
    r = lambda x: (d * (x - entry) - cost) / risk
    sess = bars[j]['t'][:8]
    while j < len(bars) and bars[j]['t'][:8] == sess:
        b = bars[j]
        n += 1
        if n > 1 and d * (b['o'] - stop) <= 0:
            px, why = b['o'] - d * tick, 'STOP_GAP'
        elif (b['l'] <= stop) if d == 1 else (b['h'] >= stop):
            px, why = stop - d * tick, 'STOP'
        elif (b['h'] >= tgt + tick) if d == 1 else (b['l'] <= tgt - tick):
            px, why = tgt, 'TARGET'
        elif _start_minute(b['t']) >= 715:
            px, why = b['c'] - d * tick, 'TIME'
        else:
            j += 1
            continue
        return {'reason': why, 'entry': entry, 'stop': stop, 'tgt': tgt, 'exit': px, 'n': n, 'R': r(px), 'xt': b['t']}
    return {'reason': 'DATA_END', 'entry': entry, 'stop': stop, 'tgt': tgt, 'exit': None, 'n': n, 'R': None}


def candidates(bars, info, *, gmin=GMIN, min_risk=MINRISK, cost=COST, tick=TICK):
    """FADE and FOLLOW results for one eligible session (roll check applied by the caller); [] if not a candidate."""
    g = info.get('g')
    if info['elig'] != 'OK' or g is None or g == 0 or abs(g) < gmin or 'i_dec' not in info:
        return []
    s = 1 if g > 0 else -1
    gap_abs = abs(info['open'] - info['pc'])
    res = []
    for pat, d in (('FADE', -s), ('FOLLOW', s)):
        stop = info['or_hi'] + tick if d == -1 else info['or_lo'] - tick
        base = {'pat': pat, 'd': d, 'sig': bars[info['i_dec']]['t']}
        if info['touched']:
            res.append({**base, 'reason': 'SKIP_FILLED', 'entry': None, 'stop': stop, 'R': None})
            continue
        j = info['i_dec'] + 1
        if j >= len(bars) or bars[j]['t'][:8] != info['d8'] or _start_minute(bars[j]['t']) != 585:
            res.append({**base, 'reason': 'SKIP_SESSION', 'entry': None, 'stop': stop, 'R': None})
            continue
        entry = bars[j]['o'] + d * tick
        tgt = info['pc'] if pat == 'FADE' else entry + d * gap_abs
        if d * (entry - stop) <= 0:
            why = 'SKIP_GAP_STOP'
        elif d * (tgt - entry) <= 0:
            why = 'SKIP_GAP_TARGET'
        elif abs(entry - stop) < min_risk * info['atr']:
            why = 'SKIP_SMALL_RISK'
        else:
            res.append({**base, **_hold(bars, j, d, entry, stop, tgt, cost, tick)})
            continue
        res.append({**base, 'reason': why, 'entry': entry, 'stop': stop, 'tgt': tgt, 'R': None})
    return res


def twin(bars, j, d, sd, td, *, cost=COST, tick=TICK):
    """A twin entered at the open of bar j with stop/target distances sd/td from its own entry."""
    entry = bars[j]['o'] + d * tick
    return _hold(bars, j, d, entry, entry - d * sd, entry + d * td, cost, tick)
