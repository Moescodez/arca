"""Causal market context: indicator and structure values knowable at a decision time. Version CAUSAL_CONTEXT_V1.

Feed it every completed 1-minute bar in order, through `add_minute`. It builds 5-minute bars on the session clock,
only from bars that have finished. `snapshot()` returns only what was known at the close of the last minute fed.

Definitions are frozen, and the settings are conventional rather than optimised:
- **Session VWAP:** cumulative (typical price x volume) / volume, from 09:30. The slope is VWAP now minus VWAP 30 minutes earlier, in ticks.
- **RSI14:** Wilder's RSI on completed 5-minute closes, carried across sessions.
- **EMA20 / EMA200:** on completed 5-minute closes (pandas `ewm(adjust=False)` recursion), carried across sessions.
- **ATR14:** Wilder ATR of completed 5-minute bars. The true range uses the previous 5-minute close, including across sessions.
- **RVOL:** volume of the latest completed 5-minute bar / the median volume of the same time slot over the previous 20 complete sessions. None until 20 sessions exist.
- **Swing pivots (5-minute):** a high (low) is a pivot when it is strictly above (below) the 2 bars on each side. It becomes known only when the 2nd right-hand bar completes, which is recorded as `known_utc`.
- **Previous session (daily):** the high, low and close of the last complete session. A session is complete only after its last minute has been fed.
- **Daily EMA20** of completed session closes. Today's unfinished session never enters it.
"""
from __future__ import annotations

import statistics
from collections import deque

SLOT = 5
OPEN = 570
PIVOT_K = 2
RVOL_SESSIONS = 20


class _EMA:
    def __init__(self, span):
        self.a, self.v = 2.0 / (span + 1.0), None

    def add(self, x):
        self.v = x if self.v is None else self.v + self.a * (x - self.v)
        return self.v


class _Wilder:
    def __init__(self, n):
        self.n, self.v, self.seed = n, None, []

    def add(self, x):
        if self.v is None:
            self.seed.append(x)
            if len(self.seed) == self.n:
                self.v = sum(self.seed) / self.n
        else:
            self.v = (self.v * (self.n - 1) + x) / self.n
        return self.v


