"""Python mirror of tradingview/pine/arca_d1_longer_v1_*.pine (H4-TREND-v1, H5-PULLBACK-v1, H6-TOM-v1). Verification only.

`bars`: every daily bar in order, dicts with d (trading day yyyymmdd), o, h, l, c (back-adjusted) and rc (raw close).
`tom`: {last NYSE day: exit day} and `tom_twins`: {start day: exit day} for H6 (NQ only).
"""
from __future__ import annotations

import math

TRAIL, H5_MAX = 3.0, 10


def _rt(x, tick):
    return math.floor(x / tick + .5 + 1e-9) * tick


def indicators(bars, tick):
    n = len(bars)
    tr, atr = [], [None] * n
    for i, b in enumerate(bars):
        tr.append(b['h'] - b['l'] if i == 0 else max(b['h'] - b['l'], abs(b['h'] - bars[i - 1]['c']), abs(b['l'] - bars[i - 1]['c'])))
        if i == 19:
            atr[i] = sum(tr[:20]) / 20
        elif i > 19:
            atr[i] = (tr[i] + 19 * atr[i - 1]) / 20
    c = [b['c'] for b in bars]
    sma = lambda L: [sum(c[i - L + 1:i + 1]) / L if i >= L - 1 else None for i in range(n)]
    s5, s50, s100 = sma(5), sma(50), sma(100)
    hh = lambda L: [max(b['h'] for b in bars[i - L:i]) if i >= L else None for i in range(n)]
    ll = lambda L: [min(b['l'] for b in bars[i - L:i]) if i >= L else None for i in range(n)]
    ind = {'atr': atr, 's5': s5, 's50': s50, 's100': s100}
    for L in (20, 55, 10, 27, 5):
        ind[f'hh{L}'], ind[f'll{L}'] = hh(L), ll(L)
    trend, roll = [], []
    for i in range(n):
        if s100[i] is None:
            trend.append(0)
        else:
            trend.append(1 if c[i] > s100[i] and s50[i] > s100[i] else -1 if c[i] < s100[i] and s50[i] < s100[i] else 0)
        sp = bars[i]['rc'] - c[i]
        roll.append(i > 0 and abs(sp - (bars[i - 1]['rc'] - c[i - 1])) > tick / 2)
    ind['trend'], ind['roll'] = trend, roll
    return ind


class _Pos:
    def __init__(self, kind, pat, d, sig, atr_s, mult, exit_d=0, entry_now=False):
        self.kind, self.pat, self.d, self.sig, self.atr_s, self.mult, self.exit_d = kind, pat, d, sig, atr_s, mult, exit_d
        self.entry_now = entry_now
        self.entry = self.stop0 = self.stop = self.ext = None
        self.ent_d, self.n, self.rolls, self.pend = None, 0, 0, ''


