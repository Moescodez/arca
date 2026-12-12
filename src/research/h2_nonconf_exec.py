"""Python mirror of tradingview/pine/arca_h2_nonconfirmation_v1.pine (H2-NONCONFIRMATION-v1). Verification only.

`bars`: dicts with t (bar CLOSE time yyyymmddHHMM, ET), o, h, l, c, and the partner's qh, ql (None when the partner has
no bar). Index: cash-session bars only (09:30-16:15 ET). Gold: every bar.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

Y, BUF, RR, HOLD, MINRISK = .10, .10, 1.5, 12, .05


def _start(t):
    return datetime.strptime(t, '%Y%m%d%H%M') - timedelta(minutes=5)


def _rt(x, tick):
    return math.floor(x / tick + .5 + 1e-9) * tick


def _key(t, family):
    s = _start(t)
    if family == 'index':
        return s.strftime('%Y%m%d')
    return (s + timedelta(hours=6)).strftime('%Y%m%d')


def events(bars, family, non_full=frozenset(), closed=frozenset(), *, y=Y, buf=BUF, tick=.25):
    """First NC and first CF per side per session, with the bar index of the event, stop and primary ATR."""
    out, pR, qR = [], [], []
    cur = None
    first_key = None
    for i, b in enumerate(bars):
        s = _start(b['t'])
        m = s.hour * 60 + s.minute
        k = _key(b['t'], family)
        if family == 'index' and (k in closed or not (570 <= m < 975)):
            continue
        if family == 'gold':
            # Pine starts its first session at the first session-key CHANGE (ta.change is na on the first bar), so the
            # partial session the data opens in is ignored entirely.
            if first_key is None:
                first_key = k
            if k == first_key:
                continue
        if cur is None or k != cur['key']:
            if cur is not None:
                full = (cur['nb'] == 81 and cur['last_m'] == 970 and cur['key'] not in non_full) if family == 'index' else cur['nb'] >= 200
                if full and cur['pHi'] is not None and cur['qHi'] is not None:
                    pR.append(cur['pHi'] - cur['pLo'])
                    qR.append(cur['qHi'] - cur['qLo'])
                    del pR[:-14], qR[:-14]
            cur = {'key': k, 'nb': 0, 'last_m': -1, 'pHi': None, 'pLo': None, 'qHi': None, 'qLo': None, 'run': 0,
                   'seen': set(), 'ok': (k not in non_full) if family == 'index' else True}
        qh, ql = b.get('qh'), b.get('ql')
        cur['run'] = 0 if qh is None else cur['run'] + 1
        pA = sum(pR) / 14 if len(pR) >= 14 else None
        qA = sum(qR) / 14 if len(qR) >= 14 else None
        win = (600 <= m < 900) if family == 'index' else (180 <= m < 720)
        ok = (cur['ok'] and win and pA is not None and qA is not None and cur['pHi'] is not None and cur['qHi'] is not None
              and qh is not None and cur['run'] >= (1 if family == 'index' else 13) and (family == 'index' or cur['nb'] >= 100))
        if ok:
            if b['h'] > cur['pHi']:
                g = cur['qHi'] - qh
                if g >= y * qA and ('NC', -1) not in cur['seen']:
                    cur['seen'].add(('NC', -1))
                    out.append({'pat': 'NC', 'd': -1, 'i': i, 'sig': b['t'], 'stop': _rt(b['h'] + buf * pA, tick), 'atr': pA, 'key': k})
                if qh > cur['qHi'] and ('CF', -1) not in cur['seen']:
                    cur['seen'].add(('CF', -1))
                    out.append({'pat': 'CF', 'd': -1, 'i': i, 'sig': b['t'], 'stop': _rt(b['h'] + buf * pA, tick), 'atr': pA, 'key': k})
            if b['l'] < cur['pLo']:
                g = ql - cur['qLo']
                if g >= y * qA and ('NC', 1) not in cur['seen']:
                    cur['seen'].add(('NC', 1))
                    out.append({'pat': 'NC', 'd': 1, 'i': i, 'sig': b['t'], 'stop': _rt(b['l'] - buf * pA, tick), 'atr': pA, 'key': k})
                if ql < cur['qLo'] and ('CF', 1) not in cur['seen']:
                    cur['seen'].add(('CF', 1))
                    out.append({'pat': 'CF', 'd': 1, 'i': i, 'sig': b['t'], 'stop': _rt(b['l'] - buf * pA, tick), 'atr': pA, 'key': k})
        cur['nb'] += 1
        cur['last_m'] = m
        cur['pHi'] = b['h'] if cur['pHi'] is None else max(cur['pHi'], b['h'])
        cur['pLo'] = b['l'] if cur['pLo'] is None else min(cur['pLo'], b['l'])
        if qh is not None:
            cur['qHi'] = qh if cur['qHi'] is None else max(cur['qHi'], qh)
            cur['qLo'] = ql if cur['qLo'] is None else min(cur['qLo'], ql)
    return out


def hold(bars, j, d, entry, stop, tgt, family, *, tick=.25, cost=.225, hold_bars=HOLD):
    """Hold from bar j (the entry bar) under the verified exit conventions."""
    key = _key(bars[j]['t'], family)
    risk = abs(entry - stop)
    r = lambda x: (d * (x - entry) - cost) / risk
    n = 0
    while j < len(bars):
        b = bars[j]
        if _key(b['t'], family) != key:
            px = bars[j - 1]['c'] - d * tick
            return {'reason': 'SESSION_END', 'entry': entry, 'stop': stop, 'tgt': tgt, 'exit': px, 'n': n, 'R': r(px)}
        s = _start(b['t'])
        n += 1
        if n > 1 and d * (b['o'] - stop) <= 0:
            px, why = b['o'] - d * tick, 'STOP_GAP'
        elif (b['l'] <= stop) if d == 1 else (b['h'] >= stop):
            px, why = stop - d * tick, 'STOP'
        elif (b['h'] >= tgt + tick) if d == 1 else (b['l'] <= tgt - tick):
            px, why = tgt, 'TARGET'
        elif n >= hold_bars:
            px, why = b['c'] - d * tick, 'TIME'
        elif family == 'index' and s.hour * 60 + s.minute >= 970:
            px, why = b['c'] - d * tick, 'SESSION_END'
        else:
            j += 1
            continue
        return {'reason': why, 'entry': entry, 'stop': stop, 'tgt': tgt, 'exit': px, 'n': n, 'R': r(px)}
    return {'reason': 'DATA_END', 'entry': entry, 'stop': stop, 'tgt': tgt, 'exit': None, 'n': n, 'R': None}


def trade(bars, ev, family, *, rr=RR, min_risk=MINRISK, tick=.25, cost=.225):
    j = ev['i'] + 1
    if j >= len(bars) or _key(bars[j]['t'], family) != ev['key']:
        return {'reason': 'SKIP_SESSION', 'entry': None, 'stop': ev['stop'], 'R': None}
    d, stop = ev['d'], ev['stop']
    entry = bars[j]['o'] + d * tick
    tgt = _rt(entry + d * rr * abs(entry - stop), tick)
    if d * (entry - stop) <= 0:
        return {'reason': 'SKIP_GAP_STOP', 'entry': entry, 'stop': stop, 'tgt': tgt, 'R': None}
    if abs(entry - stop) < min_risk * ev['atr']:
        return {'reason': 'SKIP_SMALL_RISK', 'entry': entry, 'stop': stop, 'tgt': tgt, 'R': None}
    return hold(bars, j, d, entry, stop, tgt, family, tick=tick, cost=cost)


def twin(bars, j, d, sd, td, family, *, tick=.25, cost=.225):
    entry = bars[j]['o'] + d * tick
    return hold(bars, j, d, entry, entry - d * sd, entry + d * td, family, tick=tick, cost=cost)
