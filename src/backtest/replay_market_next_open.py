"""Market-order execution at the next minute's open, version `replay_market_next_open_v1` (E1, approved 2026-11-25).

Why it exists: `replay_resting_limit_v2` has no market entry orders, and rules that enter at the market (such as the
noise-band protocol, docs/research/noise_band/PROTOCOL_DRAFT_v0.md) cannot be priced with it. This module is separate:
it imports nothing from the frozen engines and changes none of them.

Model (1-minute OHLCV, bar timestamps are bar starts, ET minutes from midnight):
- A decision is taken at a check time c from information up to the close of bars that start before c.
- Its order fills at the OPEN of the first bar of the same session that starts at or after c, moved against the
  trader by `slip_ticks` ticks. No bar left in the session: an entry is not filled (recorded); an open position is
  closed at the session-end rule below.
- A target that flips side closes the position and opens the new side on the same fill bar, paying slippage on both.
- Session end: an open position exits at the CLOSE of the bar starting at `last_minute` (15:59 by default), or of
  the last bar the session has if that one is missing, moved against the trader by `slip_ticks`.
- Fees: one round turn per trade per contract. Full fills are assumed (no partial fills, no size check: the
  same stated limitation as the resting-limit model, D6 in docs/REPLAY_EXECUTION_VALIDATION.md).

R for each trade is the decision-time distance from the signal price to the stop level the rule supplied (never
below one tick). A loss can exceed 1R when stops are only checked at intervals; each trade reports its own R.
"""
from __future__ import annotations

import math
from bisect import bisect_left
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

EXECUTION_MODEL = "replay_market_next_open_v1"
OPEN_MINUTE = 570      # 09:30 ET bar start
LAST_MINUTE = 959      # 15:59 ET bar start, the last regular-session bar
BROKER_EXECUTION_ENABLED = False


@dataclass(frozen=True)
class Contract:
    symbol: str
    tick: float
    tick_value: float
    round_turn_fee: float

    @property
    def point_value(self) -> float:
        return self.tick_value / self.tick


# Fees: configs/contract_costs_2026-11-13.json (Topstep/TopstepX round turn).
MNQ = Contract("MNQ", 0.25, 0.5, 1.22)
NQ = Contract("NQ", 0.25, 5.0, 3.78)
MGC = Contract("MGC", 0.10, 1.0, 1.92)


def to_tick(price: float, tick: float) -> float:
    return round(round(price / tick) * tick, 10)


@dataclass(frozen=True)
class SessionBars:
    """One regular session: parallel lists sorted by bar-start minute, no duplicates."""
    session: str
    minutes: Sequence[int]
    open: Sequence[float]
    high: Sequence[float]
    low: Sequence[float]
    close: Sequence[float]
    volume: Sequence[float]
    contract: str = ""          # selected contract for the session (roll detection); optional

    def __post_init__(self):
        n = len(self.minutes)
        if any(len(x) != n for x in (self.open, self.high, self.low, self.close, self.volume)):
            raise ValueError(f"{self.session}: column lengths differ")
        if any(b <= a for a, b in zip(self.minutes, self.minutes[1:])):
            raise ValueError(f"{self.session}: minutes must be strictly increasing")

    def first_at_or_after(self, minute: int) -> Optional[int]:
        i = bisect_left(self.minutes, minute)
        return i if i < len(self.minutes) else None


@dataclass(frozen=True)
class Intent:
    """Target position decided at check time `check` (side -1, 0 or +1). `signal_price` and `stop` define R for
    a new position; `tag` is carried to the trade record."""
    check: int
    side: int
    signal_price: Optional[float] = None
    stop: Optional[float] = None
    tag: str = ""


def _trade(session, side, entry_bar, entry_raw, entry_fill, exit_bar, exit_raw, exit_fill, reason, risk_pts, contract, tag,
           entry_check):
    pv = contract.point_value
    gross_pts = (exit_raw - entry_raw) * side
    slipped_pts = (exit_fill - entry_fill) * side
    pnl = slipped_pts * pv - contract.round_turn_fee
    risk_usd = risk_pts * pv
    return {"session": session, "side": side, "tag": tag, "entry_check": entry_check,
            "entry_minute": entry_bar, "entry_open": entry_raw, "entry_fill": entry_fill,
            "exit_minute": exit_bar, "exit_raw": exit_raw, "exit_fill": exit_fill, "exit_reason": reason,
            "risk_points": risk_pts, "frictionless_R": gross_pts / risk_pts,
            "slippage_R": (slipped_pts - gross_pts) / risk_pts, "fee_R": -contract.round_turn_fee / risk_usd,
            "net_R": pnl / risk_usd, "net_usd_per_contract": pnl}


def execute(bars: SessionBars, intents: Sequence[Intent], contract: Contract = MNQ, slip_ticks: int = 1,
            last_minute: int = LAST_MINUTE) -> Dict[str, object]:
    """Execute one session's intents in check order. Returns trades and an event log of unfilled orders."""
    slip = slip_ticks * contract.tick
    trades: List[dict] = []
    unfilled: List[dict] = []
    pos = None  # dict(side, entry_bar, entry_raw, entry_fill, risk, tag, check)
    for it in sorted(intents, key=lambda x: x.check):
        if it.side not in (-1, 0, 1):
            raise ValueError("side must be -1, 0 or +1")
        current = pos["side"] if pos else 0
        if it.side == current:
            continue
        i = bars.first_at_or_after(it.check)
        if i is None or bars.minutes[i] > last_minute:
            if it.side != 0:
                unfilled.append({"session": bars.session, "check": it.check, "side": it.side, "reason": "NO_BAR_AFTER_CHECK"})
            continue  # an open position is closed by the session-end rule
        raw = bars.open[i]
        if pos:
            fill = to_tick(raw - pos["side"] * slip, contract.tick)
            trades.append(_trade(bars.session, pos["side"], pos["entry_bar"], pos["entry_raw"], pos["entry_fill"],
                                 bars.minutes[i], raw, fill, "SIGNAL_EXIT" if it.side == 0 else "REVERSAL",
                                 pos["risk"], contract, pos["tag"], pos["check"]))
            pos = None
        if it.side != 0:
            if it.signal_price is None or it.stop is None:
                raise ValueError("a new position needs signal_price and stop")
            risk = max(abs(it.signal_price - it.stop), contract.tick)
            pos = {"side": it.side, "entry_bar": bars.minutes[i], "entry_raw": raw,
                   "entry_fill": to_tick(raw + it.side * slip, contract.tick), "risk": risk, "tag": it.tag, "check": it.check}
    if pos:
        j = bisect_left(bars.minutes, last_minute + 1) - 1  # last bar starting at or before last_minute
        if j < 0 or bars.minutes[j] < pos["entry_bar"]:
            raise ValueError(f"{bars.session}: no bar to close the position")
        raw = bars.close[j]
        fill = to_tick(raw - pos["side"] * slip, contract.tick)
        trades.append(_trade(bars.session, pos["side"], pos["entry_bar"], pos["entry_raw"], pos["entry_fill"],
                             bars.minutes[j], raw, fill, "SESSION_CLOSE", pos["risk"], contract, pos["tag"], pos["check"]))
    for t in trades:
        for k in ("frictionless_R", "slippage_R", "fee_R", "net_R"):
            if not math.isfinite(t[k]):
                raise ValueError(f"non-finite {k}")
    return {"model": EXECUTION_MODEL, "session": bars.session, "trades": trades, "unfilled": unfilled}
