"""Causal F1 forecasts for trading research: the frozen F1 model, computed per session from features before 08:20 ET.

Differs from F1's evaluation data set (f1_features.dataset) in one deliberate way. That data set keeps a session only if
its 08:20-13:30 horizon has data, a filter on the outcome window. A trading rule cannot know at 08:20 whether later
minutes will exist (the look-ahead found by GOLD-SESSIONS-V1-CAUSAL-COVERAGE-DIAG-1), so here every eligible session gets
a forecast whenever its features exist, whatever happens to its horizon. Features and the frozen coefficients are
unchanged; build_row's guard (latest input minute before 08:20) still applies to every row.

Eligibility uses only facts known in advance: not a roll session, not an early close or halt (the calendar).
`at(session, now_ns)` returns nothing until the clock reaches 08:20 ET.
"""

from __future__ import annotations

import math

import pandas as pd

from src.backtest.gold import f1_eval, f1_features as ff
from src.backtest.gold.session_engine import ET, Market, at

VERSION = "GOLD-F1-CAUSAL-PROVIDER-v1"


def calendar_eligible(table: pd.DataFrame) -> set:
    """Sessions that are neither roll sessions nor early closes or partial windows (known before the session)."""
    bad = table.roll_event.astype(bool) | (table.early_close == True) | (table.calendar_reason == "window_not_fully_open")  # noqa: E712
    return set(table[~bad].session.astype(str))


class F1CausalProvider:
    def __init__(self, market: Market, coefficients: dict, announcement_days: set, eligible: set, sessions=None):
        self.coefficients, self.version = coefficients, VERSION
        self.forecasts: dict[str, dict] = {}
        self.skipped: dict[str, str] = {}
        wanted = set(sessions) if sessions is not None else None
        covered: list[str] = []
        for s in market.order:
            if (wanted is None or s in wanted):
                if s not in eligible:
                    self.skipped[s] = "NOT_ELIGIBLE_SESSION"
                else:
                    row, why = ff.build_row(market, s, announcement_days, covered)
                    if row is None:
                        self.skipped[s] = why
                    else:
                        pred = f1_eval.predict(coefficients, [row])
                        log_range = float(pred["mag_model"][0])
                        self.forecasts[s] = {"session": s, "decision_ns": int(row["decision_ts_ns"]), "p0": row["p0"],
                                             "log_range": log_range, "expected_range": math.exp(log_range) * row["p0"],
                                             "p_up": float(pred["p_model"][0]), "max_input_ts_ns": int(row["max_input_ts_ns"]),
                                             "ann": row["ann"], "provider": VERSION}
            if ff.horizon_stats(market, s) is not None:   # history for later sessions: completed sessions only
                covered.append(s)

    def at(self, session: str, now_ns: int | None):
        """The session's forecast if the clock has reached 08:20 ET, else None."""
        f = self.forecasts.get(session)
        if f is None or now_ns is None or now_ns < at(session, "08:20", ET):
            return None
        return f

    def __call__(self, session: str):
        """For GoldReplayEngine(forecast_provider=...), which calls it once the clock reaches 08:20 ET."""
        return self.forecasts.get(session)