def _step(p, i, b, ind, last, tick, cost, roll_cost, settle):
    """Advance one open position through bar i. Returns a result dict when it exits, else None."""
    if p.entry is None:
        p.entry = b['o'] + p.d * tick
        p.ent_d = b['d']
        p.stop0 = p.stop = _rt(p.entry - p.d * p.mult * p.atr_s, tick)
        p.ext = b['h'] if p.d == 1 else b['l']
    p.n += 1
    if p.n > 1 and ind['roll'][i]:
        p.rolls += 1
    res = lambda why, px: {'pat': p.pat, 'kind': p.kind, 'd': p.d, 'sig': p.sig, 'en': p.ent_d, 'entry': p.entry, 'stop': p.stop0, 'xd': b['d'],
                           'exit': px, 'reason': why, 'n': p.n, 'rolls': p.rolls,
                           'R': (p.d * (px - p.entry) - cost - p.rolls * roll_cost) / abs(p.entry - p.stop0)}
    if p.pend:
        return res(p.pend, b['o'] - p.d * tick)
    if p.n > 1 and p.d * (b['o'] - p.stop) <= 0:
        return res('STOP_GAP', b['o'] - p.d * tick)
    if (b['l'] <= p.stop) if p.d == 1 else (b['h'] >= p.stop):
        return res('STOP', p.stop - p.d * tick)
    if p.pat == 'H6' and int(b['d']) >= int(p.exit_d):
        return res('TOM_EXIT', b['c'] - p.d * tick - p.d * settle)
    if last:
        return res('WINDOW_END', b['c'] - p.d * tick)
    if p.pat in ('H4N20', 'H4N55'):
        p.ext = max(p.ext, b['h']) if p.d == 1 else min(p.ext, b['l'])
        trail = _rt(p.ext - p.d * TRAIL * ind['atr'][i], tick)
        p.stop = max(p.stop, trail) if p.d == 1 else min(p.stop, trail)
        lo, hi = (ind['ll10'][i], ind['hh10'][i]) if p.pat == 'H4N20' else (ind['ll27'][i], ind['hh27'][i])
        if (b['c'] < lo) if p.d == 1 else (b['c'] > hi):
            p.pend = 'CHANNEL'
    elif p.pat == 'H5':
        if (b['c'] > ind['s5'][i]) if p.d == 1 else (b['c'] < ind['s5'][i]):
            p.pend = 'SMA5'
        elif p.n >= H5_MAX:
            p.pend = 'TIME'
    return None


def simulate(bars, *, market, frm, to, tick, cost, roll_cost, settle=0.0, tom=None, ind=None):
    """Real trades of every trial (twins are re-simulated separately from their recorded start)."""
    ind = ind or indicators(bars, tick)
    tom = tom or {}
    out, book, busy = [], [], set()
    for i, b in enumerate(bars):
        d = int(b['d'])
        in_win = frm <= d <= to
        last = d >= to or i == len(bars) - 1
        if market == 'NQ' and in_win and i > 0 and ind['atr'][i - 1] is not None and b['d'] in tom and 'H6' not in busy:
            book.append(_Pos('C', 'H6', 1, b['d'], ind['atr'][i - 1], 3.0, tom[b['d']]))
            busy.add('H6')
        for p in list(reversed(book)):
            r = _step(p, i, b, ind, last, tick, cost, roll_cost, settle)
            if r:
                out.append(r)
                book.remove(p)
                busy.discard(p.pat)
        if in_win and not last and ind['atr'][i] is not None and ind['hh55'][i] is not None:
            c = b['c']
            pend = []
            if 'H4N20' not in busy:
                dd = 1 if c > ind['hh20'][i] else -1 if c < ind['ll20'][i] else 0
                if dd:
                    pend.append(_Pos('C', 'H4N20', dd, b['d'], ind['atr'][i], 2.0))
            if 'H4N55' not in busy:
                dd = 1 if c > ind['hh55'][i] else -1 if c < ind['ll55'][i] else 0
                if dd:
                    pend.append(_Pos('C', 'H4N55', dd, b['d'], ind['atr'][i], 2.0))
            if 'H5' not in busy and ind['trend'][i] != 0:
                t = ind['trend'][i]
                dd = 1 if t == 1 and c < ind['ll5'][i] else -1 if t == -1 and c > ind['hh5'][i] else 0
                if dd:
                    pend.append(_Pos('C', 'H5', dd, b['d'], ind['atr'][i], 2.0))
            for p in pend:
                busy.add(p.pat)
            book += pend
    return out


def twin(bars, j, pat, d, *, to, tick, cost, roll_cost, settle=0.0, exit_d=0, ind=None):
    """Re-simulate a twin entering at the open of bar j (stop multiple of ATR20 on bar j-1)."""
    ind = ind or indicators(bars, tick)
    p = _Pos('T', pat, d, bars[j]['d'], ind['atr'][j - 1], 3.0 if pat == 'H6' else 2.0, exit_d)
    for i in range(j, len(bars)):
        last = int(bars[i]['d']) >= to or i == len(bars) - 1
        r = _step(p, i, bars[i], ind, last, tick, cost, roll_cost, settle)
        if r:
            return r
    return None
