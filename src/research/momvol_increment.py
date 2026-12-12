"""MOMVOL-INCREMENT-SCREEN-v2: DRAFT for owner review (2026-11-22). Not registered, not frozen, never run on market data.

Question: at an equal impulse (size, clock, volatility, side), does high relative volume add 90-minute continuation, and is
the tradable high-volume move larger than the cost hurdle?

Features come unchanged from src/research/momvol_census.py (momentum, relative volume, causal thresholds, random timing);
this module only collects its events and tests them. It is deliberately pure: no data loader, no file access, no registry
access. A loader is a separate, separately approved change.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist
from typing import Iterable

import numpy as np

from src.research import momvol as M
from src.research import momvol_census as C

DRAFT_ID = "MOMVOL-INCREMENT-SCREEN-v2-DRAFT"
HORIZON = 18                 # bars held: 90 minutes; the only horizon tested
LOCKOUT_MINUTES = 5 * HORIZON
HURDLE_ATR = 0.10            # assumed current-price round trip including the 2-tick stress (see the draft spec)
ALPHA = 0.025                # one-sided, for each of the three tests; a pass needs all three (intersection-union)
EXCLUSION_LEVEL = 0.95       # one-sided upper bound used for "economically excluded"
MIN_SESSIONS = 900
MIN_TRADES = 250
MIN_GROUP_EVENTS = 250
YEARS = (2010, 2011, 2012, 2013, 2014)
MIN_POSITIVE_YEARS = 4
TRIM = 0.01
TOP_TRADES_REMOVED = 2
SESSION_BARS = tuple(range(M.OPENM, M.LASTM + 1, 5))
_N = NormalDist()


@dataclass(frozen=True)
class Events:
    """One element per event, in time order. x is the signed forward move over HORIZON bars in decision-time ATR."""
    arm: np.ndarray          # 0 momentum (any volume), 1 random timing
    d8: np.ndarray
    minute: np.ndarray
    side: np.ndarray
    terc: np.ndarray         # causal ATR tercile (-1 unknown)
    size: np.ndarray         # |15-minute move| / ATR
    impulse: np.ndarray      # size at or above the causal momentum threshold
    highvol: np.ndarray      # relative volume at or above its causal threshold
    x: np.ndarray
    sessions: int            # full sessions supplied


class Collector(C.Census):
    """The census engine with per-event collection instead of aggregation. Feature code is inherited, not copied."""

    def __post_init__(self):
        super().__post_init__()
        self.rows: list[tuple] = []

    def step(self, bar: M.Bar):
        super().step(bar)
        for ev in self.pending:             # created by this bar only; m_day's last value is this bar's |m|
            ev["size"] = self.m_day[-1]
            ev["impulse"] = self.m_day[-1] >= self.thr["m"]

    def _add(self, ev: dict, h: int, x: float):
        if h == HORIZON and ev["arm"] in ("MOM", "RND"):
            self.rows.append((0 if ev["arm"] == "MOM" else 1, ev["d8"], ev["minute"], ev["dir"], ev["terc"], ev["size"],
                              ev["impulse"], ev["rvt"] == 2, x))


def validated(bars: Iterable[M.Bar]) -> tuple[list[M.Bar], int]:
    """Refuse input on which 'bars held' would not mean minutes held, or on which order is not causal."""
    bars = list(bars)
    days: dict[int, list[M.Bar]] = {}
    last = None
    for b in bars:
        key = (b.d8, b.minute)
        if last is not None and key <= last:
            raise ValueError("bars are not strictly ascending")
        last = key
        if b.d8 // 10000 not in YEARS:
            raise ValueError("session outside the draft's 2010-2014 window")
        if not all(math.isfinite(v) for v in (b.open, b.high, b.low, b.close, b.volume)) or b.volume < 0:
            raise ValueError("non-finite price or negative volume")
        if b.high < max(b.open, b.close, b.low) or b.low > min(b.open, b.close):
            raise ValueError("inconsistent OHLC")
        days.setdefault(b.d8, []).append(b)
    full = 0
    for d8, day in days.items():
        if len({b.nonfull for b in day}) != 1:
            raise ValueError(f"mixed session flag on {d8}")
        if not day[0].nonfull:
            if tuple(b.minute for b in day) != SESSION_BARS:
                raise ValueError(f"full session {d8} is not 78 contiguous five-minute bars")
            full += 1
    return bars, full


def collect(bars: Iterable[M.Bar]) -> Events:
    bars, full = validated(bars)
    engine = Collector()
    for b in bars:
        engine.step(b)
    engine.finish()
    rows = sorted(engine.rows, key=lambda r: (r[1], r[2], r[0]))
    cols = list(zip(*rows)) if rows else [()] * 9
    kinds = (int, int, int, int, int, float, bool, bool, float)
    return Events(*(np.asarray(c, dtype=k) for c, k in zip(cols, kinds)), sessions=full)


def lockout(d8: np.ndarray, minute: np.ndarray) -> np.ndarray:
    """One position at a time: a new decision is allowed at the close that ends the previous hold, never earlier."""
    keep = np.zeros(len(d8), dtype=bool)
    day = free = None
    for i, (d, m) in enumerate(zip(d8.tolist(), minute.tolist())):
        if d != day:
            day, free = d, -1
        if m >= free:
            keep[i] = True
            free = m + LOCKOUT_MINUTES
    return keep


def clustered_effect(y: np.ndarray, x: np.ndarray, controls: np.ndarray, cluster: np.ndarray) -> dict:
    """Coefficient of x given controls (Frisch-Waugh), with a session-clustered CR1 standard error."""
    n, k = len(y), controls.shape[1] + 1
    _, code = np.unique(cluster, return_inverse=True)
    g = int(code.max()) + 1 if n else 0
    if g < 2 or n <= k:
        return {"estimate": None, "se": None, "n": n, "clusters": g}
    x_r = x - controls @ np.linalg.lstsq(controls, x, rcond=None)[0]
    denom = float(x_r @ x_r)
    if denom <= 1e-9:
        return {"estimate": None, "se": None, "n": n, "clusters": g}
    y_r = y - controls @ np.linalg.lstsq(controls, y, rcond=None)[0]
    b = float(x_r @ y_r) / denom
    score = np.bincount(code, weights=x_r * (y_r - b * x_r), minlength=g)
    se = math.sqrt(g / (g - 1) * (n - 1) / (n - k) * float(score @ score)) / denom
    return {"estimate": b, "se": se, "n": n, "clusters": g}


def clustered_mean(y: np.ndarray, cluster: np.ndarray) -> dict:
    n = len(y)
    if not n:
        return {"estimate": None, "se": None, "n": 0, "clusters": 0}
    _, code = np.unique(cluster, return_inverse=True)
    g = int(code.max()) + 1
    if g < 2:
        return {"estimate": None, "se": None, "n": n, "clusters": g}
    mean = float(y.mean())
    score = np.bincount(code, weights=y - mean, minlength=g)
    return {"estimate": mean, "se": math.sqrt(g / (g - 1) * float(score @ score)) / n, "n": n, "clusters": g}


def one_sided(est: dict, null: float = 0.0) -> dict:
    b, se = est["estimate"], est["se"]
    if b is None or not se:
        return {**est, "null": null, "p": None, "passed": False, "upper95": None, "ci95": None}
    p = 1 - _N.cdf((b - null) / se)
    return {**est, "null": null, "p": p, "passed": p < ALPHA, "upper95": b + _N.inv_cdf(EXCLUSION_LEVEL) * se,
            "ci95": [b - _N.inv_cdf(0.975) * se, b + _N.inv_cdf(0.975) * se]}


def impulse_controls(minute: np.ndarray, side: np.ndarray, terc: np.ndarray, size: np.ndarray) -> np.ndarray:
    """Equalise the impulse: flexible size, clock, volatility, side.

    Size gets decile dummies plus a linear term within each decile, so a threshold or saturating size effect cannot be
    mistaken for a volume effect. Clock has 30-minute dummies, volatility its causal tercile.
    """
    n = len(size)
    parts = [np.ones(n), (side > 0).astype(float)]
    clock = (minute - M.OPENM) // 30
    parts += [(clock == c).astype(float) for c in np.unique(clock)[1:]]
    parts += [(terc == t).astype(float) for t in np.unique(terc)[1:]]
    band = np.searchsorted(np.quantile(size, np.arange(1, 10) / 10), size, side="right")
    for b in np.unique(band):
        inside = band == b
        if b:
            parts.append(inside.astype(float))
        parts.append(np.where(inside, size - float(size[inside].mean()), 0.0))
    return np.column_stack(parts)


def analyse(ev: Events) -> dict:
    out: dict = {"id": DRAFT_ID, "hurdle_atr": HURDLE_ATR, "sessions": ev.sessions}
    mom = ev.arm == 0
    hv = mom & ev.highvol
    lv = mom & ~ev.highvol
    out["events"] = {"impulse_high_volume": int(hv.sum()), "impulse_other_volume": int(lv.sum()),
                     "random_timing": int((ev.arm == 1).sum())}
    if ev.sessions < MIN_SESSIONS or min(hv.sum(), lv.sum(), (ev.arm == 1).sum()) < MIN_GROUP_EVENTS:
        return {**out, "verdict": "INSUFFICIENT_OBSERVATIONS", "advance": False}
    keep = lockout(ev.d8[hv], ev.minute[hv])
    trades, day, side = ev.x[hv][keep], ev.d8[hv][keep], ev.side[hv][keep]
    out["trades"] = int(len(trades))
    if len(trades) < MIN_TRADES:
        return {**out, "verdict": "INSUFFICIENT_OBSERVATIONS", "advance": False}

    t1 = one_sided(clustered_mean(trades, day), HURDLE_ATR)
    t2 = one_sided(clustered_effect(ev.x[mom], ev.highvol[mom].astype(float),
                                    impulse_controls(ev.minute[mom], ev.side[mom], ev.terc[mom], ev.size[mom]), ev.d8[mom]))
    both = np.flatnonzero(hv | (ev.arm == 1))
    t3 = one_sided(clustered_effect(ev.x[both], hv[both].astype(float), np.ones((len(both), 1)), ev.d8[both]))
    naive = one_sided(clustered_effect(ev.x[mom], ev.highvol[mom].astype(float), np.ones((int(mom.sum()), 1)), ev.d8[mom]))

    year = day // 10000
    by_year = {y: float(trades[year == y].mean()) for y in YEARS if (year == y).any()}
    srt = np.sort(trades)
    cut = int(math.floor(TRIM * len(srt)))
    best = max(by_year, key=lambda y: float((trades[year == y] - HURDLE_ATR).sum()))
    vetoes = {
        "four_of_five_years_net_positive": sum(v > HURDLE_ATR for v in by_year.values()) >= MIN_POSITIVE_YEARS,
        "trimmed_mean_clears_hurdle": float(srt[cut: len(srt) - cut].mean()) > HURDLE_ATR,
        "without_two_best_trades_clears_hurdle": float(srt[:-TOP_TRADES_REMOVED].mean()) > HURDLE_ATR,
        "without_best_year_clears_hurdle": len(by_year) > 1 and float(trades[year != best].mean()) > HURDLE_ATR,
        "long_and_short_gross_positive": all((side == s).any() and float(trades[side == s].mean()) > 0 for s in (-1, 1)),
    }
    out.update(T1_move_above_hurdle=t1, T2_volume_increment=t2, T3_above_random_timing=t3,
               descriptive_unadjusted_increment=naive, vetoes=vetoes, mean_by_year=by_year,
               mean_by_side={int(s): float(trades[side == s].mean()) for s in np.unique(side)})
    return {**out, **verdict(t1, t2, t3, vetoes)}


def verdict(t1: dict, t2: dict, t3: dict, vetoes: dict) -> dict:
    """Fixed precedence. Only PASS_TO_CONFIRMATION advances; no other label earns a second look at this window."""
    if any(t["p"] is None for t in (t1, t2, t3)):
        label = "INVALID"
    elif t1["passed"] and t2["passed"] and t3["passed"]:
        label = "PASS_TO_CONFIRMATION" if all(vetoes.values()) else "NOT_ROBUST"
    elif t1["upper95"] < HURDLE_ATR:
        label = "ECONOMICALLY_EXCLUDED"
    elif not t1["passed"]:
        label = "INCONCLUSIVE_INSUFFICIENT_PRECISION"
    elif not t2["passed"]:
        label = "NO_VOLUME_INCREMENT_DEMONSTRATED"
    else:
        label = "NOT_BETTER_THAN_RANDOM_TIMING"
    return {"verdict": label, "advance": label == "PASS_TO_CONFIRMATION"}
