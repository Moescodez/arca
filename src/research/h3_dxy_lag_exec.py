"""Python mirror of tradingview/pine/arca_h3_dxy_lag_v1.pine (H3-GOLD-DXY-LAG-v1). Verification only.

`bars`: every gold 5-minute bar in order, dicts with t (bar OPEN time yyyymmddHHMM, ET), o, h, l, c, a (gold ATR14 at the
bar), qr (DXY 5m log return, None when DXY has no bar), qs (stdev of the previous 1,000 DXY returns, None until ready).
The partner-context values (qr, qs) and ATR come from the Pine bar audit; everything downstream is recomputed here.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

Z, LAG, STOP_ATR, HOLD, N, GAP = 4.0, .5, 2.0, 3, 1000, 12


def _dt(t):
    return datetime.strptime(t, '%Y%m%d%H%M')


def _rt(x, tick):
    return math.floor(x / tick + .5 + 1e-9) * tick


def session_key(t):
    return (_dt(t) + timedelta(hours=6)).strftime('%Y%m%d')


def events(bars, *, z=Z, lag=LAG, n=N):
    """Shock events (LAG / NOLAG / MID) with bar index, direction, ATR and features."""
    out = []
    bx, gy = [], []
    sx = sy = sxx = sxy = 0.0
    last_q = -100000
    for i, b in enumerate(bars):
        g = math.log(b['c'] / bars[i - 1]['c']) if i > 0 else None
        dt = _dt(b['t'])
        m = dt.hour * 60 + dt.minute
        in_win = dt.weekday() < 5 and 480 <= m < 960
        qr, qs = b.get('qr'), b.get('qs')
        beta = (n * sxy - sx * sy) / (n * sxx - sx * sx) if len(bx) >= n else None
        if in_win and qr is not None and qs is not None and qs > 0 and abs(qr) >= z * qs:
            first = i - last_q >= GAP
            last_q = i
            if first and beta is not None and g is not None and b.get('a') is not None:
                d = -1 if qr > 0 else 1
                implied = abs(beta * qr)
                dg = d * g
                pat = 'LAG' if dg < lag * implied else 'NOLAG' if dg >= implied else 'MID'
                out.append({'pat': pat, 'd': d, 'i': i, 'sig': b['t'], 'atr': b['a'], 'beta': beta, 'share': dg / implied if implied else None})
        if qr is not None and g is not None:
            bx.append(qr)
            gy.append(g)
            sx += qr
            sy += g
            sxx += qr * qr
            sxy += qr * g
            if len(bx) > n:
                ox, oy = bx.pop(0), gy.pop(0)
                sx -= ox
                sy -= oy
                sxx -= ox * ox
                sxy -= ox * oy
    return out


def hold(bars, j, d, entry, stop, *, tick=.001, cost=.30, hold_bars=HOLD):
    """Hold from bar j (the entry bar). Returns the exit and, for candidates, the 3-bar catch-up from the entry-bar open."""
    key = session_key(bars[j]['t'])
    risk = abs(entry - stop)
    r = lambda x: (d * (x - entry) - cost) / risk
    o1 = bars[j]['o']
    res, k = None, 0
    while j < len(bars):
        b = bars[j]
        if session_key(b['t']) != key:
            if res is None:
                px = bars[j - 1]['c'] - d * tick
                res = {'reason': 'SESSION_END', 'exit': px, 'n': k, 'R': r(px)}
            return {**res, 'entry': entry, 'stop': stop, 'cu': None}
        k += 1
        if res is None:
            if k > 1 and d * (b['o'] - stop) <= 0:
                px, why = b['o'] - d * tick, 'STOP_GAP'
            elif (b['l'] <= stop) if d == 1 else (b['h'] >= stop):
                px, why = stop - d * tick, 'STOP'
            elif k >= hold_bars:
                px, why = b['c'] - d * tick, 'TIME'
            else:
                px = None
            if px is not None:
                res = {'reason': why, 'exit': px, 'n': k, 'R': r(px)}
        if k >= hold_bars and res is not None:
            return {**res, 'entry': entry, 'stop': stop, 'cu': d * (b['c'] - o1)}
        j += 1
    return {'reason': 'DATA_END', 'entry': entry, 'stop': stop, 'exit': None, 'n': k, 'R': None, 'cu': None, **(res or {})}


def trade(bars, ev, *, stop_atr=STOP_ATR, tick=.001, cost=.30):
    j = ev['i'] + 1
    if j >= len(bars) or session_key(bars[j]['t']) != session_key(ev['sig']):
        return {'reason': 'SKIP_SESSION', 'entry': None, 'stop': None, 'R': None, 'cu': None}
    d = ev['d']
    entry = bars[j]['o'] + d * tick
    stop = _rt(entry - d * stop_atr * ev['atr'], tick)
    return hold(bars, j, d, entry, stop, tick=tick, cost=cost)


def twin(bars, j, d, sd, *, tick=.001, cost=.30):
    entry = bars[j]['o'] + d * tick
    return hold(bars, j, d, entry, entry - d * sd, tick=tick, cost=cost)
