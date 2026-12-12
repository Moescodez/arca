"""Causal daily/intraday bar execution primitives for research simulations."""
from __future__ import annotations

import hashlib
import math
from datetime import datetime
from typing import Any, Dict, Tuple

import numpy as np
import pandas as pd

from src.utils.market_session import get_market_session, last_expected_trading_day

METHOD_VERSION = "causal_execution_v2"

DAILY_INTERVALS = frozenset({"1d", "1day", "daily"})


def completed_bar_view(
    frame: pd.DataFrame,
    interval: str,
    *,
    now: datetime,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Return only bars that are complete as of ``now`` plus audit metadata.

    The function is deterministic because the caller must provide the clock.
    For daily US-equity data, a bar labelled with today's session date is
    excluded until the normal 16:00 ET close.  Intraday completeness is not
    inferred because vendor interval timestamps can represent either a bar's
    open or close.
    """
    normalized_interval = str(interval or "").strip().lower()
    session = get_market_session(now)
    provenance: Dict[str, Any] = {
        "partial_bars_excluded": 0,
        "last_completed_session": None,
        "bar_completeness_checked_at": session.now_et.isoformat(),
        "bar_completeness_policy": "us_equity_normal_close_v1",
        "session_calendar_limitations": [
            "exchange_holidays_not_modeled",
            "early_closes_not_modeled",
        ],
    }

    # This guard is intentionally scoped to daily candles.  Keep invalid
    # indexes untouched so validate_ohlcv() can reject rather than conceal them.
    if normalized_interval not in DAILY_INTERVALS:
        provenance["bar_completeness_policy"] = "not_applied_to_intraday"
        provenance["session_calendar_limitations"] = []
        return frame.copy(), provenance
    if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.hasnans:
        return frame.copy(), provenance

    cutoff = last_expected_trading_day(session.now_et)
    keep = np.asarray([stamp.date() <= cutoff for stamp in frame.index], dtype=bool)
    provenance["partial_bars_excluded"] = int((~keep).sum())
    provenance["last_completed_session"] = cutoff.isoformat()
    return frame.loc[keep].copy(), provenance


def validate_ohlcv(frame: pd.DataFrame) -> pd.DataFrame:
    """Reject broken inputs rather than sorting or inventing missing observations."""
    required = ["Open", "High", "Low", "Close", "Volume"]
    if frame is None or frame.empty or any(c not in frame for c in required):
        raise ValueError("missing_ohlcv")
    if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.hasnans:
        raise ValueError("invalid_datetime_index")
    if not frame.index.is_monotonic_increasing or frame.index.has_duplicates:
        raise ValueError("unordered_or_duplicate_bars")
    values = frame[required].apply(pd.to_numeric, errors="coerce")
    if not np.isfinite(values.to_numpy()).all():
        raise ValueError("nonfinite_ohlcv")
    if (values[["Open", "High", "Low", "Close"]] <= 0).any().any() or (values.Volume < 0).any():
        raise ValueError("nonpositive_price_or_negative_volume")
    if ((values.High < values[["Open", "Close", "Low"]].max(axis=1)) |
        (values.Low > values[["Open", "Close", "High"]].min(axis=1))).any():
        raise ValueError("invalid_ohlc_geometry")
    return values


def data_fingerprint(frame: pd.DataFrame) -> str:
    canonical = frame.copy()
    canonical.index = pd.to_datetime(canonical.index, utc=True)
    canonical.index.name = "timestamp"
    return hashlib.sha256(canonical.to_csv(float_format="%.10g").encode()).hexdigest()


def net_pnl(entry: float, exit_price: float, direction: str, cost_bps: float = 10.0):
    if not math.isfinite(cost_bps) or not 0 <= cost_bps <= 500:
        raise ValueError("cost_bps must be between zero and 500 per side")
    sign = 1 if direction == "bullish" else -1 if direction == "bearish" else None
    if sign is None:
        raise ValueError("unknown_direction")
    gross = sign * (exit_price - entry)
    cost = (entry + exit_price) * cost_bps / 10000
    return gross - cost, gross, cost


def simulate_bracket(frame, entry_idx, direction, entry, stop, target, *,
                     max_hold_bars=20, entry_at_open=True, cost_bps=10.0,
                     false_breakout_bars=3):
    """Open gaps first, then stop before target when OHLC cannot reveal order."""
    bullish = direction == "bullish"
    if direction not in ("bullish", "bearish") or not (
        stop < entry < target if bullish else target < entry < stop
    ):
        raise ValueError("invalid_trade_geometry")
    if max_hold_bars < 1 or not 0 <= entry_idx < len(frame):
        raise ValueError("invalid_holding_window")
    risk = abs(entry - stop)
    first = entry_idx if entry_at_open else entry_idx + 1
    end = min(first + max_hold_bars - 1, len(frame) - 1)
    if first > end:
        raise ValueError("no_post_entry_bars")
    exit_idx, exit_price, reason = end, float(frame.Close.iloc[end]), "timeout"
    mfe = mae = 0.0
    false_breakout = False
    time_to_target = None
    for j in range(first, end + 1):
        bar = frame.iloc[j]
        op, high, low = float(bar.Open), float(bar.High), float(bar.Low)
        elapsed = j - first + 1
        # At an opening exit, the later high/low did not occur while invested.
        if (bullish and op <= stop) or (not bullish and op >= stop):
            exit_idx, exit_price, reason = j, op, "gap_stop"
            adverse = entry - op if bullish else op - entry
            mae = max(mae, adverse / entry * 100)
            break
        if (bullish and op >= target) or (not bullish and op <= target):
            exit_idx, exit_price, reason = j, target, "target_conservative_gap"
            mfe = max(mfe, abs(target - entry) / entry * 100)
            time_to_target = elapsed
            break
        favorable = high - entry if bullish else entry - low
        adverse = entry - low if bullish else high - entry
        mfe, mae = max(mfe, favorable / entry * 100), max(mae, adverse / entry * 100)
        false_breakout |= elapsed <= false_breakout_bars and adverse > entry * .01
        if (bullish and low <= stop) or (not bullish and high >= stop):
            exit_idx, exit_price, reason = j, stop, "stop"
            break
        if (bullish and high >= target) or (not bullish and low <= target):
            exit_idx, exit_price, reason = j, target, "target"
            time_to_target = elapsed
            break
    net, gross, cost = net_pnl(entry, exit_price, direction, cost_bps)
    return {"outcome": "win" if net > 1e-10 else "loss" if net < -1e-10 else "breakeven",
            "rr_planned": abs(target-entry)/risk, "rr_realized": net/risk,
            "gross_rr_realized": gross/risk, "return_pct": net/entry*100,
            "cost_pct": cost/entry*100, "exit_idx": exit_idx,
            "exit_date": str(frame.index[exit_idx]), "exit_price": exit_price,
            "exit_reason": reason, "max_favorable_move": mfe, "max_adverse_move": mae,
            "time_to_target": time_to_target, "false_breakout": bool(false_breakout)}
