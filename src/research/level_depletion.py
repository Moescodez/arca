"""LEVEL-DEPLETION: causal level/touch tracker and the R-TOUCH-LIMIT trading-rule adapter (protocol v2, feasibility gate).

One incremental tracker, fed one 1-minute bar at a time, serves both the outcome-blind census and the replay-engine rule,
so the two cannot diverge. Everything it emits at minute t uses bars up to t's close only (prefix-invariant by
construction; tested). It computes no outcome.

Definitions (protocol v1 §1-2, v2):
- ATR = Wilder ATR(14) of completed 5-minute bars of the session window, carried across sessions (true range uses the
  previous 5-minute close only within the same contract). A touch at minute t uses the ATR before t's 5-minute bar.
- Levels: PDH/PDL = previous session's high/low, only if the previous session traded the same contract; ORH/ORL = high/low
  of the first 30 minutes, active from the first minute after the range.
- Touch of resistance L (support mirrored): armed level, bar high >= L - tol and previous close < L - tol,
  tol = max(2 ticks, 0.1 ATR). After a touch the level re-arms only when a 1-minute close is >= 0.5 ATR inside AND >= 5
  minutes have passed. A level retires at the first completed 5-minute close >= 0.25 ATR beyond it (causal clarification
  of v1's 15-minute "acceptance", which needed later bars). Confluent = another live level within 0.25 ATR.
- Conditions at the touch: ordinal k; approach speed = d x (close_t - close_{t-15}) / ATR; approach relative volume = the
  15-minute volume ending at t / median of the same clock window over the previous 20 sessions (>= 10 needed); causal
  terciles from strictly earlier events of the same tracker (>= 200 needed).
"""
from __future__ import annotations

import bisect
import math
import statistics
from dataclasses import dataclass, field

from src.backtest import research_execution as execution
from src.backtest.replay_engine import RegisteredRules


@dataclass(frozen=True)
class SessionWindow:
    open_minute: int        # first minute of the session window, ET minutes from midnight
    close_minute: int       # first minute after the window
    or_minutes: int = 30
    events_from: int = 0    # first minute a touch may count
    events_until: int = 0   # touches at or after this minute do not count
    tick: float = .25
    bar_minutes: int = 1    # 1 (frozen definition) or 5 (TradingView deep-history variant; documented differences)


NQ = SessionWindow(570, 960, 30, 600, 930, .25)
GC = SessionWindow(500, 810, 30, 530, 780, .10)
NQ5 = SessionWindow(570, 960, 30, 600, 930, .25, 5)       # TradingView 5-minute variant (deep history from 2011-11)
GC5 = SessionWindow(500, 810, 30, 530, 780, .10, 5)


def label_outcome(bars_after: list, ev: dict, horizon_minutes: int = 30, bar_minutes: int = 1) -> str:
    """Reference outcome label for SYNTHETIC parity tests only (never run on market data under the current approvals).
    bars_after: the same session's bars after the touch bar, in order, as objects with et_minute/high/low.
    BREAK: level + 0.5 ATR beyond reached first; HOLD: level - 0.5 ATR inside first; SAME_BAR_AMBIGUOUS: both in one bar;
    NEITHER: neither by the horizon; CENSORED: the session ends before the horizon."""
    d, L, a = ev["side"], ev["price"], ev["atr"]
    beyond, inside = L + d * .5 * a, L - d * .5 * a
    last = ev["minute"] + horizon_minutes                # bars starting after the touch close, up to 30 minutes later
    seen_until = ev["minute"]
    for b in bars_after:
        if b.et_minute > last:
            return "NEITHER"
        up = (b.high >= beyond) if d == 1 else (b.low <= beyond)
        dn = (b.low <= inside) if d == 1 else (b.high >= inside)
        if up and dn:
            return "SAME_BAR_AMBIGUOUS"
        if up:
            return "BREAK"
        if dn:
            return "HOLD"
        seen_until = b.et_minute
    return "NEITHER" if seen_until + bar_minutes > last else "CENSORED"


