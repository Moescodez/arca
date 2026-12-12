"""MNQ_INTRADAY_MOMENTUM_1515_V1: market intraday momentum, adapted to the engine's 15:45 flat. Frozen 2026-11-16.

Evidence: Baltussen, Da, Lammers & Martens (2021), "Hedging demand and market intraday momentum", Journal of
Financial Economics 142(1): on 60+ futures, the return from the previous close to late afternoon predicts the final
half-hour return, attributed to option dealers' gamma hedging. Gao, Han, Li & Zhou (2018, JFE) show the same for SPY.
No intraday-momentum or late-day trial exists in ARCA's registry (checked 2026-11-16).

Adaptation (disclosed): the frozen replay engine forces every position flat at 15:45 ET, and the admitted MNQ data is
the 09:30-15:59 regular session. The literature's window is 15:30-16:00; this test uses 15:15-15:45.

Frozen rules:
- Predictor r = close of the 15:14 minute / last close of the previous admitted session (its 15:59 minute) - 1.
  Overnight is included, as in the literature. No trade if r == 0 or the previous session is unknown.
- Signal at the completion of the 15:10-15:14 five-minute bar (signal time 15:15); direction = sign(r).
- Entry through the engine's IOC order on the next minute (limit = close + 1 tick in the trade direction).
- Protective stop: 1.0 x the median 15:15-15:44 high-low range of the 20 previous complete sessions (causal), rounded
  away to the tick. No signal until 20 previous ranges exist.
- Exit: 3R target (rarely reached with this stop) or the engine's forced flat at 15:45, which is the intended exit.
- One trade a session. No other filter.
"""
from __future__ import annotations

import statistics

from src.backtest import research_execution as execution
from src.backtest.replay_engine import RegisteredRules

STRATEGY_ID = 'MNQ_INTRADAY_MOMENTUM_1515_V1'
SIGNAL_BAR_END = 915          # 15:15 ET, end of the 15:10-15:14 bar
RANGE_START, RANGE_END = 915, 945   # minutes 15:15..15:44
LOOKBACK = 20
CONFIG = {'id': STRATEGY_ID, 'family': 'INTRADAY_MOMENTUM', 'tf': 5, 'exit': '3R', 'reward_risk': 3,
          'window': '15:15-15:45 (engine flat)', 'predictor': 'previous close to 15:14'}


class IntradayMomentum(RegisteredRules):
    def __init__(self, config, evaluation_sessions, tick=.25):
        super().__init__(config, evaluation_sessions, tick)
        self.cur = None
        self.prev_close = None        # last close of the previous session
        self.last_close = None
        self.rhi = self.rlo = None
        self.rcount = 0
        self.ranges = []              # completed sessions' 15:15-15:44 ranges

    def on_minute(self, m, emit):
        if m.session != self.cur:
            if self.cur is not None:
                self.prev_close = self.last_close
                if self.rcount == RANGE_END - RANGE_START:
                    self.ranges.append(self.rhi - self.rlo)
            self.cur, self.rhi, self.rlo, self.rcount = m.session, None, None, 0
        self.last_close = m.close
        if RANGE_START <= m.et_minute < RANGE_END:
            self.rhi = m.high if self.rhi is None else max(self.rhi, m.high)
            self.rlo = m.low if self.rlo is None else min(self.rlo, m.low)
            self.rcount += 1
        return super().on_minute(m, emit)

    def _on_entry_bar(self, r, emit):
        self.previous = r
        if r.end_minute != SIGNAL_BAR_END or r.session not in self.evaluation:
            return None
        ready = self.prev_close is not None and len(self.ranges) >= LOOKBACK
        ret = (r.close / self.prev_close - 1) if self.prev_close else 0.0
        d = (1 if ret > 0 else -1 if ret < 0 else 0) if ready else 0
        dist = statistics.median(self.ranges[-LOOKBACK:]) if ready else None
        blockers = [] if not d or (dist and dist > 0 and r.volume > 0) else ['No stop distance or no volume']
        emit('RULE_EVAL', bar_start=r.iso_start, bar_end=r.iso_end, bar_start_utc=r.start_utc, bar_end_utc=r.end_utc, family=self.family,
             checks=[{'rule': 'Predictor: previous close to 15:14', 'pass': bool(d), 'detail': f'prev {self.prev_close}, close {r.close}, r {ret:.6f}'},
                     {'rule': '20 previous late-session ranges', 'pass': ready, 'detail': f'{len(self.ranges)} ranges, stop distance {dist}'}],
             candidate=d, blockers=blockers, result='SIGNAL' if d and not blockers else 'FILTERED' if d else 'NO_SETUP')
        if not d or blockers:
            return None
        return {'config': self.config['id'], 'session': r.session, 'contract': r.contract, 'signal_time': r.iso_end, 'direction': d,
                'signal_close': float(r.close), 'stop': execution.tickround(r.close - d * dist, self.tick, -d),
                'limit': float(r.close) + d * self.tick, 'prior5_volume': float(r.volume), 'htf_aligned': True, 'signal_eligible': True,
                'reason': 'ELIGIBLE', 'setup': self.family, 'volatility_regime': 'UNCLASSIFIED', 'atr': 0., 'predictor': ret,
                'stop_distance': dist}
