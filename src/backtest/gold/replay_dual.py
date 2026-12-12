"""gold_dual_stream_v1: signals from one minute stream, execution on another (GOLD-G3-QUIET-SPEC-v2, Part B).

DualStreamEngine extends GoldReplayEngine without editing it. The clock, the strategy, coverage, the forecast and the
filter all run on the SIGNAL stream (GC). Orders are filled, managed and closed on the EXECUTION stream (MGC):
- a pending order fills at the first execution minute at or after the signal (open + 1 adverse tick); if no execution
  minute exists before the order's end, the engine's existing rule rejects it as ENTRY_MINUTE_MISSING;
- stops, targets, MFE and MAE are judged on execution minutes only; a signal minute with no execution minute is skipped;
- time exits use the last execution minute seen (its close - 1 tick), as gold_batch_compat_v1 does for one stream;
- the frozen liquidity cap uses execution-stream volume over the signal bar's five minutes [end - 5 min, end).
Execution minutes that fall on a signal-stream gap are not seen (counted by `unseen_execution_minutes`).
With identical streams the engine behaves exactly like GoldReplayEngine (tested).
"""

from __future__ import annotations

import numpy as np

from src.backtest.gold.replay_gold import GoldMinuteData, GoldReplayEngine

MODEL = "gold_dual_stream_v1"
NS = 1_000_000_000


class DualStreamEngine(GoldReplayEngine):
    def __init__(self, signal_data: GoldMinuteData, exec_data: GoldMinuteData, hid: str, evaluation: list[str], *args, **kwargs):
        super().__init__(signal_data, hid, evaluation, *args, **kwargs)
        self.exec = exec_data
        self._exec_at = {int(t): i for i, t in enumerate(exec_data.start_utc)}
        self._exec_ns = np.asarray(exec_data.start_utc, dtype="int64") * NS
        self._exec_vol = np.asarray(exec_data.volume, dtype=float)
        self.last_exec = None
        self.exec_volume_used: dict[str, float] = {}
        sig = set(int(t) for t in signal_data.start_utc)
        self.unseen_execution_minutes = sum(1 for t in exec_data.start_utc if int(t) not in sig)

    def _exec_bar(self, m):
        i = self._exec_at.get(int(m.start_utc))
        if i is None or self.exec.session[i] != m.session:
            return None
        return self.exec.bar(i)

    def _fill(self, m, ts):
        e = self._exec_bar(m)
        if e is None:
            return None        # stays pending; the engine rejects it at the order's end or at the session change
        return super()._fill(e, ts)

    def _manage_compat(self, m, ts):
        e = self._exec_bar(m)
        if e is None:
            return None
        self.last_exec = (e, ts)
        return super()._manage_compat(e, ts)

    def _time_exit(self):
        saved = self.prev_bar
        if self.last_exec is not None:
            self.prev_bar = self.last_exec
        try:
            return super()._time_exit()
        finally:
            self.prev_bar = saved
            self.last_exec = None

    def _decide_compat(self, signal, m):
        end = int(signal["signal_end_ns"])
        lo, hi = np.searchsorted(self._exec_ns, end - 5 * 60 * NS, "left"), np.searchsorted(self._exec_ns, end, "left")
        vol = float(self._exec_vol[lo:hi].sum())
        self.exec_volume_used[signal["session"]] = vol
        return super()._decide_compat({**signal, "prior5_volume": vol}, m)

    def snapshot(self):
        return {**super().snapshot(), "execution_model": MODEL}
