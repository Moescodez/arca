"""R1 round-number rejection (GOLD-ROUND-NUMBER-SPEC-v1) on the event-clock GoldReplayEngine.

New module. No frozen engine or saved rule is edited: the R1 strategy replaces the engine's strategy object after
construction, as TF-GOLD-IMOM-SETTLE-v1 did. Fills, stops, targets, time exits and the fixed-risk ledger are
GoldReplayEngine's own (gold_batch_compat_v1). Every decision reads only minutes the clock has pushed.
"""

from __future__ import annotations

import math

from src.backtest.gold import round_spec as spec
from src.backtest.gold.replay_gold import ClockMarket, GoldReplayEngine
from src.backtest.gold.session_engine import ET, MIN, TICK, Signal, at, away, iso, ticks
from src.backtest.gold.session_hypotheses import r_target

HID = spec.HID
NS = 1_000_000_000


def _cents(x: float) -> int:
    return int(round(x * 100))


def level_above(h0: float, offset: float, spacing: float = spec.SPACING_USD) -> float:
    """Lowest grid level L with L - 1 tick > h0."""
    sp, off, t = _cents(spacing), _cents(offset), _cents(TICK)
    k = math.floor((_cents(h0) + t - off) / sp) + 1
    return (off + k * sp) / 100


def level_below(lo0: float, offset: float, spacing: float = spec.SPACING_USD) -> float:
    """Highest grid level L with L + 1 tick < lo0."""
    sp, off, t = _cents(spacing), _cents(offset), _cents(TICK)
    k = math.ceil((_cents(lo0) - t - off) / sp) - 1
    return (off + k * sp) / 100


def setup(bar: dict, pre_hi: float, pre_lo: float, atr: float, offset: float):
    """(direction, level) for a qualifying bar, else (0, None). Direction -1 fades an approach from below."""
    eps = 1e-9
    found = []
    L = level_above(pre_hi, offset)
    if (bar["open"] < L - eps and bar["high"] >= L - TICK - eps and bar["high"] <= L + spec.SHALLOW_ATR * atr + eps
            and bar["close"] <= L - spec.REJECT_ATR * atr + eps):
        found.append((-1, L))
    L = level_below(pre_lo, offset)
    if (bar["open"] > L + eps and bar["low"] <= L + TICK + eps and bar["low"] >= L - spec.SHALLOW_ATR * atr - eps
            and bar["close"] >= L + spec.REJECT_ATR * atr - eps):
        found.append((1, L))
    return found[0] if len(found) == 1 else (0, None)


class RoundRule:
    """signal(m, s, after_ns) scans 5-minute bars ending after after_ns, in order, up to the clock (m.now_ns)."""

    def __init__(self, target_r: float = spec.TARGETS[spec.PRIMARY], offset: float = 0.0):
        self.target_r, self.offset = float(target_r), float(offset)
        self.ID = HID

    def signal(self, m, s, after_ns: int | None = None):
        atr = m.atr20.get(s)
        if atr is None:
            return "ATR_UNAVAILABLE", None
        so = at(s, "18:00", ET, -1)
        a, b = at(s, spec.WINDOW_START_ET, ET), at(s, spec.WINDOW_END_ET, ET)
        lo = a if after_ns is None else max(a, after_ns)
        now = getattr(m, "now_ns", None)
        d = m.data[s]
        for x in m.bars5(s, lo, b):
            if x["end"] <= lo or (now is not None and x["end"] > now):
                continue
            if not m.coverage_ok(s, so, x["end"]):
                return "GAP_RULE", None
            pre_hi, pre_lo = m.hilo(s, so, x["start"])
            if pre_hi is None:
                continue
            direction, level = setup(x, pre_hi, pre_lo, atr, self.offset)
            if not direction:
                continue
            stop_price = level - direction * spec.STOP_ATR * atr
            plan_entry = ticks(x["close"] + direction * TICK)
            london = x["end"] <= at(s, "08:20", ET)
            detail = {"level": level, "level_type": ("placebo" if self.offset else ("100" if _cents(level) % 10_000 == 0 else "50")),
                      "atr20": atr, "pre_high": pre_hi, "pre_low": pre_lo, "bar_open": x["open"], "bar_high": x["high"],
                      "bar_low": x["low"], "bar_close": x["close"], "block": "london" if london else "new_york",
                      "offset": self.offset, "target_r": self.target_r}
            return "SIGNAL", Signal(direction, x["end"], plan_entry, (lambda e, p=stop_price: away(p, e)), r_target(self.target_r),
                                    x["end"] + spec.HOLD_MINUTES * MIN, x["volume"], detail)
        return "NO_SIGNAL", None


