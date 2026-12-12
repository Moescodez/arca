"""Forecast-scaled exits: a strategy version that keeps a base hypothesis's entries and replaces its stop and target.

Arm V of the draft GOLD-F1S-EXITS preregistration (docs/xauusd/F1S_EXITS_PREREGISTRATION_DRAFT.md):
stop = entry - d * k * F_hat, rounded away from the entry to the tick; target = 2R from the actual entry and stop;
time exit unchanged. F_hat is the causal F1 forecast range (f1_provider), read at the decision clock only.

Because the stop is part of the signal, the engine sizes the trade from the new stop, exactly as it does for the base
rules. Signals, timing and filters are the base hypothesis's, untouched. With no forecast at the decision clock, the base
signal is returned unchanged and marked FALLBACK_NO_FORECAST (the preregistration excludes those sessions from the
primary comparison in both arms).

Nothing here is registered or run. `k` is fixed only by the registration step.
"""

from __future__ import annotations

from src.backtest.gold.session_engine import Signal, away
from src.backtest.gold.session_hypotheses import r_target

VERSION = "TF-GOLD-SESSION-{base}-F1S-v1"


class ForecastScaledExits:
    def __init__(self, base, provider, k: float, reward_risk: float = 2.0):
        if not k > 0:
            raise ValueError("k must be positive")
        self.base, self.provider, self.k, self.reward_risk = base, provider, float(k), reward_risk
        self.ID = VERSION.format(base=base.ID)
        self.applied: dict[str, float] = {}     # session -> stop distance used
        self.fallback: set[str] = set()

    def signal(self, m, s):
        reason, sig = self.base.signal(m, s)
        if sig is None:
            return reason, None
        f = self.provider.at(s, getattr(m, "now_ns", None))
        if f is None:
            self.fallback.add(s)
            return reason, Signal(sig.direction, sig.signal_end, sig.plan_entry, sig.stop, sig.target, sig.time_exit, sig.volume,
                                  {**sig.detail, "f1s": "FALLBACK_NO_FORECAST"})
        dist = self.k * f["expected_range"]
        d = sig.direction
        self.applied[s] = dist
        return reason, Signal(d, sig.signal_end, sig.plan_entry, lambda e, d=d, dist=dist: away(e - d * dist, e), r_target(self.reward_risk),
                              sig.time_exit, sig.volume, {**sig.detail, "f1s": "APPLIED", "f1_expected_range": f["expected_range"], "k": self.k,
                                                          "stop_distance": dist})
