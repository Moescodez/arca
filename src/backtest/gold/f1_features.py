"""Point-in-time features and targets for F1, with a causality guard.

Every row records `max_input_ts_ns`, the start of the latest minute any feature used. It must be before the
decision time; build_row raises otherwise. Targets use only horizon minutes and are kept apart from features.
"""

from __future__ import annotations

import math

import numpy as np

from src.backtest.gold.session_engine import ET, LON, MIN, Market, at

DIRECTION_FEATURES = ["f1_overnight_return", "f2_london_return", "f3_prior_window_return", "f4_atr_ratio",
                      "f5_overnight_range_atr", "f6_prior_window_range_atr"]
MAGNITUDE_FEATURES = ["h1", "h5", "h20", "hon", "ann"]


class CausalityError(RuntimeError):
    pass


def _last_before(m: Market, s: str, t: int):
    d = m.data[s]
    k = int(np.searchsorted(d["ts_ns"], t, "left")) - 1
    return (float(d["close"][k]), int(d["ts_ns"][k])) if k >= 0 else (None, None)


def _first_at_or_after(m: Market, s: str, t: int, before: int):
    d = m.data[s]
    k = int(np.searchsorted(d["ts_ns"], t, "left"))
    return (float(d["open"][k]), int(d["ts_ns"][k])) if k < len(d["ts_ns"]) and d["ts_ns"][k] < before else (None, None)


def horizon_stats(m: Market, s: str):
    """(P0, horizon range, close before 13:30) for a session, or None if the windows lack coverage."""
    T, E = at(s, "08:20", ET), at(s, "13:30", ET)
    if not m.coverage_ok(s, T, E):
        return None
    p0, _ = _last_before(m, s, T)
    hi, lo = m.hilo(s, T, E)
    close, _ = _last_before(m, s, E)
    if p0 is None or hi is None:
        return None
    return p0, hi - lo, close


def build_row(m: Market, s: str, announcement_days: set, covered_history: list):
    """Features for session s from information before 08:20 ET. covered_history: earlier sessions with horizon coverage, oldest first."""
    T = at(s, "08:20", ET)
    start = at(s, "18:00", ET, -1)
    if not m.coverage_ok(s, start, T):
        return None, "OVERNIGHT_COVERAGE"
    atr = m.atr20.get(s)
    if atr is None or len(covered_history) < 20:
        return None, "HISTORY_UNAVAILABLE"
    p0, t_p0 = _last_before(m, s, T)
    o18, t18 = _first_at_or_after(m, s, start, T)
    o_lon, t_lon = _first_at_or_after(m, s, at(s, "08:00", LON), T)
    if None in (p0, o18, o_lon):
        return None, "PRICE_MISSING"
    i, j = m.window(s, start, T)
    d = m.data[s]
    on_hi, on_lo = float(d["high"][i:j].max()), float(d["low"][i:j].min())
    used = [t_p0, t18, t_lon, int(d["ts_ns"][j - 1])]
    prev = covered_history[-1]
    pp0, prange, pclose = horizon_stats(m, prev)
    ratios = [horizon_stats(m, x)[1] / horizon_stats(m, x)[0] for x in covered_history[-20:]]
    used.append(at(prev, "13:30", ET) - MIN)
    row = {"session": s, "decision_ts_ns": T, "p0": p0, "atr20": atr,
           "f1_overnight_return": math.log(p0 / o18), "f2_london_return": math.log(p0 / o_lon),
           "f3_prior_window_return": math.log(pclose / pp0), "f4_atr_ratio": atr / p0,
           "f5_overnight_range_atr": (on_hi - on_lo) / atr, "f6_prior_window_range_atr": prange / atr,
           "h1": math.log(prange / pp0), "h5": math.log(float(np.mean(ratios[-5:]))), "h20": math.log(float(np.mean(ratios))),
           "hon": math.log((on_hi - on_lo) / p0) if on_hi > on_lo else math.log(0.1 / p0),
           "ann": 1 if s in announcement_days else 0, "max_input_ts_ns": max(used)}
    if row["max_input_ts_ns"] >= T:
        raise CausalityError(f"{s}: a feature used a minute at or after the decision time")
    return row, None


def targets(m: Market, s: str):
    h = horizon_stats(m, s)
    if h is None:
        return None
    p0, rng, close = h
    return {"y_mag": math.log(rng / p0), "y_dir": int(close > p0), "tie": int(close == p0), "range_usd_per_contract": rng * 10.0}


def dataset(m: Market, sessions: list, eligible: set, announcement_days: set):
    """Rows for eligible sessions in `sessions`, using all earlier snapshot sessions as history."""
    rows, skipped, covered = [], {}, []
    wanted = set(sessions)
    for s in m.order:
        if s in wanted and s in eligible:
            if not m.coverage_ok(s, at(s, "08:20", ET), at(s, "13:30", ET)):
                skipped[s] = "HORIZON_COVERAGE"
            else:
                row, why = build_row(m, s, announcement_days, covered)
                if row is None:
                    skipped[s] = why
                else:
                    row.update(targets(m, s))
                    rows.append(row)
        elif s in wanted:
            skipped[s] = "NOT_ELIGIBLE_SESSION"
        if horizon_stats(m, s) is not None:
            covered.append(s)
    return rows, skipped