# B1 placebo levels (LEVEL-DEPLETION-TV5-v1 §B row 6, owner-approved 2026-11-18). Opt-in: LevelTracker(..., placebo=True).
# For each real level, once it is active and an ATR exists: key = session (yyyymmdd) + index (PDH 0, PDL 1, ORH 2, ORL 3);
# u = 0.75 + 0.75 x frac(key x PHI); sign s = +1 if frac(key x SQ2M1) < 0.5 else -1; price = L + s x u x ATR rounded to the tick
# (floor(x / tick + 0.5)); direction from its own geometry: +1 (resistance) if price >= the last close (or the bar open on the
# first bar), else -1. Same touch, re-arm and retirement rules. Placebos never enter confluence or the tercile histories.
PHI, SQ2M1 = 0.6180339887, 0.4142135624
LEVEL_INDEX = {"PDH": 0, "PDL": 1, "ORH": 2, "ORL": 3}


def _frac(x: float) -> float:
    return x - math.floor(x)


@dataclass
class Level:
    name: str
    family: str
    price: float
    d: int                   # +1 resistance (break is up), -1 support (break is down)
    active_from: int
    armed: bool = True
    retired: bool = False
    k: int = 0
    last_touch: int | None = None
    extra: dict = field(default_factory=dict)


class LevelTracker:
    def __init__(self, window: SessionWindow, min_tercile_history: int = 200, placebo: bool = False):
        self.w = window
        self.placebo = placebo
        self.placebos: list[Level] = []
        self.min_hist = min_tercile_history
        self.atr = None
        self._trs: list[float] = []
        self.prev5_close = None
        self.prev5_contract = None
        self.session = None
        self.prev = None            # previous session summary {high, low, contract}
        self.prev2_high = self.prev2_low = None
        self.vol_history: list[dict[int, float]] = []   # previous sessions: minute -> volume
        self.speed_hist: list[float] = []
        self.rvol_hist: list[float] = []

    # ------------------------------------------------------------------ session handling
    def _start(self, m):
        if self.session is not None and self.hi is not None:
            if self.prev is not None:
                self.prev2_high, self.prev2_low = self.prev["high"], self.prev["low"]
            self.prev = {"high": self.hi, "low": self.lo, "contract": self.contract}
            self.vol_history = (self.vol_history + [self.vols])[-20:]
        self.session, self.contract = m.session, m.contract
        self.hi = self.lo = self.open = None
        self.orh = self.orl = None
        self.closes: dict[int, float] = {}
        self.vols: dict[int, float] = {}
        self.levels: list[Level] = []
        self.placebos = []
        self.bucket = None
        self.b = None
        if self.prev is not None and self.prev["contract"] == m.contract:
            two_h = self.prev2_high is not None and self.prev["high"] >= self.prev2_high
            two_l = self.prev2_low is not None and self.prev["low"] <= self.prev2_low
            rng = self.prev["high"] - self.prev["low"]
            self.levels += [Level("PDH", "PD", self.prev["high"], 1, self.w.open_minute, extra={"prev_range": rng, "two_day_extreme": two_h}),
                            Level("PDL", "PD", self.prev["low"], -1, self.w.open_minute, extra={"prev_range": rng, "two_day_extreme": two_l})]

    def _tercile(self, hist: list[float], x: float | None) -> int | None:
        if x is None or len(hist) < self.min_hist:
            return None
        lo = hist[int(len(hist) / 3)]
        hi = hist[int(2 * len(hist) / 3)]
        return 0 if x < lo else 2 if x >= hi else 1

    # ------------------------------------------------------------------ the bar
    def on_minute(self, m) -> list[dict]:
        if m.session != self.session:
            self._start(m)
        t = m.et_minute
        if not (self.w.open_minute <= t < self.w.close_minute):
            return []
        if self.open is None:
            self.open = m.open
        self.hi = m.high if self.hi is None else max(self.hi, m.high)
        self.lo = m.low if self.lo is None else min(self.lo, m.low)
        or_end = self.w.open_minute + self.w.or_minutes
        if t < or_end:
            self.orh = m.high if self.orh is None else max(self.orh, m.high)
            self.orl = m.low if self.orl is None else min(self.orl, m.low)
        elif t == or_end and self.orh is not None:
            self.levels += [Level("ORH", "OR", self.orh, 1, or_end), Level("ORL", "OR", self.orl, -1, or_end)]
        step = self.w.bar_minutes
        prev_close = self.closes.get(t - step)
        self.closes[t] = m.close
        self.vols[t] = m.volume
        events = []
        atr = self.atr
        if self.placebo:
            for lv in self.levels:
                if not lv.extra.get("placebo_made") and t >= lv.active_from:
                    lv.extra["placebo_made"] = True
                    if atr:
                        key = int(str(m.session).replace("-", "")) + LEVEL_INDEX[lv.name]
                        u = .75 + .75 * _frac(key * PHI)
                        sgn = 1 if _frac(key * SQ2M1) < .5 else -1
                        price = math.floor((lv.price + sgn * u * atr) / self.w.tick + .5) * self.w.tick
                        ref = prev_close if prev_close is not None else m.open
                        self.placebos.append(Level("P" + lv.name, lv.family, price, 1 if price >= ref else -1, t))
        if atr and prev_close is not None:
            tol = max(2 * self.w.tick, .1 * atr)
            for group, is_placebo in ((self.levels, False), (self.placebos, True)):
                for lv in group:
                    if lv.retired or t < lv.active_from:
                        continue
                    L, d = lv.price, lv.d
                    reached = (m.high >= L - tol) if d == 1 else (m.low <= L + tol)
                    inside_before = (prev_close < L - tol) if d == 1 else (prev_close > L + tol)
                    if lv.armed and reached and inside_before:
                        lv.k += 1
                        since_prev = None if lv.last_touch is None else t - lv.last_touch
                        lv.armed, lv.last_touch = False, t
                        if self.w.events_from <= t < self.w.events_until:
                            events.append(self._event(m, lv, atr, tol, since_prev, is_placebo))
                    if not lv.armed and lv.last_touch is not None and t - lv.last_touch >= max(5, step) and d * (L - m.close) >= .5 * atr:
                        lv.armed = True
        self._five_minute(m)
        return events

    def _event(self, m, lv, atr, tol, since_prev, is_placebo=False):
        t, d, L = m.et_minute, lv.d, lv.price
        c15 = self.closes.get(t - 15)
        speed = None if c15 is None else d * (m.close - c15) / atr
        rvol = None
        step = self.w.bar_minutes
        win = range(t - 15 + step, t + 1, step)            # the bars covering the 15 minutes that end at this bar's close
        base = [sum(h.get(x, 0.0) for x in win) for h in self.vol_history if all(x in h for x in win)]
        if len(base) >= 10 and all(x in self.vols for x in win):
            med = statistics.median(base)
            rvol = sum(self.vols[x] for x in win) / med if med > 0 else None
        ev = {"session": m.session, "contract": m.contract, "minute": t, "level": lv.name, "family": lv.family, "side": d,
              "price": L, "k": lv.k, "atr": atr, "tol": tol,
              "confluent": False if is_placebo else any(o is not lv and not o.retired and t >= o.active_from and abs(o.price - L) <= .25 * atr for o in self.levels),
              "minutes_since_active": t - lv.active_from, "minutes_since_prev_touch": since_prev,
              "speed": speed, "speed_tercile": self._tercile(self.speed_hist, speed),
              "rvol": rvol, "rvol_tercile": self._tercile(self.rvol_hist, rvol),
              "prev_range_atr": (lv.extra["prev_range"] / atr) if "prev_range" in lv.extra else None,
              "two_day_extreme": lv.extra.get("two_day_extreme"), "dist_open_atr": d * (L - self.open) / atr,
              "close": m.close, "prior5_volume": sum(self.vols.get(x, 0.0) for x in range(t - 5 + step, t + 1, step))}
        if is_placebo:
            ev["placebo"] = True                       # placebos read the tercile histories but never extend them
            return ev
        if speed is not None:
            bisect.insort(self.speed_hist, speed)
        if rvol is not None:
            bisect.insort(self.rvol_hist, rvol)
        return ev

    def _five_minute(self, m):
        key = (m.et_minute - self.w.open_minute) // 5
        if key != self.bucket:
            self.bucket, self.b = key, {"h": m.high, "l": m.low, "n": 0}
        self.b["h"], self.b["l"] = max(self.b["h"], m.high), min(self.b["l"], m.low)
        self.b["n"] += 1
        if (m.et_minute - self.w.open_minute + self.w.bar_minutes) % 5 != 0:   # this bar ends the 5-minute bucket
            return
        h, l, c = self.b["h"], self.b["l"], m.close
        if self.atr:                                   # retirement uses the ATR before this bar
            for lv in self.levels + self.placebos:
                if not lv.retired and m.et_minute >= lv.active_from and lv.d * (c - lv.price) >= .25 * self.atr:
                    lv.retired = True
        pc = self.prev5_close if self.prev5_contract == m.contract else None
        tr = max(h - l, abs(h - pc), abs(l - pc)) if pc is not None else h - l
        if self.atr is None:
            self._trs.append(tr)
            if len(self._trs) == 14:
                self.atr = sum(self._trs) / 14
        else:
            self.atr = (self.atr * 13 + tr) / 14
        self.prev5_close, self.prev5_contract = c, m.contract


