"""The owner's ORB method as a research family: opening range -> strong-volume breakout -> retest -> confirmation ->
structural entry and exit. Version ORB_OWNER_METHOD_V1 (implemented 2026-11-16, not yet registered or run).

This class is for the causal replay engine (`strategy_cls`). Every switch is part of the config, so each variant
(A..F, see `orb_owner_specs.py`) is a distinct, versioned configuration. Nothing is tuned here.

## Rules shared by all variants

- **Opening range:** completed minutes 09:30-09:44 ET; all 15 are required. It is frozen at 09:45.
- **Breakout bar:** a completed 5-minute bar that closes at least 1 tick beyond the range.
  - It must end 09:50-11:30 ET.
  - When `displacement_atr` is set, the close must also clear the level by at least that multiple of ATR14(5m), as known
    before the bar.
  - When `rvol_min` is set, the bar's volume divided by the median volume of its time slot over the previous 20 complete
    sessions must be at least `rvol_min`. If no baseline exists, the bar does not qualify.
- **Retest:** one of the next `retest_bars` completed bars. The breakout bar is never its own retest.
  - The bar's range must reach the level +/- 1 tick.
  - It must close strictly beyond the level.
  - A close back inside the range invalidates the breakout.
  - `retest_touches` counts the bars that reached the zone. `clean_retest_only` accepts only the first touch.
  - A bar that touches but closes exactly at the level is counted as a touch, and the breakout stays alive.
- **Confirmation:**
  - `price`: the retest bar's close beyond the level, as above.
  - `order_flow`: genuine aggressor-side delta at the retest is also required. This raises `OrderFlowUnavailable`
    unless a provider of real aggressor-side data is registered. Candle volume is never substituted.
- **Entry:** the signal comes at the retest bar's close (its `signal_time` is the decision timestamp). The resting
  limit is the close plus 1 tick, for one bar, through the engine.
- **Stop:** structural. It is the retest bar's extreme minus `stop_buffer_ticks` (default 1 tick).
- **Target:** structural, chosen at the decision time.
  - Candidates beyond the limit price are:
    - the previous session's high and low;
    - the 5-minute swing pivots confirmed (`known_utc`) by the signal time, from the last 3 sessions;
    - for shorts, the mirror levels.
  - The target is the nearest candidate at least `min_target_ticks` beyond the limit.
  - R:R = |target - limit| / |limit - stop|. If it is below `min_rr`, the result is NO_TRADE_RR. Farther targets are
    never searched to rescue it.
  - If no candidate exists, the result is NO_TRADE_NO_TARGET.
  - There are no partial exits. The engine closes the trade at 15:45 ET.
- **Signals:** one per side per session.
- **Context:** VWAP, VWAP slope, RSI14, EMA20/200, ATR14, RVOL, the previous session's levels and the hourly trend are
  attached to every signal as features. They are filters only in a variant that names them (`filters`).
"""
from __future__ import annotations

from src.backtest import research_execution as execution
from src.backtest.causal_context import CausalContext
from src.backtest.replay_engine import WINDOW, RegisteredRules

VERSION = 'ORB_OWNER_METHOD_V1'
OR_START, OR_END = 570, 585
DEFAULTS = {'tf': 5, 'exit': 'STRUCTURAL', 'retest_bars': 6, 'rvol_min': None, 'displacement_atr': None, 'clean_retest_only': False,
            'confirmation': 'price', 'stop_buffer_ticks': 1, 'min_target_ticks': 4, 'min_rr': 1.0, 'pivot_sessions': 3, 'filters': []}
FILTERS = {
    # Each returns True when the context supports the trade direction d. Unknown context fails closed.
    'vwap_side': lambda c, d, px: c['vwap'] is not None and d * (px - c['vwap']) > 0,
    'vwap_slope': lambda c, d, px: c['vwap_slope_30m_ticks'] is not None and d * c['vwap_slope_30m_ticks'] > 0,
    'rsi_direction': lambda c, d, px: c['rsi14_5m'] is not None and d * (c['rsi14_5m'] - 50) > 0,
    'ema_alignment': lambda c, d, px: None not in (c['ema20_5m'], c['ema200_5m']) and d * (c['ema20_5m'] - c['ema200_5m']) > 0,
    'hourly_trend': lambda c, d, px: c.get('hourly_trend') == d,
    'daily_trend': lambda c, d, px: c['daily_ema20'] is not None and c['prev_session'] is not None and d * (c['prev_session']['close'] - c['daily_ema20']) > 0,
}


