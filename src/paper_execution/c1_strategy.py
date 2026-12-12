"""MNQ-C1 (prior-session sweep and reclaim) as an `on_minute` strategy for the paper runner. Rules unchanged.

Ported from the frozen `reports/futures/trade_first/v1/engine.py` (`signals`, config C1) and the features it uses
(`src/research/advanced_price_action/stage1_analysis.resample_rth` and `add_trend_features`). Neither file is edited.
The port must reproduce the saved MNQ-C1 signals exactly: `scripts/paper/verify_c1_adapter.py`.

Rule, evaluated on each completed five-minute bar (a bucket only counts if all 5 minutes exist, as in `resample_rth`):
- the bar ends 09:45..11:30 ET, is at least the fourth complete bar of its session, and ATR14 is finite and positive;
- prior = the immediately preceding *scheduled* session's regular-hours high and low, only if that session was seen
  and traded the same contract as this session's first five-minute bar;
- long: low <= prior low - 1 tick and close >= prior low + 1 tick; short mirrors at the prior high; both -> nothing;
- stop one tick beyond the bar's extreme; entry limit close +/- 0.25 x ATR, both rounded away from the trade.
ATR14 is Wilder's average of the five-minute true range per contract segment, computed with pandas' own `ewm`
recursion (adjust=False, alpha=1/14, min_periods=14) so values match bit for bit.
Causal by construction: a bar is judged only when its last minute has arrived; nothing later is visible.
"""
from __future__ import annotations

import math
from collections import deque

OPEN_MINUTE = 570                 # 09:30 ET
_ALPHA_IN = 1 / 14                # pandas converts alpha -> com -> alpha; repeat it for identical floats
_COM = (1 - _ALPHA_IN) / _ALPHA_IN
ALPHA = 1.0 / (1.0 + _COM)
OLD_WT_FACTOR = 1.0 - ALPHA


def tickround(x: float, tick: float, d: int) -> float:
    """Frozen engine's rounding: ceil for d > 0, floor otherwise."""
    return round((math.ceil(x / tick - 1e-9) if d > 0 else math.floor(x / tick + 1e-9)) * tick, 10)


class _WilderATR:
    """pandas `Series.ewm(alpha=1/14, adjust=False, min_periods=14).mean()` on the true range, one value at a time."""

    def __init__(self):
        self.prev_close = math.nan
        self.weighted = math.nan
        self.nobs = 0
        self.history: deque = deque(maxlen=64)          # earlier ATR values, for the 63-bar regime median

    def update(self, high: float, low: float, close: float) -> float:
        pc = self.prev_close
        tr = high - low if pc != pc else max(high - low, abs(high - pc), abs(low - pc))
        self.prev_close = close
        if self.nobs == 0:
            self.weighted = tr
        elif self.weighted == self.weighted:
            old_wt = OLD_WT_FACTOR                        # adjust=False: old weight resets to 1, then decays
            if self.weighted != tr:
                # pandas' compiled kernel (3.0.3, arm64) contracts `old_wt * weighted + new_wt * cur` into one fused
                # multiply-add; math.fma reproduces it bit for bit (verified on all five MNQ contract segments).
                self.weighted = math.fma(old_wt, self.weighted, ALPHA * tr) / (old_wt + ALPHA)
        else:
            self.weighted = tr
        self.nobs += 1
        return self.weighted if self.nobs >= 14 else math.nan


class C1Strategy:
    """`on_minute(minute, emit) -> signal | None`, the replay engine's contract."""

    def __init__(self, scheduled_sessions: list[str], *, tick: float = 0.25, evaluation_sessions=None):
        calendar = sorted(set(scheduled_sessions))
        self.previous = {day: calendar[i - 1] if i else None for i, day in enumerate(calendar)}
        self.tick = tick
        self.evaluation = set(evaluation_sessions) if evaluation_sessions is not None else None
        self.daily: dict[str, dict] = {}                   # session -> high, low, first contract (regular hours)
        self.atr: dict[str, _WilderATR] = {}               # per contract segment, as add_trend_features groups
        self.session = None
        self.bucket, self.rows = None, []
        self.complete_bars = 0
        self.first_bar_contract = None
        self.last_bar = None                              # the bar completed by the latest minute, else None

    def _close_bucket(self):
        self.bucket, self.rows = None, []

    def on_minute(self, m, emit):
        self.last_bar = None
        if m.session != self.session:
            self.session, self.complete_bars, self.first_bar_contract = m.session, 0, None
            self._close_bucket()
        day = self.daily.setdefault(m.session, {"high": m.high, "low": m.low, "contract": m.contract})
        day["high"], day["low"] = max(day["high"], m.high), min(day["low"], m.low)
        bucket = (m.et_minute - OPEN_MINUTE) // 5
        if bucket != self.bucket:
            self.bucket, self.rows = bucket, []
        self.rows.append(m)
        if (m.et_minute - OPEN_MINUTE) % 5 != 4 or len(self.rows) != 5:
            return None                                     # bar not complete (or incomplete: dropped, as frozen)
        rows = self.rows
        high, low = max(r.high for r in rows), min(r.low for r in rows)
        close, volume, contract = rows[-1].close, sum(r.volume for r in rows), rows[-1].contract
        atr_state = self.atr.setdefault(contract, _WilderATR())
        atr = atr_state.update(high, low, close)
        regime_hist = list(atr_state.history)
        atr_state.history.append(atr)
        index = self.complete_bars
        self.complete_bars += 1
        if self.first_bar_contract is None:
            self.first_bar_contract = contract
        clock = m.et_minute + 1                             # bar end, minutes after midnight ET
        self.last_bar = {"session": m.session, "contract": self.first_bar_contract, "bar_end": m.iso_end_et,
                         "clock": clock, "index": index, "close": float(close), "atr": atr, "volume": float(volume)}
        if not 585 <= clock <= 690 or index < 3 or not (atr == atr) or atr <= 0:
            return None
        prior = self.daily.get(self.previous.get(m.session))
        if prior and prior["contract"] != self.first_bar_contract:
            prior = None
        if not prior:
            return None
        tick = self.tick
        long = low <= prior["low"] - tick and close >= prior["low"] + tick
        short = high >= prior["high"] + tick and close <= prior["high"] - tick
        sign = 1 if long and not short else -1 if short and not long else 0
        emit("RULE_EVAL", result="SIGNAL" if sign else "NO_SETUP", bar_end=m.iso_end_et, candidate=sign, blockers=[])
        if not sign or (self.evaluation is not None and m.session not in self.evaluation):
            return None
        extreme = low if sign == 1 else high
        # Frozen regime label: ATR / median of the previous 63 ATR values (shifted, min_periods=63), per contract.
        last63 = regime_hist[-63:]
        median = sorted(last63)[31] if len(last63) == 63 and all(x == x for x in last63) else None
        ratio = atr / median if median else math.nan
        regime = "HIGH" if ratio > 1.25 else "LOW" if ratio < .75 else "NORMAL" if ratio == ratio else "UNKNOWN"
        return {"config": "C1", "session": m.session, "contract": self.first_bar_contract, "signal_time": m.iso_end_et,
                "direction": sign, "signal_close": float(close), "atr": atr,
                "stop": tickround(float(extreme) - sign * tick, tick, -sign),
                "limit": tickround(float(close) + sign * .25 * atr, tick, -sign), "prior5_volume": float(volume),
                "signal_eligible": True, "reason": "ELIGIBLE", "setup": "prior_session_sweep_reclaim",
                "volatility_regime": regime}
