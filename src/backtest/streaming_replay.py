"""Bounded session adapter for the unchanged replay engines (not a new fill model).

A persistent engine keeps causal indicators and account state. Only completed
session output is drained. No raw prices or growing result arrays are retained.
"""
from __future__ import annotations

import math
from collections import UserList

from src.backtest import replay_engine as replay
from src.backtest import replay_resting_limit as resting
from src.backtest import research_execution as execution

MODELS = {
    replay.EXECUTION_MODEL: replay.ReplayEngine,
    resting.EXECUTION_MODEL: resting.RestingLimitEngine,
    'replay_resting_limit_v2': resting.RestingLimitV2Engine,
}


class CountedBuffer(UserList):
    """Keep global len() for the engine's trade_index, but only this session's rows."""
    def __init__(self):
        super().__init__()
        self.total = 0

    def append(self, item):
        self.total += 1
        self.data.append(item)

    def __len__(self):
        return self.total

    def clear(self):
        self.data.clear()


class OnlineMetrics:
    """Same economic definitions as research_execution.metrics, constant state.

    Welford's daily variance and sequential sums differ from numpy's reduction
    order by floating-point roundoff; fills and the engine event chain are exact.
    """
    def __init__(self):
        self.n = self.days = self.active_days = self.streak = self.worst = self.ambiguous = 0
        self.net = self.win = self.loss = self.r = self.gross = self.fees = 0.
        self.available = self.mfe_lo = self.mfe_hi = 0.
        self.closed_peak = self.closed_dd = self.mark_peak = self.mark_dd = 0.
        self.upper_peak = self.upper_dd = self.mean = self.m2 = 0.

    def consume(self, engine):
        for row in engine.equity.data:
            self.mark_peak = max(self.mark_peak, row['close_equity'])
            self.mark_dd = max(self.mark_dd, self.mark_peak - row['close_equity'])
            self.upper_peak = max(self.upper_peak, row['possible_maximum'])
            self.upper_dd = max(self.upper_dd, self.upper_peak - row['possible_minimum'])
        for t in engine.trades.data:
            self.n += 1
            value = t['net_pnl']
            self.net += value
            self.win += max(0., value)
            self.loss += max(0., -value)
            self.r += t['net_r']
            self.gross += t['gross_pnl']
            self.fees += t['fees']
            self.ambiguous += t['ambiguous_stop_target']
            self.closed_peak = max(self.closed_peak, self.net)
            self.closed_dd = max(self.closed_dd, self.closed_peak - self.net)
            self.streak = self.streak + 1 if value < 0 else 0
            self.worst = max(self.worst, self.streak)
            scale = execution.PRODUCTS[t['product']]['point'] * t['quantity']
            self.available += t['session_available_mfe_points'] * scale
            self.mfe_lo += t['mfe_lower_points'] * scale
            self.mfe_hi += t['mfe_upper_points'] * scale
        for day in engine.sessions.data:
            self.days += 1
            self.active_days += day['trades'] > 0
            delta = day['net_pnl'] - self.mean
            self.mean += delta / self.days
            self.m2 += delta * (day['net_pnl'] - self.mean)

    def result(self, account):
        return {
            'trades': self.n, 'distinct_sessions': self.active_days, 'evaluated_sessions': self.days,
            'net_profit': self.net, 'profit_factor': self.win / self.loss if self.loss else None,
            'profit_factor_status': 'DEFINED' if self.loss else 'NO_LOSSES' if self.win else 'ZERO_GROSS_PNL' if self.n else 'NO_TRADES',
            'average_expectancy': self.net / self.n if self.n else None,
            'average_net_r': self.r / self.n if self.n else None,
            'closed_trade_max_drawdown': self.closed_dd, 'minute_close_max_drawdown': self.mark_dd,
            'intrabar_max_drawdown_upper_bound': self.upper_dd, 'worst_losing_streak': self.worst,
            'net_over_marked_drawdown': self.net / self.mark_dd if self.mark_dd else None,
            'net_over_conservative_drawdown': self.net / self.upper_dd if self.upper_dd else None,
            'daily_sharpe_annualized': self.mean / math.sqrt(self.m2 / (self.days - 1)) * math.sqrt(252) if self.days > 1 and self.m2 > 0 else None,
            'net_capture_of_entry_to_flat_favorable_move_pct': self.net / self.available * 100 if self.available > 0 else None,
            'gross_move_capture_pct_bounds': sorted([100 * self.gross / self.mfe_hi, 100 * self.gross / self.mfe_lo]) if self.mfe_hi > 0 and self.mfe_lo > 0 else [None, None],
            'topstep_mll_status': account.status, 'mll_breach_time': account.breach, 'final_eod_floor': account.floor,
            'ambiguous_stop_target_bars': self.ambiguous, 'fees': self.fees,
        }


