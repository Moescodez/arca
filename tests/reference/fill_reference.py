"""Independent reference for minute-bar fills. Imports nothing from Arca, on purpose.

It works in whole ticks and whole cents, and it does not choose a rule for a same-minute
conflict. It walks every price path a minute's OHLC allows, tick by tick, against the
resting orders, and reports the set of outcomes. A production model must then land on
the worst outcome in that set, and must flag the trade if the set holds more than one.

Written from the registered specification and docs/REPLAY_EXECUTION_MODEL.md, not from
the engine. It is still a minute-bar model. Agreement with the engine shows the two are
consistent. It does not show that any fill could have happened in a real market.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Optional

STOP, TARGET, CONTINUE = "STOP", "TARGET", "CONTINUE"
RANK = {STOP: 0, CONTINUE: 1, TARGET: 2}  # Worst first, from the position holder's side.


@dataclass(frozen=True)
class Contract:
    tick_cents: int        # Dollar value of one tick, in cents
    fee_cents: int         # Round turn per contract, in cents


MNQ = Contract(tick_cents=50, fee_cents=122)     # $0.25 tick x $2 a point
MES = Contract(tick_cents=125, fee_cents=122)    # $0.25 tick x $5 a point
M2K = Contract(tick_cents=50, fee_cents=122)     # $0.10 tick x $5 a point


@dataclass(frozen=True)
class Bar:
    """One minute, every price in whole ticks."""
    open: int
    high: int
    low: int
    close: int


def walks(bar: Bar):
    """The two shapes a minute can take: to its high first, or to its low first. Each yields ticks in order."""
    def leg(start, end):
        step = 1 if end >= start else -1
        return list(range(start, end + step, step))

    def route(*points):
        path = [points[0]]
        for point in points[1:]:
            path += leg(path[-1], point)[1:]
        return path

    return {"high_first": route(bar.open, bar.high, bar.low, bar.close),
            "low_first": route(bar.open, bar.low, bar.high, bar.close)}


def bracket_on_path(path, direction, stop, target):
    """First event on a path for an open position. A stop triggers on a trade at or through it. A target needs a trade one tick through."""
    for price in path:
        if direction * (price - stop) <= 0:
            return STOP
        if direction * (price - target) >= 1:
            return TARGET
    return CONTINUE


def bracket_outcomes(bar: Bar, direction, stop, target):
    """Every outcome this minute allows for a position already open at its start."""
    return {bracket_on_path(path, direction, stop, target) for path in walks(bar).values()}


def worst(outcomes):
    return min(outcomes, key=RANK.__getitem__)


def target_touched_only(bar: Bar, direction, target):
    """Price reached the target exactly and never traded through. A real resting order might have filled."""
    best = bar.high if direction == 1 else bar.low
    return best == target


def ioc_entry(minute_open, direction, stop, limit, slip):
    """Next-minute immediate-or-cancel entry. Returns (price, None) or (None, reason)."""
    price = minute_open + direction * slip
    if direction * (price - stop) <= 0:
        return None, "GAP_INVALIDATED_STOP"
    if direction * (price - limit) > 0:
        return None, "IOC_PRICE_LIMIT_NOT_FILLED"
    return price, None


def market_entry(minute_open, direction, slip):
    """Sensitivity order type: the next open plus the ticks, with no price limit."""
    return minute_open + direction * slip


def resting_entry(bar: Bar, direction, limit, slip):
    """One minute of a resting limit. Returns (price, kind), or (None, None) with no fill.

    An open at or inside the limit is marketable, and pays the adverse ticks but never
    worse than the limit. Otherwise it fills at the limit, without slippage, only on a
    trade one tick through it. A touch alone does not fill.
    """
    if direction * (bar.open - limit) <= 0:
        price = bar.open + direction * slip
        if direction * (price - limit) > 0:
            price = limit
        return price, "AT_OPEN"
    through = bar.low <= limit - 1 if direction == 1 else bar.high >= limit + 1
    if through:
        return limit, "THROUGH"
    return None, None


def resting_fill_minute_outcomes(bar: Bar, direction, limit, stop, target):
    """Outcomes in the minute a limit fills mid-range. The position exists only after price reaches the limit."""
    outcomes = set()
    for path in walks(bar).values():
        at = next((i for i, price in enumerate(path) if direction * (price - limit) <= -1), None)
        if at is None:
            continue
        outcomes.add(bracket_on_path(path[at:], direction, stop, target))
    return outcomes


def target_from_fill(entry, direction, stop, reward):
    risk = direction * (entry - stop)
    return entry + direction * reward * risk


def stop_exit(bar: Bar, direction, stop, slip):
    """A stop already through at the open exits at the open, otherwise at the stop. Both pay the adverse ticks."""
    level = bar.open if direction * (bar.open - stop) <= 0 else stop
    return level - direction * slip


def flat_exit(bar_open, direction, slip):
    return bar_open - direction * slip


def net_cents(contract: Contract, direction, entry, exit_price, quantity):
    gross = direction * (exit_price - entry) * contract.tick_cents * quantity
    return gross, contract.fee_cents * quantity, gross - contract.fee_cents * quantity


def plan_quantity(contract: Contract, direction, limit, stop, closed_cents, day_net_cents, floor_cents, signal_volume, max_quantity=10) -> tuple[int, Optional[str], Fraction]:
    """Exact sizing from the registered rule. Budget in cents, three-tick reserve in both cost scenarios."""
    distance = direction * (limit - stop)
    budget = min(Fraction(25000), Fraction(5, 1000) * (5000000 + closed_cents), Fraction(50000 + day_net_cents), Fraction(closed_cents - floor_cents - 100))
    if distance <= 0:
        return 0, "NONPOSITIVE_STOP_DISTANCE", budget
    per_contract = (distance + 3) * contract.tick_cents + contract.fee_cents
    quantity = min(max_quantity, int(max(Fraction(0), budget) // per_contract))
    if quantity < 1:
        return quantity, "RISK_OR_LIQUIDITY_CAP", budget
    if quantity > signal_volume // 100:
        return quantity, "LIQUIDITY_CAP_REJECTED", budget
    return quantity, None, budget