# ---------------------------------------------------------------------- trading-rule adapter (R-TOUCH-LIMIT-v1)
QUALIFIERS = {
    "ALL": lambda e: True,                                   # synthetic engine tests only
    "H1": lambda e: e["k"] >= 3,
    "H2": lambda e: e["speed_tercile"] == 2,
    "H3": lambda e: e["rvol_tercile"] == 2,
}


def rule_config(condition: str, reward_risk: int = 2) -> dict:
    if condition not in QUALIFIERS or reward_risk not in (2, 3):
        raise ValueError("unregistered condition or exit")
    return {"id": f"LEVEL_DEPLETION_R_TOUCH_LIMIT_v1_{condition}", "family": "LEVEL_TOUCH", "tf": 1, "exit": f"{reward_risk}R",
            "reward_risk": reward_risk, "condition": condition, "entry": "marketable limit L + d*max(2 ticks, 0.1 ATR), one minute",
            "stop": "L - d*0.5 ATR"}


def rule_config_v2(condition: str) -> dict:
    """R-TOUCH-LIMIT-v2 (LEVEL-DEPLETION v3 continuation). Identical order to v1; versioned because the protocol-v2
    30-minute time exit is formally removed: exits are the stop, the fixed 2R target and the engine's 15:45 ET flat only.
    Consequence: the trade's holding period (up to about 5.75 hours) differs from the hypothesis' 30-minute outcome horizon,
    so Q5 is not a direct translation of the Q2 effect and is reported separately."""
    if condition not in QUALIFIERS:
        raise ValueError("unregistered condition")
    return {"id": f"LEVEL_DEPLETION_R_TOUCH_LIMIT_v2_{condition}", "version": "R-TOUCH-LIMIT-v2", "family": "LEVEL_TOUCH", "tf": 1,
            "exit": "2R", "reward_risk": 2, "condition": condition,
            "entry": "marketable limit L + d*max(2 ticks, 0.1 ATR) at the touch-minute close, eligible for the next minute only",
            "stop": "L - d*0.5 ATR", "time_exit": "none (engine forced flat 15:45 ET)", "engine": "replay_resting_limit_v2"}