def validate_config(config, model):
    if config.get('tf') not in (5, 15) or config.get('family') not in ('OR_RETEST', 'TREND_PULLBACK', 'STRUCTURE_RECLAIM'):
        raise ValueError('Unsupported registered rule family/timeframe')
    if config.get('htf') is not True or config.get('reward_risk') != {'2R': 2, '3R': 3}.get(config.get('exit')):
        raise ValueError('Fixed exit and reward/risk must agree; HTF must be enabled')
    if model not in MODELS:
        raise ValueError('Unsupported execution model')


def run_sessions(frames, config, info, *, model='replay_resting_limit_v2', slip=1,
                 product='MNQ', strategy_cls=replay.RegisteredRules, sink=None):
    """Consume one complete RTH session at a time; never concatenate frames.

    ``info.admitted_sessions`` is an ordered, exact allowlist including warmup.
    ``sink(kind, row)`` must consume synchronously, never retain price history.
    Summary-only mode hashes output instead of storing it (see stream agent).
    """
    expected = info['admitted_sessions']
    if not expected or len(expected) > 20000 or expected != sorted(set(expected)):
        raise ValueError('Expected a bounded, ordered unique session allowlist')
    if not set(info['evaluation_sessions']) <= set(expected) or not set(info.get('roll_sessions', [])) <= set(expected):
        raise ValueError('Evaluation/roll sessions outside admission')
    validate_config(config, model)
    cls = MODELS[model]
    engine = None
    metrics = OnlineMetrics()
    count = bars = max_buffer = 0
    last_epoch = None
    for frame in frames:
        if count >= len(expected) or len(frame) != 390:
            raise ValueError('Unexpected or incomplete session (390 RTH bars required)')
        data = replay.MinuteData(frame)
        day = expected[count]
        if set(data.session) != {day} or data.gaps or data.minute[-1] != replay.LAST_MINUTE:
            raise ValueError('Session differs from admission or contains missing minutes')
        if set(frame.instrument.astype(str)) != {product} or len(set(data.contract)) != 1:
            raise ValueError('Mixed instrument or intraday contract switch')
        if last_epoch is not None and data.start_utc[0] <= last_epoch:
            raise ValueError('Session order is not strictly increasing')
        last_epoch = data.start_utc[-1]
        if engine is None:
            engine = cls(data, config, info, product=product, slip=slip, strategy_cls=strategy_cls, retain_events=False)
            for name in ('trades', 'decisions', 'sessions', 'equity'):
                setattr(engine, name, CountedBuffer())
        else:
            # Cursor indexes only the current data buffer; engine clock and rule
            # bar indexes, pending state, hash chain, equity and EMAs remain live.
            engine.data, engine.cursor = data, 0
        engine.run()
        if not engine.day_closed or engine.position is not None or engine.pending_order is not None:
            raise ValueError('Unsettled session boundary; cannot publish/drain mutable rows')
        metrics.consume(engine)
        count += 1
        bars += data.n
        buffered = sum(len(getattr(engine, n).data) for n in ('trades', 'decisions', 'sessions', 'equity'))
        max_buffer = max(max_buffer, buffered)
        if sink:
            for name, kind in (('trades', 'trade'), ('decisions', 'decision'), ('sessions', 'session'), ('equity', 'equity')):
                for row in getattr(engine, name).data:
                    sink(kind, row)
            sink('session_hash', {'session': day, 'sha256': engine.chain})
        for name in ('trades', 'decisions', 'sessions', 'equity'):
            getattr(engine, name).clear()
        engine.session_hashes.clear()
        engine.hindsight.clear()
    if count != len(expected):
        raise ValueError('Source ended before all admitted sessions arrived')
    return {'model': model, 'slip': slip, 'bars': bars, 'sessions': count,
            'chain_sha256': engine.chain, 'metrics': metrics.result(engine.account),
            'max_session_bars': 390, 'max_buffered_result_rows': max_buffer,
            'broker_execution_enabled': False, 'promotion_allowed': False}
