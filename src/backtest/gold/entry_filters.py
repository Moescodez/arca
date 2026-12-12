"""Entry filters (EntryPolicy plug-ins) for registered research. Engineering only: nothing here is registered or run.

F1QuietDayFilter, candidate for GOLD-G3-QUIET-SPEC-v1 (draft, docs/xauusd/PROFITABILITY_READINESS_REPORT.md):
trade a signal only when today's frozen F1 magnitude forecast (log of expected 08:20-13:30 range / P0) is at or below
the 33.3rd percentile of the same forecast over the previous W eligible sessions. Causal by construction:
- today's forecast is read from the engine only after the 08:20 ET FORECAST event (engine.current_forecast);
- the comparison set holds only sessions strictly before today, each of whose forecasts used only its own pre-08:20 data;
- with no forecast today, or fewer than W earlier forecasts, the signal is skipped (reason recorded).
"""

from __future__ import annotations

import numpy as np

from src.backtest.gold.replay_gold import EntryPolicy


class F1QuietDayFilter(EntryPolicy):
    def __init__(self, provider, window: int = 120, percentile: float = 100 / 3):
        if window < 20 or not 0 < percentile < 100:
            raise ValueError("window >= 20 and 0 < percentile < 100")
        self.provider, self.window, self.percentile = provider, window, percentile
        self.name = f"f1_quiet_p{percentile:.1f}_w{window}_v1"
        self.log: dict[str, dict] = {}

    def threshold(self, session: str):
        prior = [f["log_range"] for s, f in sorted(self.provider.forecasts.items()) if s < session]
        if len(prior) < self.window:
            return None
        return float(np.percentile(prior[-self.window:], self.percentile))

    def review(self, engine, signal, decision):
        s = signal["session"]
        f = engine.current_forecast
        if f is None or f.get("session") != s:
            self.log[s] = {"skip": "NO_FORECAST"}
            return "NO_FORECAST"
        q = self.threshold(s)
        if q is None:
            self.log[s] = {"skip": "HISTORY"}
            return "HISTORY"
        quiet = f["log_range"] <= q
        self.log[s] = {"log_range": f["log_range"], "threshold": q, "quiet": quiet}
        return None if quiet else "NOT_QUIET"