class CausalContext:
    def __init__(self, tick=.25):
        self.tick = tick
        self.session = None
        self.ema20, self.ema200 = _EMA(20), _EMA(200)
        self.gain, self.loss, self.atr = _Wilder(14), _Wilder(14), _Wilder(14)
        self.daily_ema = _EMA(20)
        self.prev_close5 = None
        self.slot_history: dict[int, deque] = {}
        self.today_slots: dict[int, float] = {}
        self.bars5: list[dict] = []           # today's and earlier completed 5-minute bars (bounded)
        self.pivots: list[dict] = []          # confirmed pivots (bounded)
        self.prev_session = None              # {'high','low','close','session'}
        self.complete_sessions = 0
        self._reset_session(None)
        self.last_minute_end_utc = None
        self.last_bar5 = None

    def _reset_session(self, session):
        self.session = session
        self.cum_pv = self.cum_v = 0.0
        self.vwap_path: list[tuple[int, float]] = []
        self.s_hi = self.s_lo = self.s_close = None
        self.minutes = 0
        self.today_slots = {}
        self._b = None

    def _close_session(self):
        if self.session is None or self.s_hi is None:
            return
        self.prev_session = {'session': self.session, 'high': self.s_hi, 'low': self.s_lo, 'close': self.s_close}
        self.daily_ema.add(self.s_close)
        # Only full sessions enter the RVOL baseline, so a half day cannot distort a slot.
        if self.minutes >= 390:
            for k, v in self.today_slots.items():
                self.slot_history.setdefault(k, deque(maxlen=RVOL_SESSIONS)).append(v)
            self.complete_sessions += 1

    def add_minute(self, m):
        if m.session != self.session:
            self._close_session()
            self._reset_session(m.session)
        self.minutes += 1
        tp = (m.high + m.low + m.close) / 3.0
        self.cum_pv += tp * m.volume
        self.cum_v += m.volume
        vwap = self.cum_pv / self.cum_v if self.cum_v > 0 else tp
        self.vwap_path.append((m.et_minute, vwap))
        self.s_hi = m.high if self.s_hi is None else max(self.s_hi, m.high)
        self.s_lo = m.low if self.s_lo is None else min(self.s_lo, m.low)
        self.s_close = m.close
        self.last_minute_end_utc = m.start_utc + 60
        slot = (m.et_minute - OPEN) // SLOT
        b = self._b
        if b is None or b['slot'] != slot:
            b = self._b = {'slot': slot, 'session': m.session, 'start_utc': m.start_utc, 'open': m.open, 'high': m.high, 'low': m.low,
                           'volume': 0.0, 'n': 0}
        b['high'], b['low'] = max(b['high'], m.high), min(b['low'], m.low)
        b['volume'] += m.volume
        b['n'] += 1
        b['close'] = m.close
        if b['n'] == SLOT:
            self._on_bar5({**b, 'end_utc': m.start_utc + 60})
            self._b = None

    def _on_bar5(self, b):
        c = b['close']
        if self.prev_close5 is not None:
            ch = c - self.prev_close5
            self.gain.add(max(ch, 0.0))
            self.loss.add(max(-ch, 0.0))
            tr = max(b['high'] - b['low'], abs(b['high'] - self.prev_close5), abs(b['low'] - self.prev_close5))
        else:
            tr = b['high'] - b['low']
        self.atr.add(tr)
        self.prev_close5 = c
        b['ema20'], b['ema200'] = self.ema20.add(c), self.ema200.add(c)
        self.today_slots[b['slot']] = b['volume']
        hist = self.slot_history.get(b['slot'])
        b['rvol'] = (b['volume'] / statistics.median(hist)) if hist and len(hist) == RVOL_SESSIONS and statistics.median(hist) > 0 else None
        self.last_bar5 = b
        self.bars5.append(b)
        if len(self.bars5) > 400:
            del self.bars5[:100]
        n = len(self.bars5)
        if n >= 2 * PIVOT_K + 1:
            w = self.bars5[n - 2 * PIVOT_K - 1:]
            mid = w[PIVOT_K]
            others = w[:PIVOT_K] + w[PIVOT_K + 1:]
            if all(mid['high'] > o['high'] for o in others):
                self.pivots.append({'kind': 'high', 'price': mid['high'], 'session': mid['session'], 'formed_utc': mid['start_utc'], 'known_utc': b['end_utc']})
            if all(mid['low'] < o['low'] for o in others):
                self.pivots.append({'kind': 'low', 'price': mid['low'], 'session': mid['session'], 'formed_utc': mid['start_utc'], 'known_utc': b['end_utc']})
            if len(self.pivots) > 300:
                del self.pivots[:100]

    def rsi(self):
        g, l = self.gain.v, self.loss.v
        if g is None or l is None:
            return None
        return 100.0 if l == 0 else 100.0 - 100.0 / (1.0 + g / l)

    def snapshot(self):
        """Everything known at the end of the last minute fed. Never includes an unfinished 5-minute bar's indicators."""
        vw = self.vwap_path[-1][1] if self.vwap_path else None
        earlier = [v for t, v in self.vwap_path if t <= self.vwap_path[-1][0] - 30] if self.vwap_path else []
        b = self.last_bar5 if self.last_bar5 and self.last_bar5['end_utc'] <= (self.last_minute_end_utc or 0) else None
        return {'as_of_utc': self.last_minute_end_utc, 'vwap': vw,
                'vwap_slope_30m_ticks': (vw - earlier[-1]) / self.tick if earlier else None,
                'rsi14_5m': self.rsi(), 'ema20_5m': self.ema20.v, 'ema200_5m': self.ema200.v, 'atr14_5m': self.atr.v,
                'rvol_last5': b['rvol'] if b else None, 'last5_end_utc': b['end_utc'] if b else None,
                'prev_session': dict(self.prev_session) if self.prev_session else None, 'daily_ema20': self.daily_ema.v,
                'complete_sessions': self.complete_sessions}

    def known_pivots(self, as_of_utc):
        return [p for p in self.pivots if p['known_utc'] <= as_of_utc]
