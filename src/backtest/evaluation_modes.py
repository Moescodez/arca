"""Two evaluation modes over identical signals. Methodology version `ARCA_EVAL_MODES_V1` (2026-11-16).

Mode A, MARKET_EDGE: every eligible signal of the permitted window is executed at a constant 1 contract.
  - No simulated account can stop the sample.
  - Removed:
    - the trailing/EOD account floor and its liquidation;
    - the daily loss lock;
    - the daily trade cap;
    - the $250 risk cap and its zero-sizing.
  - Kept, as execution or strategy-structure constraints identical to Mode B:
    - roll-session exclusion;
    - data-gap blocking;
    - one position at a time and the same-bar re-entry lock;
    - the resting-limit fill rules, costs and slippage;
    - gap stops;
    - the 15:45 flat;
    - the 1% liquidity cap.
  - R per trade is net P&L divided by the 1-contract opening risk (stop distance plus slippage, plus fees).
    This is the same convention as Mode B.

Mode B, FUNDED_ACCOUNT: the frozen engines, unchanged (`RestingLimitV2Engine`: $250 cap, 2 trades a day, -$500 daily
lock, $2,000 trailing EOD floor). Used only to ask whether a strategy survives a given account.

Nothing here edits the frozen engines or any saved result. Earlier verdicts made under Mode B stand.
"""
from __future__ import annotations

import hashlib
import json

from src.backtest import replay_engine as base
from src.backtest import research_execution as execution
from src.backtest.replay_resting_limit import RestingLimitV2Engine

METHODOLOGY = 'ARCA_EVAL_MODES_V1'
MARKET_EDGE, FUNDED_ACCOUNT = 'MARKET_EDGE', 'FUNDED_ACCOUNT'
NO_FLOOR = -1e12   # finite so every comparison the frozen manager makes stays well defined
ACCOUNT_RULES = ('ACCOUNT_CLOSED', 'DAILY_TRADE_CAP', 'DAILY_RISK_LOCK', 'RISK_OR_LIQUIDITY_CAP',
                 'ACCOUNT_INTRABAR_LIQUIDATION', 'ACCOUNT_GAP_LIQUIDATION', 'DAILY_INTRABAR_LIQUIDATION', 'DAILY_GAP_LIQUIDATION')


class UnlimitedAccount:
    """An account that never closes. Equity is still tracked so drawdown can be reported."""

    def __init__(self):
        self.high, self.floor, self.status, self.breach = 0., NO_FLOOR, 'SURVIVED', None

    def end_day(self, pnl):
        self.high = max(self.high, pnl)

    def observe(self, pnl, when):
        if pnl != pnl or pnl in (float('inf'), float('-inf')):
            raise ValueError('Nonfinite equity')


