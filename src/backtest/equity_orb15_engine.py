"""Deterministic signal and fill primitives for the ORB15 equity catalog.

This module intentionally has no data-fetching side effects.  Every signal is
timestamped at the close of a completed bar, and every market fill is drawn
from a strictly later one-minute event.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import time
from typing import Any, Iterable

import numpy as np
import pandas as pd


TICK = 0.01
OR_START = time(9, 30)
OR_END = time(9, 45)
DEFAULT_CUTOFF = time(11, 0)
FORCED_FLAT = time(15, 55)


def floor_tick(value: float, tick: float = TICK) -> float:
    return round(math.floor((value + 1e-10) / tick) * tick, 10)


def ceil_tick(value: float, tick: float = TICK) -> float:
    return round(math.ceil((value - 1e-10) / tick) * tick, 10)


@dataclass(frozen=True)
class SignalOrder:
    setup_id: str
    strategy: str
    ticker: str
    session: str
    direction: str
    available_at: pd.Timestamp
    order_type: str
    initial_stop: float
    expiry_at: pd.Timestamp
    signal_close: float
    limit_price: float | None = None
    stop_trigger: float | None = None
    structural_stop: float | None = None
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class SimulatedTrade:
    setup_id: str
    strategy: str
    ticker: str
    session: str
    direction: str
    quantity: int
    signal_time: str
    entry_time: str
    entry_price: float
    stop_price: float
    target_price: float | None
    exit_time: str
    exit_price: float
    exit_reason: str
    gross_pnl_usd: float
    commission_usd: float
    net_pnl_usd: float
    initial_risk_usd: float
    net_r: float
    scenario: str


def _session_frame(frame: pd.DataFrame) -> pd.DataFrame:
    result = frame.copy()
    if "timestamp_et" not in result:
        if "timestamp_utc" not in result:
            raise ValueError("minute data need timestamp_et or timestamp_utc")
        result["timestamp_et"] = pd.to_datetime(result["timestamp_utc"], utc=True).dt.tz_convert("America/New_York")
    result = result.sort_values("timestamp_et", kind="stable")
    result = result[
        (result["timestamp_et"].dt.time >= OR_START)
        & (result["timestamp_et"].dt.time < time(16, 0))
    ].copy()
    return result


def opening_range(frame: pd.DataFrame) -> dict[str, float]:
    minute = _session_frame(frame)
    opening = minute[
        (minute["timestamp_et"].dt.time >= OR_START)
        & (minute["timestamp_et"].dt.time < OR_END)
    ]
    expected = pd.date_range(
        opening["timestamp_et"].iloc[0].normalize() + pd.Timedelta(hours=9, minutes=30),
        periods=15, freq="min",
    ) if not opening.empty else pd.DatetimeIndex([])
    if len(opening) != 15 or set(opening["timestamp_et"]) != set(expected):
        raise ValueError("opening range must contain all fifteen one-minute bars")
    return {
        "open": float(opening.iloc[0]["open"]), "high": float(opening["high"].max()),
        "low": float(opening["low"].min()), "close": float(opening.iloc[-1]["close"]),
        "volume": float(opening["volume"].sum()),
    }


def signal_bars(frame: pd.DataFrame, minutes: int) -> pd.DataFrame:
    if minutes not in {1, 3, 5, 15}:
        raise ValueError("signal timeframe must be 1, 3, 5, or 15 minutes")
    minute = _session_frame(frame).set_index("timestamp_et")
    post = minute.between_time("09:45", "15:59", inclusive="both")
    anchor = post.index[0].normalize() + pd.Timedelta(hours=9, minutes=45) if not post.empty else None
    if anchor is None:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume", "available_at"])
    bars = post.resample(f"{minutes}min", origin=anchor, label="left", closed="left").agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"),
        close=("close", "last"), volume=("volume", "sum"), count=("close", "count"),
    )
    bars = bars[bars["count"].eq(minutes)].drop(columns="count")
    bars["available_at"] = bars.index + pd.Timedelta(minutes=minutes)
    return bars


def _expiry(available_at: pd.Timestamp, cutoff: time, minutes: int | None = None) -> pd.Timestamp:
    cutoff_at = available_at.normalize() + pd.Timedelta(hours=cutoff.hour, minutes=cutoff.minute)
    return min(cutoff_at, available_at + pd.Timedelta(minutes=minutes)) if minutes else cutoff_at


def _order_id(ticker: str, session: str, strategy: str, stamp: pd.Timestamp, direction: str) -> str:
    return f"{ticker}|{session}|{strategy}|{stamp.isoformat()}|{direction}"


def close_breakout_orders(frame: pd.DataFrame, ticker: str, session: str, minutes: int,
                          cutoff: time = DEFAULT_CUTOFF) -> list[SignalOrder]:
    opening = opening_range(frame)
    bars = signal_bars(frame, minutes)
    previous = opening["close"]
    orders = []
    for row in bars.itertuples():
        stamp = row.available_at
        if stamp.time() >= cutoff:
            break
        direction = None
        if previous <= opening["high"] and row.close >= opening["high"] + TICK:
            direction = "long"
        elif previous >= opening["low"] and row.close <= opening["low"] - TICK:
            direction = "short"
        if direction:
            stop = opening["low"] - TICK if direction == "long" else opening["high"] + TICK
            structural = row.low - TICK if direction == "long" else row.high + TICK
            orders.append(SignalOrder(
                _order_id(ticker, session, "CLOSE_BREAKOUT", stamp, direction), "CLOSE_BREAKOUT",
                ticker, session, direction, stamp, "market", round(stop, 10), _expiry(stamp, cutoff),
                float(row.close), structural_stop=round(structural, 10),
                metadata={"signal_bar_start": str(row.Index)},
            ))
        previous = float(row.close)
    return orders


def break_retest_orders(frame: pd.DataFrame, ticker: str, session: str, minutes: int,
                        cutoff: time = DEFAULT_CUTOFF) -> list[SignalOrder]:
    opening = opening_range(frame)
    bars = signal_bars(frame, minutes)
    previous = opening["close"]
    arms: dict[str, pd.Timestamp | None] = {"long": None, "short": None}
    orders: list[SignalOrder] = []
    for row in bars.itertuples():
        stamp = row.available_at
        if stamp.time() >= cutoff:
            break
        for direction in ("long", "short"):
            armed = arms[direction]
            if armed is None:
                continue
            if stamp >= armed + pd.Timedelta(minutes=30):
                arms[direction] = None
                continue
            level = opening["high"] if direction == "long" else opening["low"]
            invalid = row.close <= level if direction == "long" else row.close >= level
            confirmed = (
                row.low <= level <= row.high
                and (row.close >= level + TICK if direction == "long" else row.close <= level - TICK)
            )
            if confirmed:
                stop = opening["low"] - TICK if direction == "long" else opening["high"] + TICK
                structural = row.low - TICK if direction == "long" else row.high + TICK
                orders.append(SignalOrder(
                    _order_id(ticker, session, "BREAK_RETEST", stamp, direction), "BREAK_RETEST",
                    ticker, session, direction, stamp, "market", round(stop, 10), _expiry(stamp, cutoff),
                    float(row.close), structural_stop=round(structural, 10),
                    metadata={"armed_at": armed.isoformat(), "level": level},
                ))
                arms[direction] = None
            elif invalid:
                arms[direction] = None
        long_cross = previous <= opening["high"] and row.close >= opening["high"] + TICK
        short_cross = previous >= opening["low"] and row.close <= opening["low"] - TICK
        if long_cross:
            arms["long"] = stamp
        if short_cross:
            arms["short"] = stamp
        previous = float(row.close)
    return orders


def orb_fvg_orders(frame: pd.DataFrame, ticker: str, session: str, minutes: int,
                   cutoff: time = DEFAULT_CUTOFF) -> list[SignalOrder]:
    opening = opening_range(frame)
    bars = signal_bars(frame, minutes)
    orders = []
    for index in range(2, len(bars)):
        a, b, c = bars.iloc[index - 2], bars.iloc[index - 1], bars.iloc[index]
        stamp = pd.Timestamp(c["available_at"])
        if stamp.time() >= cutoff:
            break
        direction = None
        limit = None
        if c.low >= a.high + TICK and b.close >= opening["high"] + TICK and c.close >= opening["high"] + TICK:
            candidate = floor_tick((float(a.high) + float(c.low)) / 2)
            if candidate >= opening["high"] + TICK:
                direction, limit = "long", candidate
        elif c.high <= a.low - TICK and b.close <= opening["low"] - TICK and c.close <= opening["low"] - TICK:
            candidate = ceil_tick((float(c.high) + float(a.low)) / 2)
            if candidate <= opening["low"] - TICK:
                direction, limit = "short", candidate
        if direction:
            stop = opening["low"] - TICK if direction == "long" else opening["high"] + TICK
            structural = min(a.low, b.low, c.low) - TICK if direction == "long" else max(a.high, b.high, c.high) + TICK
            orders.append(SignalOrder(
                _order_id(ticker, session, "ORB_FVG_RETURN", stamp, direction), "ORB_FVG_RETURN",
                ticker, session, direction, stamp, "limit", round(stop, 10), _expiry(stamp, cutoff, 15),
                float(c.close), limit_price=float(limit), structural_stop=round(float(structural), 10),
                metadata={"a_start": str(bars.index[index - 2]), "b_start": str(bars.index[index - 1]),
                          "c_start": str(bars.index[index]), "or_high": opening["high"], "or_low": opening["low"]},
            ))
    return orders


def trigger_breakout_orders(frame: pd.DataFrame, ticker: str, session: str,
                            cutoff: time = DEFAULT_CUTOFF) -> list[SignalOrder]:
    opening = opening_range(frame)
    stamp = _session_frame(frame)["timestamp_et"].iloc[0].normalize() + pd.Timedelta(hours=9, minutes=45)
    if opening["close"] == opening["open"]:
        return []
    direction = "long" if opening["close"] > opening["open"] else "short"
    trigger = opening["high"] + TICK if direction == "long" else opening["low"] - TICK
    stop = opening["low"] - TICK if direction == "long" else opening["high"] + TICK
    return [SignalOrder(
        _order_id(ticker, session, "TRIGGER_BREAKOUT", stamp, direction), "TRIGGER_BREAKOUT",
        ticker, session, direction, stamp, "stop_market", round(stop, 10), _expiry(stamp, cutoff),
        opening["close"], stop_trigger=round(trigger, 10), metadata={"opening_direction_gate": direction},
    )]


def false_or_reclaim_orders(frame: pd.DataFrame, ticker: str, session: str,
                            cutoff: time = DEFAULT_CUTOFF) -> list[SignalOrder]:
    opening = opening_range(frame)
    bars = signal_bars(frame, 5)
    arms: dict[str, tuple[pd.Timestamp, float] | None] = {"long": None, "short": None}
    orders = []
    for row in bars.itertuples():
        stamp = row.available_at
        if stamp.time() >= cutoff:
            break
        for direction in ("long", "short"):
            armed = arms[direction]
            if armed is None:
                continue
            armed_at, extreme = armed
            if stamp >= armed_at + pd.Timedelta(minutes=30):
                arms[direction] = None
                continue
            confirmed = row.close >= opening["low"] + TICK if direction == "long" else row.close <= opening["high"] - TICK
            extreme = min(extreme, row.low) if direction == "long" else max(extreme, row.high)
            if confirmed:
                stop = extreme - TICK if direction == "long" else extreme + TICK
                orders.append(SignalOrder(
                    _order_id(ticker, session, "FALSE_OR_BREAK_RECLAIM", stamp, direction),
                    "FALSE_OR_BREAK_RECLAIM", ticker, session, direction, stamp, "market",
                    round(stop, 10), _expiry(stamp, cutoff), float(row.close), structural_stop=round(stop, 10),
                    metadata={"armed_at": armed_at.isoformat()},
                ))
                arms[direction] = None
            else:
                arms[direction] = (armed_at, extreme)
        if row.close >= opening["high"] + TICK:
            arms["short"] = (stamp, float(row.high))
        if row.close <= opening["low"] - TICK:
            arms["long"] = (stamp, float(row.low))
    return orders


def prior_sweep_orders(frame: pd.DataFrame, ticker: str, session: str, prior_high: float,
                       prior_low: float, cutoff: time = DEFAULT_CUTOFF) -> list[SignalOrder]:
    bars = signal_bars(frame, 5)
    earlier_below = earlier_above = False
    orders = []
    for row in bars.itertuples():
        stamp = row.available_at
        if stamp.time() >= cutoff:
            break
        if not earlier_below and row.low <= prior_low - TICK and row.close >= prior_low + TICK:
            stop = row.low - TICK
            orders.append(SignalOrder(
                _order_id(ticker, session, "PRIOR_LEVEL_SWEEP_RECLAIM", stamp, "long"),
                "PRIOR_LEVEL_SWEEP_RECLAIM", ticker, session, "long", stamp, "market",
                round(stop, 10), _expiry(stamp, cutoff), float(row.close), structural_stop=round(stop, 10),
                metadata={"level": prior_low},
            ))
        if not earlier_above and row.high >= prior_high + TICK and row.close <= prior_high - TICK:
            stop = row.high + TICK
            orders.append(SignalOrder(
                _order_id(ticker, session, "PRIOR_LEVEL_SWEEP_RECLAIM", stamp, "short"),
                "PRIOR_LEVEL_SWEEP_RECLAIM", ticker, session, "short", stamp, "market",
                round(stop, 10), _expiry(stamp, cutoff), float(row.close), structural_stop=round(stop, 10),
                metadata={"level": prior_high},
            ))
        earlier_below = earlier_below or row.close <= prior_low - TICK
        earlier_above = earlier_above or row.close >= prior_high + TICK
    return orders


def prior_polarity_orders(frame: pd.DataFrame, ticker: str, session: str, prior_high: float,
                          prior_low: float, cutoff: time = DEFAULT_CUTOFF) -> list[SignalOrder]:
    bars = signal_bars(frame, 5)
    previous = opening_range(frame)["close"]
    arms: dict[str, pd.Timestamp | None] = {"long": None, "short": None}
    orders = []
    for row in bars.itertuples():
        stamp = row.available_at
        if stamp.time() >= cutoff:
            break
        for direction, level in (("long", prior_high), ("short", prior_low)):
            armed = arms[direction]
            if armed is None:
                continue
            if stamp >= armed + pd.Timedelta(minutes=30):
                arms[direction] = None
                continue
            confirmed = row.low <= level <= row.high and (
                row.close >= level + TICK if direction == "long" else row.close <= level - TICK
            )
            invalid = row.close <= level if direction == "long" else row.close >= level
            if confirmed:
                stop = row.low - TICK if direction == "long" else row.high + TICK
                orders.append(SignalOrder(
                    _order_id(ticker, session, "PRIOR_LEVEL_POLARITY_RETEST", stamp, direction),
                    "PRIOR_LEVEL_POLARITY_RETEST", ticker, session, direction, stamp, "market",
                    round(stop, 10), _expiry(stamp, cutoff), float(row.close), structural_stop=round(stop, 10),
                    metadata={"armed_at": armed.isoformat(), "level": level},
                ))
                arms[direction] = None
            elif invalid:
                arms[direction] = None
        if previous <= prior_high and row.close >= prior_high + TICK:
            arms["long"] = stamp
        if previous >= prior_low and row.close <= prior_low - TICK:
            arms["short"] = stamp
        previous = float(row.close)
    return orders


def orders_for_strategy(frame: pd.DataFrame, *, strategy: str, ticker: str, session: str,
                        signal_minutes: int | None, cutoff: time = DEFAULT_CUTOFF,
                        prior_high: float | None = None, prior_low: float | None = None) -> list[SignalOrder]:
    if strategy == "CLOSE_BREAKOUT":
        return close_breakout_orders(frame, ticker, session, int(signal_minutes), cutoff)
    if strategy == "BREAK_RETEST":
        return break_retest_orders(frame, ticker, session, int(signal_minutes), cutoff)
    if strategy == "ORB_FVG_RETURN":
        return orb_fvg_orders(frame, ticker, session, int(signal_minutes), cutoff)
    if strategy == "TRIGGER_BREAKOUT":
        return trigger_breakout_orders(frame, ticker, session, cutoff)
    if strategy == "FALSE_OR_BREAK_RECLAIM":
        return false_or_reclaim_orders(frame, ticker, session, cutoff)
    if strategy == "PRIOR_LEVEL_SWEEP_RECLAIM":
        if prior_high is None or prior_low is None:
            return []
        return prior_sweep_orders(frame, ticker, session, prior_high, prior_low, cutoff)
    if strategy == "PRIOR_LEVEL_POLARITY_RETEST":
        if prior_high is None or prior_low is None:
            return []
        return prior_polarity_orders(frame, ticker, session, prior_high, prior_low, cutoff)
    raise ValueError(f"unknown strategy {strategy}")


def adverse_market_price(reference: float, direction: str, bps: float, *, entry: bool) -> float:
    sign = 1 if direction == "long" else -1
    signed = sign if entry else -sign
    raw = reference * (1 + signed * bps / 10_000)
    return ceil_tick(raw) if signed > 0 else floor_tick(raw)


def commission(quantity: int) -> float:
    return max(1.0, quantity * 0.005)


def management_bars(frame: pd.DataFrame) -> pd.DataFrame:
    """Five-minute RTH bars with a cross-session Wilder ATR14.

    The first bar's true range uses the prior session's final completed close,
    so the overnight gap is retained.  ATR is never reset at 09:30.
    """
    minute = frame.copy()
    if "timestamp_et" not in minute:
        minute["timestamp_et"] = pd.to_datetime(minute["timestamp_utc"], utc=True).dt.tz_convert("America/New_York")
    minute = minute.sort_values("timestamp_et", kind="stable")
    minute = minute[
        (minute["timestamp_et"].dt.time >= OR_START)
        & (minute["timestamp_et"].dt.time < time(16, 0))
    ].copy()
    minute["session"] = minute["timestamp_et"].dt.date.astype(str)
    pieces = []
    for _, day in minute.groupby("session", sort=True):
        indexed = day.set_index("timestamp_et")
        anchor = indexed.index[0].normalize() + pd.Timedelta(hours=9, minutes=30)
        bars = indexed.resample("5min", origin=anchor, label="left", closed="left").agg(
            open=("open", "first"), high=("high", "max"), low=("low", "min"),
            close=("close", "last"), volume=("volume", "sum"), count=("close", "count"),
        )
        bars = bars[bars["count"].eq(5)].drop(columns="count")
        bars["session"] = str(day["session"].iloc[0])
        pieces.append(bars)
    if not pieces:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume", "session", "tr", "atr14", "available_at"])
    bars = pd.concat(pieces).sort_index(kind="stable")
    previous_close = bars["close"].shift(1)
    bars["tr"] = pd.concat([
        bars["high"] - bars["low"],
        (bars["high"] - previous_close).abs(),
        (bars["low"] - previous_close).abs(),
    ], axis=1).max(axis=1)
    atr = pd.Series(np.nan, index=bars.index, dtype=float)
    if len(bars) >= 14:
        atr.iloc[13] = float(bars["tr"].iloc[:14].mean())
        for index in range(14, len(bars)):
            atr.iloc[index] = (13 * atr.iloc[index - 1] + float(bars["tr"].iloc[index])) / 14
    bars["atr14"] = atr
    bars["available_at"] = bars.index + pd.Timedelta(minutes=5)
    return bars


def position_size(estimated_entry: float, stop: float, *, adv20_shares: float,
                  opening_volume: float, bps: float, available_notional: float = 20_000) -> int:
    unit_risk = abs(adverse_market_price(estimated_entry, "long" if estimated_entry > stop else "short", bps, entry=True) - stop)
    if unit_risk <= 0:
        return 0
    caps = [100 / (unit_risk + 0.01), available_notional / estimated_entry,
            0.001 * adv20_shares, 0.01 * opening_volume]
    return max(0, math.floor(min(caps)))


def simulate_order(frame: pd.DataFrame, order: SignalOrder, *, quantity: int, exit_policy: str,
                   scenario: str = "BASE", stop_policy: str = "OR_OPPOSITE_EDGE",
                   management: pd.DataFrame | None = None) -> tuple[SimulatedTrade | None, dict[str, Any]]:
    """Run one authorized order with causal one-minute fills.

    ATR_RUNNER fails closed unless the caller supplies a cross-session
    five-minute management frame from :func:`management_bars`.
    """
    if quantity <= 0:
        return None, {"status": "risk_rejected", "reason": "ZERO_QUANTITY"}
    if exit_policy == "ATR_RUNNER" and management is None:
        return None, {"status": "data_unavailable", "reason": "MANAGEMENT_ATR_CONTEXT_REQUIRED"}
    bps = {"BASE": 5.0, "ADVERSE_1": 10.0, "ADVERSE_2": 15.0}[scenario]
    minute = _session_frame(frame)
    later = minute[minute["timestamp_et"] >= order.available_at].copy()
    later = later[later["timestamp_et"] < order.expiry_at]
    fill_row = None
    entry = None
    for row in later.itertuples():
        if row.timestamp_et <= order.available_at:
            continue
        if order.order_type == "market":
            fill_row = row
            entry = adverse_market_price(float(row.open), order.direction, bps, entry=True)
            break
        if order.order_type == "stop_market":
            touched = row.high >= order.stop_trigger if order.direction == "long" else row.low <= order.stop_trigger
            if touched:
                reference = max(float(row.open), float(order.stop_trigger)) if order.direction == "long" else min(float(row.open), float(order.stop_trigger))
                fill_row = row
                entry = adverse_market_price(reference, order.direction, bps, entry=True)
                break
        if order.order_type == "limit":
            meta = order.metadata or {}
            invalid = float(row.close) <= float(meta["or_high"]) if order.direction == "long" else float(row.close) >= float(meta["or_low"])
            traded_through = row.low <= float(order.limit_price) - TICK if order.direction == "long" else row.high >= float(order.limit_price) + TICK
            if traded_through and quantity <= math.floor(0.01 * float(row.volume)):
                fill_row, entry = row, float(order.limit_price)
                break
            if invalid:
                return None, {"status": "order_canceled", "reason": "CLOSE_BASED_INVALIDATION", "terminal_time": row.timestamp_et.isoformat()}
    if fill_row is None or entry is None:
        return None, {"status": "order_unfilled", "reason": "EXPIRED_OR_NO_TOUCH", "terminal_time": order.expiry_at.isoformat()}
    stop = order.structural_stop if stop_policy == "FAMILY_STRUCTURAL_STOP" else order.initial_stop
    if order.direction == "long" and not entry > stop:
        return None, {"status": "execution_error", "reason": "ENTRY_NOT_ABOVE_STOP"}
    if order.direction == "short" and not entry < stop:
        return None, {"status": "execution_error", "reason": "ENTRY_NOT_BELOW_STOP"}
    risk_per_share = abs(entry - stop)
    if exit_policy == "ATR_RUNNER":
        target = None
    else:
        multiple = 2 if exit_policy == "FIXED_2R" else 3
        target = entry + risk_per_share * multiple if order.direction == "long" else entry - risk_per_share * multiple
        target = ceil_tick(target) if order.direction == "long" else floor_tick(target)
    exit_price = exit_time = reason = None
    active_stop = float(stop)
    activated = False
    management_by_close = {}
    if management is not None:
        management_by_close = {pd.Timestamp(row.available_at): row for row in management.itertuples()}
    exposed = minute[minute["timestamp_et"] >= fill_row.timestamp_et]
    for row in exposed.itertuples():
        if row.timestamp_et.time() >= FORCED_FLAT:
            exit_price = adverse_market_price(float(row.open), order.direction, bps, entry=False)
            exit_time, reason = row.timestamp_et, "forced_1555"
            break
        stop_hit = row.low <= active_stop if order.direction == "long" else row.high >= active_stop
        target_hit = False if target is None else (
            row.high >= target + TICK if order.direction == "long" else row.low <= target - TICK
        )
        if stop_hit:  # worst feasible ordering when both occur in one minute
            reference = min(active_stop, float(row.open)) if order.direction == "long" else max(active_stop, float(row.open))
            exit_price = adverse_market_price(reference, order.direction, bps, entry=False)
            exit_time, reason = row.timestamp_et, "atr_trail" if activated and active_stop != stop else "stop"
            break
        if target_hit:
            exit_price, exit_time, reason = target, row.timestamp_et, "target"
            break
        completed_at = row.timestamp_et + pd.Timedelta(minutes=1)
        management_row = management_by_close.get(completed_at)
        if target is None and management_row is not None and pd.notna(management_row.atr14):
            favorable = (
                management_row.close >= entry + risk_per_share if order.direction == "long"
                else management_row.close <= entry - risk_per_share
            )
            if favorable:
                activated = True
            if activated:
                proposed = (
                    floor_tick(float(management_row.close) - 2 * float(management_row.atr14))
                    if order.direction == "long"
                    else ceil_tick(float(management_row.close) + 2 * float(management_row.atr14))
                )
                active_stop = max(active_stop, proposed) if order.direction == "long" else min(active_stop, proposed)
    if exit_price is None:
        return None, {"status": "data_unavailable", "reason": "FORCED_EXIT_UNAVAILABLE"}
    sign = 1 if order.direction == "long" else -1
    gross = sign * (float(exit_price) - float(entry)) * quantity
    fees = 2 * commission(quantity)
    net = gross - fees
    initial_risk = risk_per_share * quantity + fees
    trade = SimulatedTrade(
        order.setup_id, order.strategy, order.ticker, order.session, order.direction, quantity,
        order.available_at.isoformat(), fill_row.timestamp_et.isoformat(), float(entry), float(stop),
        None if target is None else float(target), exit_time.isoformat(), float(exit_price), str(reason), gross, fees, net,
        initial_risk, net / initial_risk if initial_risk else math.nan, scenario,
    )
    return trade, {"status": "filled_and_closed", "trade": asdict(trade)}