class LevelTouchRules(RegisteredRules):
    """Anticipation of a breakout. At the close of a qualifying touch minute: buy (resistance) or sell (support) with a
    MARKETABLE LIMIT at L + d x max(2 ticks, 0.1 ATR), good for the next minute only (tf = 1); protective stop at
    L - d x 0.5 ATR; target and sizing by the engine (fixed 2R, $250 frozen research account). Primary events only
    (not confluent, inside the event window, evaluation sessions)."""

    window = NQ

    def __init__(self, config, evaluation_sessions, tick=.25):
        super().__init__(config, evaluation_sessions, tick)
        self.tracker = LevelTracker(self.window)
        self.qualify = QUALIFIERS[config["condition"]]

    def on_minute(self, m, emit):
        events = self.tracker.on_minute(m)
        if m.session not in self.evaluation:
            return None
        for e in events:
            if e["confluent"] or not self.qualify(e):
                continue
            d, L, atr = e["side"], e["price"], e["atr"]
            limit = execution.tickround(L + d * max(2 * self.tick, .1 * atr), self.tick, d)
            stop = execution.tickround(L - d * .5 * atr, self.tick, -d)
            emit("RULE_EVAL", bar_end=m.iso_end_et, family=self.family, result="SIGNAL",
                 checks=[{"rule": f"{e['level']} touch k={e['k']}", "pass": True, "detail": f"L {L}, ATR {atr:.4f}"}])
            return {"config": self.config["id"], "session": m.session, "contract": m.contract, "signal_time": m.iso_end_et,
                    "direction": d, "signal_close": float(m.close), "stop": stop, "limit": limit,
                    "prior5_volume": float(e["prior5_volume"]), "htf_aligned": True, "signal_eligible": True, "reason": "ELIGIBLE",
                    "setup": f"{e['level']}_K{e['k']}", "volatility_regime": "UNCLASSIFIED", "atr": float(atr), "level": L, "k": e["k"]}
        return None