class MarketEdgeMixin:
    """Overrides only the account and sizing decisions of a frozen engine class."""
    mode = MARKET_EDGE
    quantity = 1

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.account = UnlimitedAccount()
        self._chain = hashlib.sha256(json.dumps({'engine': base.ENGINE_VERSION, 'model': getattr(self, 'model', 'ioc'), 'mode': self.mode,
                                                 'methodology': METHODOLOGY, 'config': self.config, 'slip': self.slip, 'product': self.product},
                                                sort_keys=True).encode()).digest()

    def _decide(self, signal, m):
        # Same expiry handling as the resting-limit engine, then the decision without account rules.
        if self.pending_order is not None and 'expires_utc' in self.pending_order and self.clock_utc >= self.pending_order['expires_utc']:
            self._expire(self.pending_order, 'ONE_ENTRY_BAR_ELAPSED')
        decision = dict(signal)
        decision['trial_id'] = f"{METHODOLOGY}-{self.mode}-{self.product}-{self.config['id']}-slip{self.slip}"
        reason = None
        worst = signal['direction'] * (signal['limit'] - signal['stop'])
        per = (worst + 3 * self.tick) * self.point + self.fee
        if m.session in self.roll_sessions:
            reason = 'ROLL_SESSION_EXCLUDED'
        elif not signal['signal_eligible']:
            reason = 'HTF_MISMATCH'
        elif self.clock_utc < self.available_utc:
            reason = 'POSITION_OPEN'
        elif self.blocked_by_gap:
            reason = 'DATA_GAP_SESSION_BLOCKED'
        elif worst <= 0:
            reason = 'NONPOSITIVE_STOP_DISTANCE'
        elif self.quantity > int(signal['prior5_volume'] * .01):
            reason = 'LIQUIDITY_CAP_REJECTED'
        decision.update(planned_quantity=self.quantity, risk_cap=None, worst_planned_risk=self.quantity * per)
        decision['disposition'] = reason or 'ORDER_SUBMITTED'
        self.decisions.append(decision)
        self._emit('SIGNAL', direction=signal['direction'], signal_time=signal['signal_time'], signal_close=signal['signal_close'],
                   stop=signal['stop'], limit=signal['limit'], setup=signal['setup'], contract=signal['contract'])
        self._emit('DECISION', disposition=decision['disposition'], signal_time=signal['signal_time'], planned_quantity=self.quantity,
                   risk_cap=None, worst_planned_risk=decision['worst_planned_risk'])
        if reason is None:
            self.pending_order = {'decision': decision, 'signal': signal, 'eligible_utc': self.clock_utc, 'session': m.session,
                                  'quantity': self.quantity, 'expires_utc': self.clock_utc + self.config['tf'] * 60}
            self._emit('ORDER_SUBMITTED', order_type='RESTING_LIMIT_ONE_ENTRY_BAR', direction=signal['direction'], quantity=self.quantity,
                       limit=signal['limit'], eligible=m.iso_end_et, slip_ticks=self.slip)

    def _open_position(self, order, m, price, kind, capped=True):
        super()._open_position(order, m, price, kind, capped=False)
        p = self.position
        if p is not None and p.signal is order['signal']:
            if p.opening_risk > order['decision']['worst_planned_risk'] + 1e-7:
                raise base.ReplayInvariantError('Opening risk exceeds the 1-contract planned risk')
            p.floor = p.daily_floor = NO_FLOOR


class MarketEdgeEngine(MarketEdgeMixin, RestingLimitV2Engine):
    """Mode A on the active execution model, `replay_resting_limit_v2`."""
    model = 'replay_resting_limit_v2'


def signal_keys(engine):
    """The eligible signals an engine saw, independent of what the account did with them."""
    return [(d['session'], d['signal_time'], d['direction'], d['stop'], d['limit']) for d in engine.decisions]


def evaluate_both(data, config, info, product='MNQ', slip=1, strategy_cls=base.RegisteredRules, funded_cls=RestingLimitV2Engine, edge_cls=None):
    """Run Mode A and Mode B over the same data and check they saw the same signals."""
    a = (edge_cls or MarketEdgeEngine)(data, config, info, product=product, slip=slip, strategy_cls=strategy_cls).run()
    b = funded_cls(data, config, info, product=product, slip=slip, strategy_cls=strategy_cls).run()
    sa, sb = signal_keys(a), signal_keys(b)
    # Signals that arrive while a position is open are still recorded as decisions in both modes, so the sets match exactly.
    if sa != sb:
        raise base.ReplayInvariantError('Mode A and Mode B saw different signals; the strategy must not depend on the account')
    return {'methodology': METHODOLOGY, 'signals': len(sa),
            MARKET_EDGE: summarize(a), FUNDED_ACCOUNT: summarize(b), 'engines': {MARKET_EDGE: a, FUNDED_ACCOUNT: b}}


def summarize(engine):
    trades = engine.trades
    out = execution.metrics(trades, engine.sessions, engine.equity, engine.account)
    disp = {}
    for d in engine.decisions:
        disp[d['disposition']] = disp.get(d['disposition'], 0) + 1
    rs = [t['net_r'] for t in trades]
    out.update(mode=getattr(engine, 'mode', FUNDED_ACCOUNT), dispositions=disp, account_truncated=sum(disp.get(k, 0) for k in ACCOUNT_RULES),
               long=_side(trades, 1), short=_side(trades, -1), max_quantity=max((t['quantity'] for t in trades), default=0),
               mean_net_r=sum(rs) / len(rs) if rs else None)
    if out['mode'] == MARKET_EDGE:
        out.update(topstep_mll_status='NOT_APPLICABLE', final_eod_floor=None)
    return out


def _side(trades, d):
    t = [x for x in trades if x['direction'] == d]
    return {'trades': len(t), 'net': sum(x['net_pnl'] for x in t), 'mean_net_r': sum(x['net_r'] for x in t) / len(t) if t else None}
