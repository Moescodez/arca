"""Python mirror of the simulated execution in tradingview/pine/arca_wedge_validation_v1.pine (WEDGE-VALIDATION-EXEC-v1).
Used only to verify the Pine layer against ARCA bars on consumed data. It decides nothing.

`bars` are dicts with session, minute (ET bar start), open, high, low and close. `i_sig` is the signal bar, i.e. the
confirmation bar for a candidate or the start bar for a twin. Rules, identical to the Pine:
- **Entry:** the open of bar i_sig+1, plus direction × tick.
- **No trade:** if bar i_sig+1 is in another session (SKIP_SESSION), if d × (entry − stop) ≤ 0 (SKIP_GAP_STOP), or
  if d × (target − entry) ≤ 0 (SKIP_GAP_TARGET).
- **On each held bar n = 1, 2, …**, checked in this order:
  1. STOP_GAP (n > 1, the open is at or through the stop): fill at the open − d × tick.
  2. STOP (the range touches the stop): fill at the stop − d × tick.
  3. TARGET (traded through by one tick): fill at the target.
  4. TIME (n ≥ hold): fill at the close − d × tick.
  5. SESSION_END (bar start ≥ last_minute): fill at the close − d × tick.
- **If the session changes while a trade is open:** SESSION_END at the previous bar's close − d × tick.
- **R** = (d × (exit − entry) − cost) / |entry − stop|.
"""
from __future__ import annotations


def simulate(bars, i_sig, d, stop, tgt, tick=.25, cost=.225, hold=12, last_minute=970):
    sess = bars[i_sig]['session']
    j = i_sig + 1
    if j >= len(bars) or bars[j]['session'] != sess:
        return {'reason': 'SKIP_SESSION', 'entry': None, 'exit': None, 'n': 0, 'R': None}
    entry = bars[j]['open'] + d * tick
    if d * (entry - stop) <= 0:
        return {'reason': 'SKIP_GAP_STOP', 'entry': entry, 'exit': None, 'n': 0, 'R': None}
    if d * (tgt - entry) <= 0:
        return {'reason': 'SKIP_GAP_TARGET', 'entry': entry, 'exit': None, 'n': 0, 'R': None}
    n = 0
    risk = abs(entry - stop)
    r = lambda x: (d * (x - entry) - cost) / risk
    while j < len(bars):
        b = bars[j]
        if b['session'] != sess:
            px = bars[j - 1]['close'] - d * tick
            return {'reason': 'SESSION_END', 'entry': entry, 'exit': px, 'n': n, 'R': r(px), 'exit_bar': j - 1}
        n += 1
        if n > 1 and d * (b['open'] - stop) <= 0:
            px = b['open'] - d * tick
            reason = 'STOP_GAP'
        elif (b['low'] <= stop) if d == 1 else (b['high'] >= stop):
            px, reason = stop - d * tick, 'STOP'
        elif (b['high'] >= tgt + tick) if d == 1 else (b['low'] <= tgt - tick):
            px, reason = tgt, 'TARGET'
        elif n >= hold:
            px, reason = b['close'] - d * tick, 'TIME'
        elif b['minute'] >= last_minute:
            px, reason = b['close'] - d * tick, 'SESSION_END'
        else:
            j += 1
            continue
        return {'reason': reason, 'entry': entry, 'exit': px, 'n': n, 'R': r(px), 'exit_bar': j}
    return {'reason': 'DATA_END', 'entry': entry, 'exit': None, 'n': n, 'R': None}
