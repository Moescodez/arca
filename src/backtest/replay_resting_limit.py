"""Resting-limit execution, version `replay_resting_limit_v1`. Rules: docs/REPLAY_RESTING_LIMIT_MODEL.md.

Sits beside `replay_bar_ioc_v1` and leaves it untouched. Follows the registered entry
rule: a limit rests for one entry bar, then cancels. Tested on synthetic scenarios only.
Nothing in Arca runs it on market data yet, because the Massive licence question is open
and a historical comparison would be a new registered trial. Simulation only.
"""
from __future__ import annotations

import hashlib
import json

from src.backtest import replay_engine as base
from src.backtest import research_execution as execution

EXECUTION_MODEL = "replay_resting_limit_v1"
ORDER_TYPE = "RESTING_LIMIT_ONE_ENTRY_BAR"
UNREACHABLE = 10 ** 9  # Points. Moves a target out of reach for a minute whose order is unknown.


class RestingLimitEngine(base.ReplayEngine):
    """Same clock, rules, sizing and account limits as IOC. Only entry and same-minute sequencing differ."""

    model = EXECUTION_MODEL
    through_ticks = 1  # Ticks a minute must trade beyond the limit for a mid-minute fill. The registered rule is one.
    same_bar_lock = False  # v1 keeps the frozen lock, which lets a signal complete on the exit bar's own close.

    def __init__(self, data, config, info, product="MNQ", slip=1, strategy_cls=base.RegisteredRules, retain_events=False):
        super().__init__(data, config, info, product=product, slip=slip, strategy_cls=strategy_cls, retain_events=retain_events)
        self._chain = hashlib.sha256(json.dumps({"engine": base.ENGINE_VERSION, "model": self.model, "config": config, "slip": slip,
                                                 "product": product}, sort_keys=True).encode()).digest()

    def _emit(self, kind, **payload):
        if kind == "ORDER_SUBMITTED":
            payload.update(order_type=ORDER_TYPE, expires_after_utc=self.clock_utc + self.config["tf"] * 60)
        if kind == "DECISION" and payload.get("disposition") == "POSITION_OPEN" and self.position is None:
            payload["disposition"] = self.decisions[-1]["disposition"] = "SAME_BAR_REENTRY_BLOCKED"
        super()._emit(kind, **payload)

    def _decide(self, signal, m):
        # A new signal arrives at the close that ends the previous order's life, before the next minute's tick.
        if self.pending_order is not None and self.clock_utc >= self.pending_order["expires_utc"]:
            self._expire(self.pending_order, "ONE_ENTRY_BAR_ELAPSED")
        super()._decide(signal, m)
        if self.pending_order is not None and "expires_utc" not in self.pending_order:
            self.pending_order["expires_utc"] = self.clock_utc + self.config["tf"] * 60

    def _close_session(self):
        if self.pending_order is not None:
            self._expire(self.pending_order, "SESSION_CLOSED")
        super()._close_session()

    def _expire(self, order, reason):
        self.pending_order = None
        order["decision"]["disposition"] = "LIMIT_EXPIRED"
        self._emit("ORDER_EXPIRED", reason=reason, limit=order["signal"]["limit"], signal_time=order["signal"]["signal_time"])

    def _resolve_order(self, m):
        order = self.pending_order
        if m.session != order["session"] or m.start_utc >= order["expires_utc"] or m.et_minute >= base.FLAT_MINUTE:
            self._expire(order, "ONE_ENTRY_BAR_ELAPSED")
            return
        signal, d = order["signal"], order["signal"]["direction"]
        tick, limit = self.tick, signal["limit"]
        if d * (m.open - limit) <= 1e-9:
            price = execution.tickround(m.open + d * tick * self.slip, tick, d)
            if d * (price - limit) > 1e-9:
                price = limit
            kind = "AT_OPEN"
        elif (m.low <= limit - tick * self.through_ticks + 1e-9) if d == 1 else (m.high >= limit + tick * self.through_ticks - 1e-9):
            price, kind = limit, "THROUGH"
        else:
            if (m.low <= limit + 1e-9) if d == 1 else (m.high >= limit - 1e-9):
                self._emit("EXECUTION_UNCERTAIN", code="LIMIT_TOUCHED_NOT_TRADED_THROUGH", minute=m.iso_et, open=m.open, high=m.high, low=m.low, close=m.close,
                           note="Price reached the limit without trading a tick beyond it. No fill is assumed, though a real resting order might have filled.")
            return
        self.pending_order = None
        self._open_position(order, m, price, kind)

    def _open_position(self, order, m, price, kind, capped=True):
        signal, decision, d, qty = order["signal"], order["decision"], order["signal"]["direction"], order["quantity"]
        tick = self.tick
        stop = float(signal["stop"])
        risk = d * (price - stop)
        through_stop = risk <= 0
        reward = self.config.get("reward_risk", 2)
        # A fill at or through the stop has no real risk distance. The stop takes it out in this same minute.
        target = execution.tickround(price + d * reward * max(risk, tick), tick, -d)
        planned = decision["worst_planned_risk"]
        opening = planned if through_stop else (risk + self.slip * tick) * self.point * qty + self.fee * qty
        cap = decision["risk_cap"]
        # An uncapped market entry can gap past the planned risk. That is what it measures, so it reports the excess instead.
        if capped and not (opening <= planned + 1e-7 <= cap + 1e-7 and cap <= 250 + 1e-7):
            raise base.ReplayInvariantError("Opening risk exceeds the planned risk cap")
        decision["disposition"] = "FILLED"
        position = base.Position(d, price, stop, target, risk, qty, opening, self.pnl, self.account.floor, self.day_start_pnl - 500, signal, m.iso_et)
        position.fill_kind = kind
        position.real_target = target
        position.entry_open = m.open
        position.planned_risk = planned
        self.position = position
        self.available_utc = 1 << 62
        self.hindsight.append({"trade": None, "direction": d, "entry": price, "best": 0.0})
        self._emit("ORDER_FILLED", direction=d, quantity=qty, price=price, fill_kind=kind, minute_open=m.open, slip_ticks=self.slip if kind == "AT_OPEN" else 0, stop=stop, target=target,
                   initial_risk_usd=opening, contract=signal["contract"], note="No queue position, partial fill or fill probability is modelled.")
        if through_stop:
            self._uncertain(position, m, "FILL_THROUGH_STOP", "The minute opened at or through the stop, so the limit fills and the stop exits at once. This is recorded as a loss, not cancelled.")

    def _manage(self, m):
        p = self.position
        d = p.direction
        if m.et_minute >= base.FLAT_MINUTE:
            super()._manage(m)
            return
        stop_reached = m.low <= p.stop + 1e-9 if d == 1 else m.high >= p.stop - 1e-9
        if p.fill_kind == "THROUGH" and m.iso_et == p.entry_time:
            self._manage_fill_minute(m, p, stop_reached)
            return
        # The open comes first, so a target already through at the open is certain whatever the rest of the minute did.
        if d * (m.open - p.target) >= self.tick - 1e-9:
            self._book_target(m, p)
            return
        super()._manage(m)

    def _manage_fill_minute(self, m, p, stop_reached):
        """The fill came somewhere inside this minute, so a high seen in the range may predate it."""
        d = p.direction
        through = (m.high >= p.target + self.tick - 1e-9) if d == 1 else (m.low <= p.target - self.tick + 1e-9)
        # The close is the minute's last price. A close through the target proves it traded after the fill.
        if not stop_reached and d * (m.close - p.target) >= self.tick - 1e-9:
            self._book_target(m, p)
            return
        if not stop_reached and through:
            self._uncertain(p, m, "TARGET_IN_FILL_MINUTE_NOT_COUNTED", "This minute traded through the target, but that may have come before the limit filled. No target fill is assumed.")
        saved_mfe = p.mfe
        p.target = p.real_target + d * UNREACHABLE
        super()._manage(m)
        if self.position is p:
            p.target = p.real_target
            p.mfe = saved_mfe

    def _book_target(self, m, p):
        d, qty = p.direction, p.quantity
        equity = p.account_pnl + d * (p.target - p.entry) * self.point * qty - self.fee * qty
        low, high = min(p.account_pnl, equity), max(p.account_pnl, equity)
        self.equity.append({"possible_minimum": low, "possible_maximum": high, "time": m.iso_et, "minimum": low, "maximum": high, "close_equity": equity,
                            "exit_minute": True, "session": m.session, "config": self.config["id"], "trade_index": len(self.trades)})
        self.account.observe(low, m.iso_et)
        self._finish_trade(p, m, p.target, "TARGET_" + self.config["exit"], False)

    def _uncertain(self, p, m, code, note):
        if code == "EXIT_IN_ENTRY_MINUTE" and p.fill_kind == "THROUGH":
            code = "EXIT_IN_FILL_MINUTE"
            note = "The limit filled inside this minute and the stop lies inside it too. The stop is assumed to come after the fill."
        super()._uncertain(p, m, code, note)

    def _finish_trade(self, p, m, exit_price, reason, at_open):
        p.target = p.real_target
        super()._finish_trade(p, m, exit_price, reason, at_open)
        # Slippage charged on this trade, kept apart so costs can be reported by source.
        trade = self.trades[-1]
        value = self.point * p.quantity
        trade["fill_kind"] = p.fill_kind
        trade["entry_slippage_usd"] = abs(p.entry - p.entry_open) * value if p.fill_kind == "AT_OPEN" else 0.0
        trade["exit_slippage_usd"] = 0.0 if reason.startswith("TARGET") else self.slip * self.tick * value
        trade["entry_minute_open"] = p.entry_open
        if self.same_bar_lock:
            # One second past the exit bar's close, so a signal completing on that close is refused.
            self.available_utc += 1