class OrderFlowUnavailable(RuntimeError):
    """Raised when a variant needs aggressor-side data that ARCA does not hold."""


ORDER_FLOW_PROVIDERS: dict[str, object] = {}     # none registered: every futures dataset in ARCA is 1-minute OHLCV


class ORBOwnerMethod(RegisteredRules):
    def __init__(self, config, evaluation_sessions, tick=.25):
        cfg = {**DEFAULTS, **config}
        if cfg['confirmation'] == 'order_flow' and not ORDER_FLOW_PROVIDERS:
            raise OrderFlowUnavailable('Variant needs genuine aggressor-side data; none is admitted. Status: NOT YET TESTABLE.')
        unknown = set(cfg['filters']) - set(FILTERS)
        if unknown:
            raise ValueError(f'Unknown filters {sorted(unknown)}')
        super().__init__(cfg, evaluation_sessions, tick)
        self.cfg = cfg
        self.ctx = CausalContext(tick)
        self.or_day, self.or_hi, self.or_lo, self.or_minutes = None, None, None, 0
        self.s_day, self.armed, self.used = None, {}, set()
        self.session_order: list[str] = []

    def on_minute(self, m, emit):
        if m.session != self.or_day:
            self.or_day, self.or_hi, self.or_lo, self.or_minutes = m.session, None, None, 0
            self.session_order.append(m.session)
        if OR_START <= m.et_minute < OR_END:
            self.or_hi = m.high if self.or_hi is None else max(self.or_hi, m.high)
            self.or_lo = m.low if self.or_lo is None else min(self.or_lo, m.low)
            self.or_minutes += 1
        # Context first: the minute is complete, so the context includes it, exactly as a live trader would see it.
        prior_atr = self.ctx.atr.v
        self.ctx.add_minute(m)
        self._prior_atr = prior_atr
        return super().on_minute(m, emit)

    def _context(self, r):
        c = self.ctx.snapshot()
        if c['as_of_utc'] != r.end_utc:
            raise RuntimeError('Context clock does not match the decision bar')       # guards against look-ahead or lag
        c['hourly_trend'] = self.hour['trend'] if self.hour and self.hour['source_end_utc'] <= r.end_utc else None
        return c

    def _targets(self, d, limit, as_of_utc):
        keep = set(self.session_order[-self.cfg['pivot_sessions'] - 1:])
        levels = []
        prev = self.ctx.prev_session
        if prev:
            levels += [prev['high'], prev['low']]
        for p in self.ctx.known_pivots(as_of_utc):
            if p['kind'] == ('high' if d == 1 else 'low') and p['session'] in keep:
                levels.append(p['price'])
        need = self.cfg['min_target_ticks'] * self.tick
        beyond = sorted((lv for lv in levels if d * (lv - limit) >= need - 1e-9), key=lambda lv: d * (lv - limit))
        return beyond

    def _on_entry_bar(self, r, emit):
        if r.session != self.s_day:
            self.s_day, self.armed, self.used = r.session, {}, set()
        self.previous = r
        if r.session not in self.evaluation or not WINDOW[0] <= r.end_minute <= WINDOW[1]:
            return None
        if self.or_minutes != OR_END - OR_START or self.or_hi is None:
            return None
        tick, cfg = self.tick, self.cfg
        hi, lo = self.or_hi, self.or_lo
        ctx = self._context(r)
        d, extreme, touches = 0, None, 0
        checks = []
        for side in (1, -1):
            p = self.armed.get(side)
            if p is None:
                continue
            p['bars'] += 1
            level = hi if side == 1 else lo
            in_zone = r.low <= level + tick + 1e-9 and r.high >= level - tick - 1e-9
            p['touches'] += int(in_zone)
            holds = side * (r.close - level) > 1e-9
            back_inside = side * (r.close - level) < -1e-9
            clean_ok = not cfg['clean_retest_only'] or p['touches'] == 1
            if in_zone and holds and not d and clean_ok:
                d, extreme, touches, breakout = side, (r.low if side == 1 else r.high), p['touches'], p
                del self.armed[side]
                self.used.add(side)
            elif back_inside or p['bars'] >= cfg['retest_bars'] or (in_zone and holds and not clean_ok):
                checks.append({'rule': 'breakout invalidated', 'side': side, 'why': 'back inside' if back_inside else 'not clean' if in_zone else 'window elapsed'})
                del self.armed[side]
                self.used.add(side)
        for side in (1, -1):
            if side in self.used or side in self.armed or side == d:
                continue
            level = hi if side == 1 else lo
            if side * (r.close - level) < tick - 1e-9:
                continue
            why = []
            atr = self._prior_atr
            if cfg['displacement_atr'] is not None and (atr is None or side * (r.close - level) < cfg['displacement_atr'] * atr - 1e-9):
                why.append('displacement')
            rv = self.ctx.last_bar5['rvol'] if self.ctx.last_bar5 and self.ctx.last_bar5['end_utc'] == r.end_utc else None
            if cfg['rvol_min'] is not None and (rv is None or rv < cfg['rvol_min']):
                why.append('relative volume')
            if why:
                checks.append({'rule': 'breakout rejected', 'side': side, 'why': why})
                self.used.add(side)        # the first breakout of a side decides; a later re-break is not a new setup
                continue
            self.armed[side] = {'bars': 0, 'touches': 0, 'breakout_end': r.iso_end, 'breakout_rvol': rv,
                                'breakout_displacement_ticks': side * (r.close - level) / tick}
        if not d or r.volume <= 0:
            emit('RULE_EVAL', bar_end=r.iso_end, family=self.family, checks=checks, candidate=d, blockers=[], result='NO_SETUP')
            return None
        limit = float(r.close) + d * tick
        stop = execution.tickround(extreme - d * cfg['stop_buffer_ticks'] * tick, tick, -d)
        risk = d * (limit - stop)
        cands = self._targets(d, limit, r.end_utc)
        result, target, rr = 'SIGNAL', None, None
        if risk <= 0:
            result = 'NO_TRADE_STOP'
        elif not cands:
            result = 'NO_TRADE_NO_TARGET'
        else:
            target = cands[0]
            rr = d * (target - limit) / risk
            if rr < cfg['min_rr'] - 1e-9:
                result = 'NO_TRADE_RR'
        failed = [f for f in cfg['filters'] if not FILTERS[f](ctx, d, r.close)]
        if result == 'SIGNAL' and failed:
            result = 'FILTERED'
        emit('RULE_EVAL', bar_end=r.iso_end, family=self.family, checks=checks, candidate=d, blockers=failed, result=result,
             stop=stop, target=target, rr=rr, touches=touches)
        if result != 'SIGNAL':
            self.no_trades = getattr(self, 'no_trades', [])
            self.no_trades.append({'session': r.session, 'signal_time': r.iso_end, 'direction': d, 'result': result, 'rr': rr, 'failed': failed})
            return None
        return {'config': self.config['id'], 'session': r.session, 'contract': r.contract, 'signal_time': r.iso_end, 'direction': d,
                'signal_close': float(r.close), 'stop': stop, 'limit': limit, 'target_price': target, 'initial_rr': rr,
                'prior5_volume': float(r.volume), 'htf_aligned': True, 'signal_eligible': True, 'reason': 'ELIGIBLE', 'setup': self.family,
                'volatility_regime': 'UNCLASSIFIED', 'atr': ctx['atr14_5m'] or 0., 'or_high': hi, 'or_low': lo, 'retest_touches': touches,
                'breakout_rvol': breakout['breakout_rvol'], 'breakout_displacement_ticks': breakout['breakout_displacement_ticks'],
                'context': {k: v for k, v in ctx.items() if k != 'prev_session'}, 'prev_session': ctx['prev_session'], 'version': VERSION}
