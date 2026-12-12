"""Exit semantics of the native C1 Pine port (tradingview/pine/arca_mnq_c1_native_v1.pine), stated independently.

The port places the structural stop with the entry, so the stop works from the entry minute. The 2R target
depends on the actual fill, which Pine only knows once the entry minute has closed (recalculation after fills
is off), so the target works from the next minute. The frozen engine instead works both from the entry minute.
This model exists to explain observed native exits; it is not a strategy executor.
"""
from __future__ import annotations

from typing import Iterable


def pine_port_exit(minutes: Iterable[dict], direction: int, stop: float, target: float, slip_ticks: int, tick: float = 0.25) -> dict:
    """minutes: the entry minute first, each {"time", "open", "high", "low"}. Returns the first exit."""
    for index, bar in enumerate(minutes):
        o, h, l = bar["open"], bar["high"], bar["low"]
        if bar["time"] >= "15:55":
            return {"time": bar["time"], "price": o - direction * slip_ticks * tick, "reason": "FORCED_FLAT_1555"}
        # The stop works from the entry minute. A gap through it fills at the open, otherwise at the stop,
        # each with slippage. If the target could also fill in that minute, minute bars cannot order them.
        if (h >= stop) if direction == -1 else (l <= stop):
            gap = (o >= stop) if direction == -1 else (o <= stop)
            target_also = index > 0 and ((l <= target - tick) if direction == -1 else (h >= target + tick))
            return {"time": bar["time"], "price": (o if gap else stop) - direction * slip_ticks * tick, "reason": "STOP", "ambiguous": bool(target_also)}
        if index > 0:
            # A limit needs a one-tick trade-through; an open already through it fills at the open.
            through_open = (o <= target) if direction == -1 else (o >= target)
            through = (l <= target - tick) if direction == -1 else (h >= target + tick)
            if through_open or through:
                return {"time": bar["time"], "price": o if through_open else target, "reason": "TARGET_2R"}
    return {"time": None, "price": None, "reason": "OPEN"}