class RestingLimitV2Engine(RestingLimitEngine):
    """`replay_resting_limit_v2`: v1 plus the specification's "no same-bar reentry after an exit".

    The active model for new research. A signal on the bar that holds the exit is refused,
    so the next bar is the first that can signal.
    """
    model = "replay_resting_limit_v2"
    same_bar_lock = True


class FillOnTouchEngine(RestingLimitEngine):
    """Sensitivity only: the most generous reading, where a touch of the limit fills."""
    model = "replay_resting_limit_v1_touch_sensitivity"
    through_ticks = 0


class TwoTicksThroughEngine(RestingLimitEngine):
    """Sensitivity only: a stricter reading of fill probability, needing two ticks through."""
    model = "replay_resting_limit_v1_two_tick_sensitivity"
    through_ticks = 2


class MarketEntryEngine(RestingLimitEngine):
    """Sensitivity only, not a registered order type: the next open plus the ticks, with no price limit.

    Bounds how much the limit itself decides which signals trade. A fill at or through the
    stop is recorded as a loss, and the order never rests.
    """
    model = "replay_market_entry_v1_sensitivity"

    def _resolve_order(self, m):
        order = self.pending_order
        if m.session != order["session"] or m.start_utc != order["eligible_utc"] or m.et_minute >= base.FLAT_MINUTE:
            self._expire(order, "NEXT_MINUTE_MISSING")
            return
        self.pending_order = None
        d = order["signal"]["direction"]
        self._open_position(order, m, execution.tickround(m.open + d * self.tick * self.slip, self.tick, d), "AT_OPEN", capped=False)


def run_ladder(data, config, info, product="MNQ", wrap=None, active=None):
    """One run per order rule on identical signals, so each difference has one cause. Returns finished engines by name.

    `wrap` adds market-specific behaviour, such as an equity notional cap, to every engine class.
    `active` selects the resting version the sensitivities derive from. The default keeps v1.
    """
    active = active or RestingLimitEngine
    sensitivity = lambda cls: type(cls.__name__ + "On" + active.__name__, (cls,), {"same_bar_lock": active.same_bar_lock}) if active is not RestingLimitEngine else cls
    variants = {"ioc_1_tick": (base.ReplayEngine, 1), "ioc_3_ticks": (base.ReplayEngine, 3), "resting_1_tick": (active, 1), "resting_3_ticks": (active, 3),
                "resting_fill_on_touch": (sensitivity(FillOnTouchEngine), 1), "resting_two_ticks_through": (sensitivity(TwoTicksThroughEngine), 1), "market_entry_1_tick": (sensitivity(MarketEntryEngine), 1)}
    return {name: (wrap(cls) if wrap else cls)(data, config, info, product=product, slip=slip).run() for name, (cls, slip) in variants.items()}