def make_round_strategy(rule: RoundRule):
    class RoundStrategy:
        ID = HID

        def __init__(self, config, evaluation_sessions, tick=TICK):
            self.evaluation = set(evaluation_sessions)
            self.market = ClockMarket(None)
            self.session, self.done, self.pending, self.scanned = None, True, [], None
            self.final_reason: dict[str, str] = {}
            self.specs: dict[str, object] = {}

        def on_minute(self, m, emit):
            self.market.push(m)
            if m.session != self.session:
                self.session, self.scanned = m.session, None
                self.done = m.session not in self.evaluation
                a, b = at(m.session, spec.WINDOW_START_ET, ET), at(m.session, spec.WINDOW_END_ET, ET)
                self.pending = [] if self.done else list(range(a + 5 * MIN, b + 1, 5 * MIN))
            now = (m.start_utc + 60) * NS
            if self.done or not self.pending or now < self.pending[0]:
                return None
            boundary = None
            while self.pending and self.pending[0] <= now:
                boundary = self.pending.pop(0)
            self.market.now_ns = now
            reason, sig = rule.signal(self.market.view(), m.session, self.scanned)
            self.scanned = boundary
            self.final_reason[m.session] = reason
            if sig is None:
                if reason != "NO_SIGNAL" or not self.pending:
                    self.done = True
                return None
            self.done = True
            if sig.signal_end < now:
                emit("EXECUTION_UNCERTAIN", code="SIGNAL_SEEN_LATE", minute=m.iso_et, note="Signal bar ended before this minute; a data gap delayed it.",
                     open=m.open, high=m.high, low=m.low, close=m.close)
            key = f"{m.session}|{sig.signal_end}"
            self.specs[key] = sig
            return {"session": m.session, "contract": m.contract, "direction": sig.direction, "signal_time": iso(sig.signal_end),
                    "signal_close": ticks(sig.plan_entry - sig.direction * TICK), "limit": sig.plan_entry, "stop": sig.stop(sig.plan_entry),
                    "setup": HID, "signal_eligible": True, "prior5_volume": sig.volume, "volatility_regime": None, "spec_key": key,
                    "signal_end_ns": sig.signal_end, "time_exit_ns": sig.time_exit, "detail": sig.detail}

        def structure_asof(self, _):
            return None

        hour = None
        builders: dict = {}

    return RoundStrategy


class RoundEngine(GoldReplayEngine):
    """gold_round_r1_v1: GoldReplayEngine with the R1 strategy and the fixed-risk ledger."""

    def __init__(self, data, evaluation, rule: RoundRule, strategy_id: str, retain_events: bool = False):
        super().__init__(data, HID, evaluation, "causal", account_mode="fixed_risk_ledger_v1", rules=rule, strategy_id=strategy_id,
                         retain_events=retain_events)
        self.rule = rule
        self.strategy = make_round_strategy(rule)(self.config, evaluation, self.tick)
        self._emit("MODEL", model=spec.MODEL, spec=spec.NAME, target_r=rule.target_r, level_offset=rule.offset,
                   spacing_usd=spec.SPACING_USD, window_et=f"{spec.WINDOW_START_ET}-{spec.WINDOW_END_ET}", hold_minutes=spec.HOLD_MINUTES)
