"""Seeded random-entry control for MNQ-C1 forward paper: `C1RandomControl` (spec `C1-RANDOM-CONTROL-FORWARD-v1`).

It answers the proposal's question "does C1's signal beat matched random entries on the same days?" in a form that
can run forward. It is matched like `random_entry_benchmark_v1` (null N1), with one change forced by causality:

| Matched on              | N1 (development, whole session known)        | Forward control (this class)                    |
|-------------------------|----------------------------------------------|-------------------------------------------------|
| Session                 | the actual signal's                          | same                                            |
| Count                   | one random entry per actual C1 signal        | same                                            |
| Time                    | uniform over the window's eligible bar ends  | uniform over the eligible bar ends **from the   |
|                         | (09:50-11:30), before or after the signal    | signal's own bar to 11:30**: a forward run cannot|
|                         |                                              | act before the signal that triggers it          |
| Direction               | random                                       | random                                          |
| Stop                    | random bar close -/+ the signal's stop       | same                                            |
|                         | distance |close - stop|, rounded away         |                                                 |
| Limit, volume           | bar close +/- 0.25 x that bar's ATR; its     | same                                            |
|                         | 5-minute volume                              |                                                 |
| Everything else         | frozen run_config                            | the same `C1DecisionPolicy` and execution        |

Randomness is a pure function of (seed, session, signal time): SHA-256, no generator state, so a restart or a replay
draws the same entries, and no draw depends on prices after the triggering signal. The seed is fixed at registration.
"""
from __future__ import annotations

import hashlib

from src.paper_execution.c1_strategy import C1Strategy, tickround

WINDOW_LAST_BAR_END = 690           # 11:30 ET, C1's last eligible bar end
SPEC = "C1-RANDOM-CONTROL-FORWARD-v1"


def draw(seed: int, session: str, signal_time: str) -> tuple[float, int]:
    """(u in [0, 1), direction) for one actual signal."""
    digest = hashlib.sha256(f"{SPEC}:{seed}:{session}:{signal_time}".encode()).digest()
    u = int.from_bytes(digest[:8], "big") / 2 ** 64
    return u, 1 if digest[8] & 1 else -1


class C1RandomControl:
    """`on_minute(minute, emit) -> signal | None`. Wraps its own `C1Strategy`, never trades C1's own signals."""

    def __init__(self, scheduled_sessions: list[str], *, seed: int, tick: float = 0.25, evaluation_sessions=None):
        if type(seed) is not int:
            raise ValueError("the control's seed must be an integer fixed at registration")
        self.c1 = C1Strategy(scheduled_sessions, tick=tick, evaluation_sessions=evaluation_sessions)
        self.seed, self.tick = seed, tick
        self.pending: list[dict] = []                  # draws waiting for their bar, this session only
        self.session = None

    def on_minute(self, m, emit):
        if m.session != self.session:
            self.session, self.pending = m.session, []   # an unexecuted draw never carries into another session
        signal = self.c1.on_minute(m, lambda *a, **k: None)
        bar = self.c1.last_bar
        if bar is None:
            return None
        if signal:
            u, direction = draw(self.seed, signal["session"], signal["signal_time"])
            ends = list(range(bar["clock"], WINDOW_LAST_BAR_END + 1, 5))   # from this bar to 11:30
            self.pending.append({"clock": ends[int(u * len(ends))], "direction": direction,
                                 "distance": abs(signal["signal_close"] - signal["stop"]),
                                 "matched_signal_time": signal["signal_time"]})
        due = [p for p in self.pending if p["clock"] == bar["clock"]]
        self.pending = [p for p in self.pending if p["clock"] != bar["clock"]]
        out = None
        for p in due:
            atr = bar["atr"]
            if not (atr == atr) or atr <= 0 or bar["index"] < 3:
                emit("RULE_EVAL", result="FILTERED", candidate=p["direction"], blockers=["RANDOM_BAR_NOT_ELIGIBLE"],
                     bar_end=bar["bar_end"])
                continue
            if out is not None:                        # two draws on one bar: the second is recorded, not traded
                emit("RULE_EVAL", result="FILTERED", candidate=p["direction"], blockers=["RANDOM_DRAW_SAME_BAR"],
                     bar_end=bar["bar_end"])
                continue
            d, close = p["direction"], bar["close"]
            out = {"config": SPEC, "session": bar["session"], "contract": bar["contract"], "signal_time": bar["bar_end"],
                   "direction": d, "signal_close": close, "atr": atr,
                   "stop": tickround(close - d * p["distance"], self.tick, -d),
                   "limit": tickround(close + d * .25 * atr, self.tick, -d), "prior5_volume": bar["volume"],
                   "signal_eligible": True, "reason": "ELIGIBLE", "setup": "random_control",
                   "matched_signal_time": p["matched_signal_time"], "seed": self.seed}
        return out
