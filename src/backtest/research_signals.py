"""Corrected signal version for the registered 1h/15m preset family.

The frozen `research_workbench.signals` skips index 1 of each session, which is the
15-minute bar ending 10:00, though the specification allows signals from 09:50.
Its hash keys saved results, so it stays as it is and this version sits beside it.
The rules are otherwise the same. Bars are still causal, and the features still come
from `research_workbench.features`.

Two things change. The time window alone now decides which bars are eligible. The
pullback stop now reaches the previous session when the current session has fewer
than two preceding bars, because the specification says "current and preceding two
entry bars" and the Pine does the same.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.backtest import research_execution as execution

SIGNAL_VERSION = "signals_v2_window_only"


def signals(config, minute, frame, info):
    rows = []
    tick = .25
    earlier = None
    for day, session in frame.groupby("session_end_date", sort=True):
        bars = session.reset_index(drop=True)
        lookback, earlier = earlier, bars.tail(2)
        if day not in info["evaluation_sessions"]:
            continue
        opening = minute[minute.session_end_date.eq(day)]
        oh = float(opening.iloc[:15].high.max())
        ol = float(opening.iloc[:15].low.min())
        pending = None
        for i, r in bars.iterrows():
            clock = r.bar_end_et.hour * 60 + r.bar_end_et.minute
            if not 590 <= clock <= 690:
                continue
            d = 0
            extreme = None
            if config["family"] == "OR_RETEST":
                if pending:
                    born, side = pending
                    level = oh if side == 1 else ol
                    if r.bar_end_et - born > pd.Timedelta(minutes=45) or (side == 1 and r.close < ol) or (side == -1 and r.close > oh):
                        pending = None
                    elif r.low <= level <= r.high and side * (r.close - level) >= tick and side * (r.close - r.open) > 0:
                        d = side
                        pending = None
                previous = bars.iloc[i - 1].close
                breakout = 1 if r.close >= oh + tick and previous <= oh else -1 if r.close <= ol - tick and previous >= ol else 0
                if not d and breakout and pending is None:
                    pending = (r.bar_end_et, breakout)
                if d:
                    extreme = min(r.low, r.support) if d == 1 else max(r.high, r.resistance)
            elif config["family"] == "TREND_PULLBACK":
                prev = bars.iloc[i - 1]
                long = prev.close > prev.ema20 and r.low <= r.ema20 and r.close >= r.ema20 + tick and r.close > r.open
                short = prev.close < prev.ema20 and r.high >= r.ema20 and r.close <= r.ema20 - tick and r.close < r.open
                d = 1 if long else -1 if short else 0
                if d:
                    window = bars.iloc[max(0, i - 2):i + 1]
                    if i < 2 and lookback is not None:
                        window = pd.concat([lookback.tail(2 - i), window])
                    extreme = min(window.low.min(), r.support) if d == 1 else max(window.high.max(), r.resistance)
            else:
                long = r.low <= r.support - tick and r.close >= r.support + tick and r.close > r.open
                short = r.high >= r.resistance + tick and r.close <= r.resistance - tick and r.close < r.open
                d = 1 if long else -1 if short else 0
                if d:
                    extreme = r.low if d == 1 else r.high
            structure = r.structure_long if d == 1 else r.structure_short
            if not d or pd.isna(r.trend) or int(r.trend) != d or pd.isna(structure) or not bool(structure) or not np.isfinite(extreme) or r.volume <= 0:
                continue
            rows.append({"config": config["id"], "session": str(day), "contract": r.selected_contract,
                         "signal_time": r.bar_end_et.isoformat(), "direction": d, "signal_close": float(r.close),
                         "stop": execution.tickround(extreme - d * tick, tick, -d),
                         "limit": float(r.close) + d * tick, "prior5_volume": float(r.volume),
                         "htf_aligned": True, "signal_eligible": True, "reason": "ELIGIBLE",
                         "setup": config["family"], "volatility_regime": "UNCLASSIFIED", "atr": 0.})
    return rows
