"""MNQ_ORB15_BREAK_RETEST_OF_V1, structural baseline (order-flow confirmation unavailable). Frozen 2026-11-16.

A new, versioned strategy class for the existing causal replay engine (src/backtest/replay_engine.py), passed as
`strategy_cls`. It does not change the frozen research files or the existing OR_RETEST family, whose rules differ
(prior-close crossing, bullish retest candle, 45-minute retest window, hourly-trend and 15-minute-structure filters,
structure-based stop). See docs/research/MNQ_ORB15_BREAK_RETEST_OF_V1.md.

Frozen rules (research definitions, not a reproduction of the original discretionary strategy):
- Opening range: minutes whose bar starts 09:30:00-09:44:59 ET (et_minute 570-584), from completed minute bars only.
  All 15 minutes must be present, otherwise the session produces no signal. The range is frozen at 09:45.
- Signal bars: completed 5-minute bars on the session clock, ending 09:50-11:30 ET (the engine's WINDOW).
- Breakout: a completed 5-minute close at least 1 tick beyond the range (long: close >= ORH + tick; short: close <=
  ORL - tick). The breakout bar itself is never the retest bar.
- Retest window: the next 6 completed 5-minute bars after the breakout bar.
- Retest zone: the broken boundary +/- 1 tick. A bar retests when its range intersects the zone.
- Retest confirmation: that bar closes beyond the boundary (long: close > ORH; short: close < ORL).
- Invalidation: a bar in the window that closes back inside the range (long: close < ORH; short: close > ORL) without
  confirming; or 6 bars without a confirmed retest. A bar closing exactly at the boundary neither confirms nor
  invalidates.
- One signal per side per session (so at most 2 per session); the engine also caps trades at 2 a day.
- Signal: at the retest bar's close; execution no earlier than the next minute, through the engine's IOC order
  (limit = signal close + 1 tick in the trade direction).
- Stop: 1 tick beyond the retest bar's extreme (long: low - tick; short: high + tick). Target: 2R (reward_risk = 2),
  computed by the engine from the actual entry; the target needs a trade through it; same-minute stop/target
  ambiguity is resolved against the trade by the engine.
- No hourly-trend, structure or order-flow filter. Bars with zero volume cannot signal (the engine's liquidity cap
  needs volume). No overnight positions (engine flat at 15:45 ET).
"""
from __future__ import annotations

from src.backtest import research_execution as execution
from src.backtest.replay_engine import WINDOW, RegisteredRules

STRATEGY_ID = 'MNQ_ORB15_BREAK_RETEST_OF_V1'
OR_START, OR_END = 570, 585          # et_minute of bar starts 09:30 .. 09:44
RETEST_BARS = 6
CONFIG = {'id': STRATEGY_ID, 'family': 'ORB15_BREAK_RETEST', 'tf': 5, 'exit': '2R', 'reward_risk': 2,
          'variant': 'structural_baseline', 'order_flow': 'UNAVAILABLE'}


class ORB15BreakRetest(RegisteredRules):
    """Signal logic only; sizing, fills, costs, daily limits, roll exclusion and logging stay in the engine."""

    def __init__(self, config, evaluation_sessions, tick=.25):
        super().__init__(config, evaluation_sessions, tick)
        self.or_day = None
        self.or_hi = self.or_lo = None
        self.or_minutes = 0
        self.s_day = None
        self.armed = {}
        self.used = set()

    def on_minute(self, m, emit):
        if m.session != self.or_day:
            self.or_day, self.or_hi, self.or_lo, self.or_minutes = m.session, None, None, 0
        if OR_START <= m.et_minute < OR_END:
            self.or_hi = m.high if self.or_hi is None else max(self.or_hi, m.high)
            self.or_lo = m.low if self.or_lo is None else min(self.or_lo, m.low)
            self.or_minutes += 1
        return super().on_minute(m, emit)

    def _on_entry_bar(self, r, emit):
        if r.session != self.s_day:
            self.s_day, self.armed, self.used = r.session, {}, set()
        self.last_entry_bars.append(r)
        self.previous = r
        if r.session not in self.evaluation or not WINDOW[0] <= r.end_minute <= WINDOW[1]:
            return None
        tick, checks, d, extreme = self.tick, [], 0, None
        complete = self.or_minutes == OR_END - OR_START and self.or_hi is not None
        checks.append({'rule': 'Opening range complete (15 minutes, 09:30-09:44)', 'pass': complete,
                       'detail': f'{self.or_minutes} minutes, range {self.or_lo} to {self.or_hi}'})
        if not complete:
            emit('RULE_EVAL', bar_start=r.iso_start, bar_end=r.iso_end, bar_start_utc=r.start_utc, bar_end_utc=r.end_utc,
                 family=self.family, checks=checks, candidate=0, blockers=[], result='NO_SETUP')
            return None
        hi, lo = self.or_hi, self.or_lo
        # 1) pending breakouts: this bar is one of the 6 after its breakout bar
        for side in (1, -1):
            p = self.armed.get(side)
            if p is None:
                continue
            p['bars'] += 1
            level = hi if side == 1 else lo
            in_zone = r.low <= level + tick + 1e-9 and r.high >= level - tick - 1e-9
            holds = side * (r.close - level) > 1e-9
            back_inside = side * (r.close - level) < -1e-9
            confirmed = in_zone and holds and not d
            checks.append({'rule': f'{"Long" if side == 1 else "Short"} retest bar {p["bars"]} of {RETEST_BARS}: reaches the zone and holds',
                           'pass': confirmed, 'detail': f'level {level}, low {r.low}, high {r.high}, close {r.close}'})
            if confirmed:
                d, extreme = side, (r.low if side == 1 else r.high)
                del self.armed[side]
                self.used.add(side)
            elif back_inside or p['bars'] >= RETEST_BARS:
                checks.append({'rule': 'Breakout invalidated', 'pass': True,
                               'detail': 'closed back inside the range' if back_inside else f'no retest within {RETEST_BARS} bars'})
                del self.armed[side]
                self.used.add(side)
        # 2) new breakouts (never the retest bar of the same breakout)
        for side in (1, -1):
            if side in self.used or side in self.armed or side == d:
                continue
            level = hi if side == 1 else lo
            if side * (r.close - level) >= tick - 1e-9:
                self.armed[side] = {'bars': 0, 'breakout_end': r.iso_end}
                checks.append({'rule': f'{"Long" if side == 1 else "Short"} breakout on close (>= 1 tick beyond)', 'pass': True,
                               'detail': f'close {r.close}, level {level}'})
        blockers = ['Signal bar has no volume'] if d and r.volume <= 0 else []
        emit('RULE_EVAL', bar_start=r.iso_start, bar_end=r.iso_end, bar_start_utc=r.start_utc, bar_end_utc=r.end_utc,
             family=self.family, checks=checks, candidate=d, blockers=blockers,
             result='SIGNAL' if d and not blockers else 'FILTERED' if d else 'NO_SETUP', or_high=hi, or_low=lo)
        if not d or blockers:
            return None
        return {'config': self.config['id'], 'session': r.session, 'contract': r.contract, 'signal_time': r.iso_end,
                'direction': d, 'signal_close': float(r.close), 'stop': execution.tickround(extreme - d * tick, tick, -d),
                'limit': float(r.close) + d * tick, 'prior5_volume': float(r.volume), 'htf_aligned': True,
                'signal_eligible': True, 'reason': 'ELIGIBLE', 'setup': self.family, 'volatility_regime': 'UNCLASSIFIED',
                'atr': 0., 'or_high': hi, 'or_low': lo}
