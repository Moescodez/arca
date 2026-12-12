#!/usr/bin/env python3
"""Synthetic-only operating characteristics of MOMVOL-INCREMENT-SCREEN-v2 (DRAFT). Reads no market data and no registry.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/momvol_increment_synthetic.py --paths 300 --end-to-end 20 --out FILE

Two parts:
1. Decision rule: many null price paths go through the real engine; known effects are then added to the event outcomes,
   so each scenario's truth is exact.
2. End to end: the effect is put into the prices themselves, for a smaller number of paths.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.research import momvol as M  # noqa: E402
from src.research import momvol_increment as S  # noqa: E402

BASE_SEED = 20261122
NONFULL_SESSIONS = 80        # weekdays 2010-06-07..2014-12-31 less these leaves about the 1,113 admissible sessions
SUBSTEPS = 4


def calendar() -> tuple[list[int], set[int]]:
    d, days = date(2010, 6, 7), []
    while d <= date(2014, 12, 31):
        if d.weekday() < 5:
            days.append(int(d.strftime("%Y%m%d")))
        d += timedelta(days=1)
    short = set(np.random.default_rng(BASE_SEED).choice(days, NONFULL_SESSIONS, replace=False).tolist())
    return days, short


DAYS, SHORT = calendar()


def price_path(seed: int, drift: float = 0.0, volume_matters: bool = False) -> tuple[list[M.Bar], dict[int, float]]:
    """Synthetic NQ-like bars: volatility clusters by day, U-shape by clock, fat tails, volume that rises with |return|.

    drift > 0 plants continuation in the prices after a large 15-minute move: everywhere (volume irrelevant) or only
    when that move also had high volume. Returns the bars and each session's day-volume factor.
    """
    rng = np.random.default_rng(seed)
    n = len(DAYS)
    logv = np.zeros(n)
    shocks = rng.normal(0, 0.12, n)
    for i in range(1, n):
        logv[i] = 0.95 * logv[i - 1] + shocks[i]
    u = np.abs(np.arange(78) - 38.5) / 38.5
    clock = 0.8 + 0.6 * u ** 2
    z = rng.standard_t(6, (n, 78, SUBSTEPS)) / np.sqrt(1.5) / np.sqrt(SUBSTEPS)
    sd = 2.2 * np.exp(logv)[:, None] * clock[None, :]
    move = z.sum(axis=2)
    factor = np.exp(rng.normal(0, 0.3, n))
    volume = 1000 * (1 + u ** 2) * factor[:, None] * np.exp(0.45 * np.abs(move) + rng.normal(0, 0.35, (n, 78)))

    bars, px = [], 2200.0
    for i, d8 in enumerate(DAYS):
        nonfull = d8 in SHORT
        count = 42 if nonfull else 78
        closes: list[float] = []
        push, left = 0.0, 0
        steps = (z[i, :count] * sd[i, :count, None]).tolist()
        vols = volume[i, :count].tolist()
        for s in range(count):
            o = hi = lo = px
            for step in steps[s]:
                px += step + push / SUBSTEPS
                hi, lo = max(hi, px), min(lo, px)
            bars.append(M.Bar(d8, M.OPENM + 5 * s, o, hi, lo, px, vols[s], nonfull))
            closes.append(px)
            left -= 1
            if left <= 0:
                push = 0.0
            if drift and s >= 3 and left <= 0:
                scale = 1.6 * sd[i, s]
                m = (px - closes[s - 3]) / scale
                loud = sum(vols[s - 2: s + 1]) > 1.35 * 3 * 1000 * (1 + u[s] ** 2) * 1.43
                if abs(m) >= 0.75 and (loud or not volume_matters):
                    push, left = float(np.sign(m)) * drift * scale / S.HORIZON, S.HORIZON
    return bars, dict(zip(DAYS, factor.tolist()))


def scenarios(ev: S.Events, factor: dict[int, float], rng: np.random.Generator) -> dict[str, np.ndarray]:
    """Amount added to x per event. 'imp' is an impulse whether it was sampled by momentum or by random timing."""
    imp, sig = ev.impulse.astype(float), (ev.impulse & ev.highvol).astype(float)
    size = ev.size
    med = float(np.median(size[ev.impulse]))
    high = float(np.quantile(size[ev.impulse], 0.7))
    _, code = np.unique(ev.d8, return_inverse=True)
    shared = rng.normal(0.4, 0.5, int(code.max()) + 1)[code]
    busy = np.array([factor[int(d)] > 1.3 for d in ev.d8], dtype=float)
    year = ev.d8 // 10000
    return {
        # volume adds nothing in every N scenario: any pass is a false pass
        "N0 no effect": np.zeros(len(size)),
        "N1 momentum only, flat 0.4": 0.4 * imp,
        "N2 momentum only, varies by day": shared * imp,
        "N3 impulse size only, saturating": imp * 0.9 * np.clip(size / med - 0.5, 0, 1),
        "N4 impulse size only, threshold": imp * 0.8 * (size >= high),
        "N5 time of day only": imp * np.where(ev.minute < 690, 0.8, 0.05),
        "N6 volatility regime only": imp * np.where(ev.terc == 2, 0.8, 0.05),
        "N7 market drift, long side only": 0.5 * ev.side.astype(float),
        # volume adds something, but there is no tradable edge
        "B1 increment real, move equals hurdle": S.HURDLE_ATR * sig,
        # fragile or one-sided: should not pass
        "F1 effect in 2012 only": sig * 1.2 * (year == 2012),
        "F2 effect on longs only": sig * np.where(ev.side > 0, 0.8, -0.1),
        # true effects: passes are wanted
        "P1 volume-only move 0.15": 0.15 * sig,
        "P2 volume-only move 0.20": 0.20 * sig,
        "P3 volume-only move 0.30": 0.30 * sig,
        "P4 volume-only move 0.40": 0.40 * sig,
        "P5 volume-only move 0.50": 0.50 * sig,
        # known limitation: an omitted cause that travels with volume
        "L1 busy-day cause, not volume": 1.0 * imp * busy,
    }


def tally(results: list[dict]) -> dict:
    n = len(results)
    labels = Counter(r["verdict"] for r in results)
    tested = [r for r in results if "T1_move_above_hurdle" in r]
    out = {"n": n, "pass_rate": sum(r["advance"] for r in results) / n, "verdicts": dict(labels.most_common())}
    if tested:
        m = len(tested)
        names = {"T1": "T1_move_above_hurdle", "T2": "T2_volume_increment", "T3": "T3_above_random_timing",
                 "unadjusted_increment": "descriptive_unadjusted_increment"}
        out["reject_rate"] = {k: sum(r[v]["passed"] for r in tested) / m for k, v in names.items()}
        out["mean_estimate"] = {k: float(np.mean([r[v]["estimate"] for r in tested])) for k, v in names.items()}
        out["mean_se"] = {k: float(np.mean([r[v]["se"] for r in tested])) for k, v in names.items()}
        out["veto_fail_rate"] = {k: sum(not r["vetoes"][k] for r in tested) / m for k in tested[0]["vetoes"]}
        out["mean_trades"] = float(np.mean([r["trades"] for r in tested]))
        out["looser_rule_pass_rate"] = sum(   # comparison only: point estimate over the hurdle, no interval
            r["T1_move_above_hurdle"]["estimate"] > S.HURDLE_ATR and r["T2_volume_increment"]["passed"]
            and r["T3_above_random_timing"]["passed"] and all(r["vetoes"].values()) for r in tested) / m
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--paths", type=int, default=300)
    ap.add_argument("--end-to-end", type=int, default=20)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    started = time.monotonic()
    collected: dict[str, list[dict]] = {}
    for k in range(a.paths):
        bars, factor = price_path(BASE_SEED + k)
        ev = S.collect(bars)
        del bars
        rng = np.random.default_rng([BASE_SEED, k])
        for name, add in scenarios(ev, factor, rng).items():
            collected.setdefault(name, []).append(S.analyse(replace(ev, x=ev.x + add)))
        if (k + 1) % 25 == 0 or k == 0:
            print(f"paths {k + 1}/{a.paths} after {time.monotonic() - started:.0f}s", flush=True)
    end_to_end = {}
    worlds = {"E1 prices: momentum continues, volume irrelevant": (1.5, False),
              "E2 prices: only high-volume impulses continue": (1.5, True)}
    for j, (name, (drift, matters)) in enumerate(worlds.items()):
        res = []
        for k in range(a.end_to_end):
            res.append(S.analyse(S.collect(price_path(BASE_SEED + 100_000 * (j + 1) + k, drift, matters)[0])))
        if res:
            end_to_end[name] = tally(res)
        print(f"done {name} after {time.monotonic() - started:.0f}s", flush=True)
    report = {"data": "SYNTHETIC ONLY; no market data", "draft": S.DRAFT_ID, "seed": BASE_SEED,
              "settings": {k: getattr(S, k) for k in ("HORIZON", "HURDLE_ATR", "ALPHA", "MIN_SESSIONS", "MIN_TRADES",
                                                      "MIN_POSITIVE_YEARS", "TRIM", "TOP_TRADES_REMOVED")},
              "paths": a.paths, "sessions_per_path": len(DAYS) - len(SHORT),
              "decision_rule": {k: tally(v) for k, v in collected.items()}, "end_to_end": end_to_end,
              "seconds": round(time.monotonic() - started, 1)}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(report, indent=1))
    print(f"wrote {a.out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
