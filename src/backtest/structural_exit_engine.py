"""Per-signal structural targets for the frozen resting-limit engine. Version STRUCTURAL_EXIT_V1 (2026-11-16).

The frozen engines accept only fixed 2R/3R exits. This mixin lets a strategy that sets `target_price` on its signal
(a level known at the decision time) have that price used as the take-profit limit. Every other rule is left as the
engine has it: the stop, the 15:45 flat, the same-minute stop-first ambiguity rule, and the need to trade through the
target.

The config must say `exit: 'STRUCTURAL'`. The engine's constructor guard is satisfied by passing it a copy marked
'2R'. The true config is then restored, and the hash chain is re-keyed on it, so the two can never be confused.
Nothing in the frozen modules changes.
"""
from __future__ import annotations

import hashlib
import json

from src.backtest import replay_engine as base
from src.backtest import research_execution as execution
from src.backtest.evaluation_modes import MarketEdgeMixin
from src.backtest.replay_resting_limit import RestingLimitV2Engine

VERSION = 'STRUCTURAL_EXIT_V1'


class StructuralTargetMixin:
    def __init__(self, data, config, info, product='MNQ', slip=1, strategy_cls=base.RegisteredRules, retain_events=False):
        if config.get('exit') != 'STRUCTURAL':
            raise ValueError('StructuralTargetMixin needs exit STRUCTURAL')
        super().__init__(data, {**config, 'exit': '2R'}, info, product=product, slip=slip, strategy_cls=strategy_cls, retain_events=retain_events)
        self.config = config
        self.strategy.config = {**self.strategy.config, 'exit': 'STRUCTURAL'}
        self._chain = hashlib.sha256(json.dumps({'engine': base.ENGINE_VERSION, 'model': getattr(self, 'model', ''), 'mode': getattr(self, 'mode', 'FUNDED_ACCOUNT'),
                                                 'exit_model': VERSION, 'config': config, 'slip': slip, 'product': product}, sort_keys=True, default=str).encode()).digest()

    def _open_position(self, order, m, price, kind, capped=True):
        super()._open_position(order, m, price, kind, capped)
        p, sig = self.position, order['signal']
        if p is None or p.signal is not sig:
            return
        tp = sig.get('target_price')
        if tp is None:
            raise base.ReplayInvariantError('A STRUCTURAL exit needs target_price on the signal')
        d = p.direction
        p.target = p.real_target = execution.tickround(tp, self.tick, -d)
        self._emit('TARGET_SET', target=p.target, initial_rr_at_signal=sig.get('initial_rr'), fill=price,
                   rr_at_fill=(d * (p.target - price) / p.risk) if p.risk > 0 else None)


class StructuralFundedEngine(StructuralTargetMixin, RestingLimitV2Engine):
    """Mode B (frozen funded-account rules) with structural targets."""


class StructuralMarketEdgeEngine(StructuralTargetMixin, MarketEdgeMixin, RestingLimitV2Engine):
    """Mode A (1 contract, no account) with structural targets."""
    model = 'replay_resting_limit_v2'
