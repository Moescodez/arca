"""CAUSAL_PATTERNS_V2: one lifecycle detector for every priority formation. It is the Python reference for
tradingview/pine/arca_pattern_census_v2.pine (2026-11-17). V1 (`causal_patterns.py`) is unchanged.

Labelled `source: ARCA_CAUSAL`. These are ARCA's own rules, and never TradingView's "All Chart Patterns".

## Lifecycle: every formation is counted, whatever happens to it

- **ARMED.** The formation became identifiable at the close of this bar (`armed_utc`). This is the first moment a
  trader could know it.
- Then exactly one of:
  - **CONFIRMED:** a close beyond the breakout boundary.
  - **FAILED:** a close beyond the invalidation boundary first.
  - **EXPIRED:** neither happened within `max_bars`, or the session ended.
- **Overlaps are kept.** Different formations on the same pivots each count. The same formation (same pattern and
  same pivots) is counted once.

## Shared definitions (Stage 3 geometry, frozen; nothing is tuned)

- **5-minute bars.** Formations never span sessions: pivots and armed formations reset at a session change, and an
  armed formation still open is recorded as EXPIRED_SESSION_END.
- **ATR14:** Wilder, carried across sessions.
- **Pivots:** confirmed 2/2 inside one session, and known at the close of the 2nd right-hand bar.
- **Tolerances:** tol = 0.25 × ATR at arming; minimum pivot separation 4 bars.

## Formations

| Formation | Armed when | Direction | Breakout | Invalidation |
|---|---|---|---|---|
| Double top / bottom | the 2nd top (bottom) pivot becomes known | − / + | neckline: the extreme pivot between the two | the extreme of the two pivots |
| Triple top / bottom | the 3rd pivot becomes known; all 3 within tol | − / + | neckline | the extreme |
| Head and shoulders / inverse | the right shoulder becomes known; shoulders within tol, head beyond them by more than tol, 2 or more neckline pivots | − / + | mean of the last 2 neckline pivots | the head |
| Ascending / descending triangle | the 4th pivot (h1, h2, l1, l2) becomes known; flat side within tol, other side rising (falling) by more than tol | + / − | the flat side (mean) | the last pivot of the sloping side |
| Symmetrical triangle | the 4th pivot; highs falling by more than tol and lows rising by more than tol | either | mean high / mean low | the opposite mean |
| Rectangle | the 4th pivot; highs within tol, lows within tol, height ≥ 1 ATR | either | mean high / mean low | the opposite mean |
| Rising / falling wedge | the 4th pivot; both lines slope the same way and converge | − / + | the extrapolated lower (upper) line | the extrapolated opposite line |
| Bull / bear flag or pennant | at a bar closing a 6-bar consolidation after a 12-bar pole of at least 2 ATR, with retracement ≤ 50% | + / − | consolidation high / low | consolidation low / high |
| Level break (previous-session H/L, opening-range H/L) | close beyond level ± 0.10 ATR after a close inside it | — | becomes a SWEEP_REVERSAL (close back beyond the far zone edge within 3 bars, opposite direction) or a BREAKOUT_RETEST (a later bar touches the zone and closes beyond it, within 6 bars) | — |

- **Flags and pennants:**
  - Pennant: the consolidation high slope is below 0 and the low slope above 0.
  - Bull flag: both slopes below 0. Bear flag: both above 0.
  - One armed flag/pennant per direction at a time.
- **Level breaks:** one armed break per level and side at a time.
- **max_bars:** 24 for pivot formations; 6 for flags, pennants and level breaks.
- **Measured target (scoring only):** breakout ± formation height. For level events, 2R.
"""
from __future__ import annotations

from dataclasses import dataclass, field

VERSION = 'CAUSAL_PATTERNS_V2'
P = {'tol_atr': .25, 'sep': 4, 'max_bars': 24, 'flag_bars': 6, 'pole_bars': 12, 'pole_atr': 2.0, 'retr': .5,
     'zone_atr': .10, 'sweep_bars': 3, 'retest_bars': 6, 'rect_min_atr': 1.0, 'or_start': 570, 'or_end': 585}
