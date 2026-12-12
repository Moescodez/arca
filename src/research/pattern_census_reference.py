"""Python mirror of everything `arca_pattern_census_v2.pine` records beyond detection: the indicator snapshot (F at
arming, G at confirmation) and the outcome score (O). Used only to verify the Pine census. It decides nothing.

Each indicator follows Pine's documented built-in definition:
- `ta.sma`: na until `length` values exist.
- `ta.rma`: SMA seed, then `(prev × (n−1) + x) / n`.
- `ta.ema`: SMA seed, then alpha = 2/(n+1).
- `ta.atr(14)`: `rma(tr)`, where the first bar's true range is high − low.
- `ta.rsi(close, 14)`: `rma(up)` and `rma(down)` of `close − close[1]`, with `100 − 100/(1 + up/down)`; 100 when down is
  0, and 0 when up is 0.
- `ta.vwap(hlc3)`: anchored at each session start.
- `ta.percentrank(atr, 100)`: % of the previous 100 values that are ≤ the current one.
- **RVOL:** volume / median of the last 20 volumes in the same time slot, read before the current bar enters.

Every value for a bar uses only that bar and earlier ones. `features[i]` is what Pine's `featNow` holds at bar i's close.
"""
from __future__ import annotations

import statistics
from collections import deque


class _RMA:
    def __init__(self, n):
        self.n, self.v, self.seed = n, None, []

    def add(self, x):
        if x is None:
            return self.v
        if self.v is None:
            self.seed.append(x)
            if len(self.seed) == self.n:
                self.v = sum(self.seed) / self.n
        else:
            self.v = (self.v * (self.n - 1) + x) / self.n
        return self.v


class _EMA:
    def __init__(self, n):
        self.n, self.a, self.v, self.seed = n, 2 / (n + 1), None, []

    def add(self, x):
        if self.v is None:
            self.seed.append(x)
            if len(self.seed) == self.n:
                self.v = sum(self.seed) / self.n
        else:
            self.v = self.a * x + (1 - self.a) * self.v
        return self.v


def features(bars, slot_of):
    """bars: dicts with session, open, high, low, close, volume, minute. Returns one dict per bar."""
    atr_r, up_r, dn_r = _RMA(14), _RMA(14), _RMA(14)
    e20, e200 = _EMA(20), _EMA(200)
    atr_hist, vols = deque(maxlen=101), deque(maxlen=20)
    rsi_hist, vw_hist, e20_hist = deque(maxlen=4), deque(maxlen=7), deque(maxlen=4)
    slots: dict[int, deque] = {}
    pc, session, cpv, cv = None, None, 0.0, 0.0
    out = []
    for b in bars:
        h, l, c, v = b['high'], b['low'], b['close'], b['volume']
        tr = h - l if pc is None else max(h - l, abs(h - pc), abs(l - pc))
        atr = atr_r.add(tr)
        ch = None if pc is None else c - pc
        up = up_r.add(None if ch is None else max(ch, 0.0))
        dn = dn_r.add(None if ch is None else max(-ch, 0.0))
        rsi = None if up is None or dn is None else (100.0 if dn == 0 else 0.0 if up == 0 else 100 - 100 / (1 + up / dn))
        pc = c
        if b['session'] != session:
            session, cpv, cv = b['session'], 0.0, 0.0
        cpv += (h + l + c) / 3 * v
        cv += v
        vw = cpv / cv if cv > 0 else None
        a20, a200 = e20.add(c), e200.add(c)
        atr_hist.append(atr)
        prev = list(atr_hist)[:-1]
        ap = (100 * sum(x <= atr for x in prev) / 100) if atr is not None and len(prev) == 100 and None not in prev else None
        vols.append(v)
        vavg = sum(vols) / 20 if len(vols) == 20 else None
        s = slot_of(b)
        ring = slots.setdefault(s, deque(maxlen=20))
        rv = (v / statistics.median(ring)) if len(ring) == 20 and statistics.median(ring) > 0 else None
        ring.append(v)
        rsi_hist.append(rsi)
        vw_hist.append(vw)
        e20_hist.append(a20)
        d = lambda x, y: None if x is None or y is None else x - y
        div = lambda x: None if x is None or not atr else x / atr
        out.append({'rv': rv, 'vr': (v / vavg) if vavg else None, 'r': rsi, 'rs': d(rsi, rsi_hist[0]) if len(rsi_hist) == 4 else None,
                    'vw': div(d(c, vw)), 'vs': div(d(vw, vw_hist[0])) if len(vw_hist) == 7 else None,
                    'ea': 1 if (a20 is not None and a200 is not None and a20 > a200) else -1,
                    'es': div(d(a20, e20_hist[0])) if len(e20_hist) == 4 else None, 'ap': ap, 'm': b['minute'], 'atr': atr})
    return out


def outcome(bars, i_conf, direction, inval, target, atr_conf, horizon=12):
    """Pine's Track: scored on the bars after confirmation, inside the same session. Invalidation is checked before
    the target on the same bar. h6/h12 are the direction of close vs the confirmation close."""
    conf = bars[i_conf]['close']
    xc = None
    mfe = mae = 0.0
    first, first_n, h6, h12, n = 'NONE', 0, None, None, 0
    why = 'SESSION_END'
    for j in range(i_conf + 1, len(bars)):
        b = bars[j]
        if b['session'] != bars[i_conf]['session']:
            break
        n += 1
        xc = b['close']
        fav = b['high'] - conf if direction == 1 else conf - b['low']
        adv = conf - b['low'] if direction == 1 else b['high'] - conf
        mfe, mae = max(mfe, fav), max(mae, adv)
        if first == 'NONE':
            if (b['low'] <= inval) if direction == 1 else (b['high'] >= inval):
                first, first_n = 'INVALIDATION', n
            elif (b['high'] >= target) if direction == 1 else (b['low'] <= target):
                first, first_n = 'TARGET', n
        if n == 6:
            h6 = int((b['close'] - conf) * direction > 0)
        if n == horizon:
            h12 = int((b['close'] - conf) * direction > 0)
            why = 'HORIZON'
            break
    return {'why': why, 'first': first, 'first_n': first_n, 'h6': h6, 'h12': h12, 'mfe': mfe / atr_conf if atr_conf else None,
            'mae': mae / atr_conf if atr_conf else None, 'n': n, 'c': conf, 'x': xc}


def exact_r(direction, conf, inval, target, first, exit_close, cost_points):
    """R from the real entry (the confirmation close): TARGET = reward/risk, INVALIDATION = -1, NONE = the move to the
    horizon/session-end close, minus costs. Returns None when risk is not positive."""
    risk = abs(conf - inval)
    if risk <= 0 or conf is None:
        return None
    gross = abs(target - conf) / risk if first == 'TARGET' else -1.0 if first == 'INVALIDATION' else (
        0.0 if exit_close is None else direction * (exit_close - conf) / risk)
    return gross - cost_points / risk