BIDIRECTIONAL = {'SYMMETRICAL_TRIANGLE', 'RECTANGLE'}


@dataclass
class Formation:
    pattern: str
    direction: int                 # +1, -1, or 0 for either side
    armed_utc: int
    armed_index: int
    up: float | None = None        # upper boundary (flat)
    down: float | None = None      # lower boundary (flat)
    lines: tuple | None = None     # ((i1, p1), (i2, p2)) for upper, then lower, for wedges
    inval: float | None = None     # explicit invalidation (single-direction flat patterns)
    height: float = 0.0
    key: tuple = ()
    bars: int = 0
    level: float | None = None
    level_name: str | None = None
    extreme: float | None = None
    zone: float = 0.0


@dataclass
class Event:
    pattern: str
    state: str                     # CONFIRMED / FAILED / EXPIRED / EXPIRED_SESSION_END
    direction: int
    armed_utc: int
    resolved_utc: int
    session: str
    breakout: float | None = None
    invalidation: float | None = None
    target: float | None = None
    extra: dict = field(default_factory=dict)


class CensusDetector:
    def __init__(self, tick=.25, **params):
        self.p = {**P, **params}
        self.tick = tick
        self.session = None
        self.i = -1                       # bar index (global)
        self.sbars: list[dict] = []       # this session's bars
        self.atr = None
        self._seed: list[float] = []
        self.prev_close = None
        self.highs: list[tuple[int, float]] = []
        self.lows: list[tuple[int, float]] = []
        self.armed: list[Formation] = []
        self.keys: set = set()
        self.events: list[Event] = []
        self.armed_total = 0
        self.armed_by: dict[str, int] = {}
        self.prev_hl = None
        self.cur_hl = None
        self.or_hl = None

    # ----------------------------------------------------------------------------------------- helpers
    def _atr_update(self, b):
        tr = b['high'] - b['low'] if self.prev_close is None else max(b['high'] - b['low'], abs(b['high'] - self.prev_close), abs(b['low'] - self.prev_close))
        if self.atr is None:
            self._seed.append(tr)
            if len(self._seed) == 14:
                self.atr = sum(self._seed) / 14
        else:
            self.atr = (self.atr * 13 + tr) / 14
        self.prev_close = b['close']

    @staticmethod
    def _line(a, b, i):
        return a[1] + (b[1] - a[1]) / max(1, b[0] - a[0]) * (i - a[0])

    def _emit(self, f: Formation, state, b, direction=None, breakout=None, inval=None, target=None, **extra):
        self.events.append(Event(f.pattern, state, f.direction if direction is None else direction, f.armed_utc, b['end_utc'],
                                 self.session, breakout, inval, target, {'key': f.key, **extra}))

    def _arm(self, f: Formation):
        if f.key in self.keys:
            return
        self.keys.add(f.key)
        self.armed.append(f)
        self.armed_total += 1
        self.armed_by[f.pattern] = self.armed_by.get(f.pattern, 0) + 1

    # ----------------------------------------------------------------------------------------- driver
    def add_bar(self, b):
        """b: session, end_utc, minute (ET bar start), open, high, low, close."""
        if b['session'] != self.session:
            if self.session is not None:
                last = self.sbars[-1]
                for f in self.armed:
                    self._emit(f, 'EXPIRED_SESSION_END', last)
                self.prev_hl = self.cur_hl
            self.session, self.sbars, self.highs, self.lows, self.armed = b['session'], [], [], [], []
            self.cur_hl, self.or_hl = None, None
        self.i += 1
        b = {**b, 'i': self.i}
        prev = self.sbars[-1] if self.sbars else None
        self.sbars.append(b)
        self._atr_update(b)
        self.cur_hl = (b['high'], b['low']) if self.cur_hl is None else (max(self.cur_hl[0], b['high']), min(self.cur_hl[1], b['low']))
        if self.p['or_start'] <= b['minute'] < self.p['or_end']:
            self.or_hl = (b['high'], b['low']) if self.or_hl is None else (max(self.or_hl[0], b['high']), min(self.or_hl[1], b['low']))
        self._resolve(b)
        atr = self.atr
        new_pivot = self._pivots()          # pivots are tracked from the first bar; formations need a warmed ATR
        if atr is None or atr <= 0:
            return
        if new_pivot:
            self._pivot_formations(b, atr)
        self._flags(b, atr)
        if prev is not None:
            self._levels(b, prev, atr)

    def _pivots(self):
        n = len(self.sbars)
        if n < 5:
            return False
        w = self.sbars[-5:]
        mid, others = w[2], w[:2] + w[3:]
        new = False
        if all(mid['high'] > o['high'] for o in others):
            self.highs.append((mid['i'], mid['high']))
            new = True
        if all(mid['low'] < o['low'] for o in others):
            self.lows.append((mid['i'], mid['low']))
            new = True
        return new

    def _pivot_formations(self, b, atr):
        tol, sep, H, L, t = self.p['tol_atr'] * atr, self.p['sep'], self.highs, self.lows, b['end_utc']
        k = lambda name, *piv: (name, self.session) + tuple(x[0] for x in piv)
        if len(H) >= 2:
            a, c = H[-2], H[-1]
            mids = [x for x in L if a[0] < x[0] < c[0]]
            if c[0] - a[0] >= sep and abs(c[1] - a[1]) <= tol and mids:
                neck = min(x[1] for x in mids)
                top = max(a[1], c[1])
                self._arm(Formation('DOUBLE_TOP', -1, t, b['i'], up=top, down=neck, inval=top, height=top - neck, key=k('DOUBLE_TOP', a, c)))
        if len(L) >= 2:
            a, c = L[-2], L[-1]
            mids = [x for x in H if a[0] < x[0] < c[0]]
            if c[0] - a[0] >= sep and abs(c[1] - a[1]) <= tol and mids:
                neck = max(x[1] for x in mids)
                bot = min(a[1], c[1])
                self._arm(Formation('DOUBLE_BOTTOM', 1, t, b['i'], up=neck, down=bot, inval=bot, height=neck - bot, key=k('DOUBLE_BOTTOM', a, c)))
        if len(H) >= 3:
            a, m, c = H[-3:]
            sepd = m[0] - a[0] >= sep and c[0] - m[0] >= sep
            between = [x for x in L if a[0] < x[0] < c[0]]
            if sepd and max(a[1], m[1], c[1]) - min(a[1], m[1], c[1]) <= tol and between:
                neck, top = min(x[1] for x in between), max(a[1], m[1], c[1])
                self._arm(Formation('TRIPLE_TOP', -1, t, b['i'], up=top, down=neck, inval=top, height=top - neck, key=k('TRIPLE_TOP', a, m, c)))
            if sepd and abs(a[1] - c[1]) <= tol and m[1] > max(a[1], c[1]) + tol and len(between) >= 2:
                neck = (between[-1][1] + between[-2][1]) / 2
                self._arm(Formation('HEAD_AND_SHOULDERS', -1, t, b['i'], up=m[1], down=neck, inval=m[1], height=m[1] - neck, key=k('HEAD_AND_SHOULDERS', a, m, c)))
        if len(L) >= 3:
            a, m, c = L[-3:]
            sepd = m[0] - a[0] >= sep and c[0] - m[0] >= sep
            between = [x for x in H if a[0] < x[0] < c[0]]
            if sepd and max(a[1], m[1], c[1]) - min(a[1], m[1], c[1]) <= tol and between:
                neck, bot = max(x[1] for x in between), min(a[1], m[1], c[1])
                self._arm(Formation('TRIPLE_BOTTOM', 1, t, b['i'], up=neck, down=bot, inval=bot, height=neck - bot, key=k('TRIPLE_BOTTOM', a, m, c)))
            if sepd and abs(a[1] - c[1]) <= tol and m[1] < min(a[1], c[1]) - tol and len(between) >= 2:
                neck = (between[-1][1] + between[-2][1]) / 2
                self._arm(Formation('INVERSE_HEAD_AND_SHOULDERS', 1, t, b['i'], up=neck, down=m[1], inval=m[1], height=neck - m[1], key=k('INVERSE_HEAD_AND_SHOULDERS', a, m, c)))
        if len(H) >= 2 and len(L) >= 2:
            h1, h2, l1, l2 = H[-2], H[-1], L[-2], L[-1]
            if min(h2[0] - h1[0], l2[0] - l1[0]) >= sep:
                up, dn = (h1[1] + h2[1]) / 2, (l1[1] + l2[1]) / 2
                hgt = up - dn
                piv = (h1, h2, l1, l2)
                if abs(h2[1] - h1[1]) <= tol and l2[1] > l1[1] + tol:
                    self._arm(Formation('ASCENDING_TRIANGLE', 1, t, b['i'], up=up, down=l2[1], inval=l2[1], height=up - l1[1], key=k('ASCENDING_TRIANGLE', *piv)))
                if abs(l2[1] - l1[1]) <= tol and h2[1] < h1[1] - tol:
                    self._arm(Formation('DESCENDING_TRIANGLE', -1, t, b['i'], up=h2[1], down=dn, inval=h2[1], height=h1[1] - dn, key=k('DESCENDING_TRIANGLE', *piv)))
                if h2[1] < h1[1] - tol and l2[1] > l1[1] + tol:
                    self._arm(Formation('SYMMETRICAL_TRIANGLE', 0, t, b['i'], up=up, down=dn, height=h1[1] - l1[1], key=k('SYMMETRICAL_TRIANGLE', *piv)))
                if abs(h2[1] - h1[1]) <= tol and abs(l2[1] - l1[1]) <= tol and hgt >= self.p['rect_min_atr'] * atr:
                    self._arm(Formation('RECTANGLE', 0, t, b['i'], up=up, down=dn, height=hgt, key=k('RECTANGLE', *piv)))
                sh = (h2[1] - h1[1]) / (h2[0] - h1[0])
                sl = (l2[1] - l1[1]) / (l2[0] - l1[0])
                wh = max(h1[1], h2[1]) - min(l1[1], l2[1])
                if sh > 0 and sl > 0 and sl > sh:
                    self._arm(Formation('RISING_WEDGE', -1, t, b['i'], lines=(h1, h2, l1, l2), height=wh, key=k('RISING_WEDGE', *piv)))
                if sh < 0 and sl < 0 and sh < sl:
                    self._arm(Formation('FALLING_WEDGE', 1, t, b['i'], lines=(h1, h2, l1, l2), height=wh, key=k('FALLING_WEDGE', *piv)))

    def _flags(self, b, atr):
        n, fb, pb = len(self.sbars), self.p['flag_bars'], self.p['pole_bars']
        if n < fb + pb + 1:
            return
        cons = self.sbars[-fb:]
        pole_end, pole_start = self.sbars[-fb - 1], self.sbars[-fb - pb - 1]
        move = pole_end['close'] - pole_start['close']
        xs = list(range(fb))
        mx = sum(xs) / fb
        slope = lambda ys: sum((x - mx) * (y - sum(ys) / fb) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
        hs, ls = slope([c['high'] for c in cons]), slope([c['low'] for c in cons])
        hi, lo = max(c['high'] for c in cons), min(c['low'] for c in cons)
        if move == 0 or abs(move) < self.p['pole_atr'] * atr:
            return
        retr = (pole_end['close'] - lo) / abs(move) if move > 0 else (hi - pole_end['close']) / abs(move)
        if retr > self.p['retr']:
            return
        d = 1 if move > 0 else -1
        if any(f.pattern.endswith(('FLAG', 'PENNANT')) and f.direction == d for f in self.armed):
            return
        pennant = hs < 0 < ls
        flag = (hs < 0 and ls < 0) if d == 1 else (hs > 0 and ls > 0)
        name = ('BULLISH_' if d == 1 else 'BEARISH_') + ('PENNANT' if pennant else 'FLAG' if flag else '')
        if not (pennant or flag):
            return
        self._arm(Formation(name, d, b['end_utc'], b['i'], up=hi, down=lo, inval=lo if d == 1 else hi, height=abs(move),
                            key=(name, self.session, b['i'])))

    def _levels(self, b, prev, atr):
        levels = {}
        if self.prev_hl:
            levels['PREV_SESSION_HIGH'], levels['PREV_SESSION_LOW'] = self.prev_hl
        if self.or_hl and b['minute'] >= self.p['or_end']:
            levels['OR_HIGH'], levels['OR_LOW'] = self.or_hl
        z = self.p['zone_atr'] * atr
        for name, lv in levels.items():
            for d in (1, -1):
                edge = lv + d * z
                if not (d * (prev['close'] - edge) <= 0 < d * (b['close'] - edge)):
                    continue
                if any(f.pattern == 'LEVEL_BREAK' and f.level_name == name and f.direction == d for f in self.armed):
                    continue
                self._arm(Formation('LEVEL_BREAK', d, b['end_utc'], b['i'], level=lv, level_name=name, zone=z,
                                    extreme=b['high'] if d == 1 else b['low'], key=('LEVEL_BREAK', name, d, self.session, b['i'])))

    def _resolve(self, b):
        keep = []
        c = b['close']
        for f in self.armed:
            if f.armed_index == b['i']:
                keep.append(f)
                continue
            f.bars += 1
            if f.pattern == 'LEVEL_BREAK':
                d, lv, z = f.direction, f.level, f.zone
                f.extreme = max(f.extreme, b['high']) if d == 1 else min(f.extreme, b['low'])
                if f.bars <= self.p['sweep_bars'] and d * (c - (lv - d * z)) < 0:
                    self._emit(f, 'CONFIRMED', b, direction=-d, breakout=lv - d * z, inval=f.extreme, sub='SWEEP_REVERSAL', level=f.level_name)
                    self.events[-1].pattern = 'SWEEP_REVERSAL'
                    risk = abs(c - f.extreme)
                    self.events[-1].target = c - d * 2 * risk
                    continue
                if b['low'] <= lv + z and b['high'] >= lv - z and d * (c - (lv + d * z)) > 0:
                    self._emit(f, 'CONFIRMED', b, direction=d, breakout=lv + d * z, inval=lv - d * z, sub='BREAKOUT_RETEST', level=f.level_name)
                    self.events[-1].pattern = 'BREAKOUT_RETEST'
                    self.events[-1].target = c + d * 2 * abs(c - (lv - d * z))
                    continue
                if f.bars >= self.p['retest_bars']:
                    self._emit(f, 'EXPIRED', b, level=f.level_name)
                    continue
                keep.append(f)
                continue
            if f.lines:
                h1, h2, l1, l2 = f.lines
                up, dn = self._line(h1, h2, b['i']), self._line(l1, l2, b['i'])
            else:
                up, dn = f.up, f.down
            side = 1 if c > up else -1 if c < dn else 0
            limit = self.p['flag_bars'] if f.pattern.endswith(('FLAG', 'PENNANT')) else self.p['max_bars']
            if side and f.direction in (0, side):
                brk, inv = (up, dn) if side == 1 else (dn, up)
                if f.inval is not None and f.direction != 0:
                    inv = f.inval
                self._emit(f, 'CONFIRMED', b, direction=side, breakout=brk, inval=inv, target=brk + side * f.height)
            elif side:
                self._emit(f, 'FAILED', b)
            elif f.bars >= limit:
                self._emit(f, 'EXPIRED', b)
            else:
                keep.append(f)
        self.armed = keep
