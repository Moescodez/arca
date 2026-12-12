"""QQQ-LEVEL-ATLAS-v1 stage 2: lifecycle comparisons (descriptive; no trading rule). Pinned by AMENDMENT-4 before it runs.

Inputs are the stage 1 levels (level_atlas_v2, DEFINITIONS_v2) and their lifecycles on 5m bars (`level_atlas_v2.lifecycle`).
Everything here is a pure function of those inputs; the run script loads data, writes counts first, then comparisons.

Comparisons (PROTOCOL_DRAFT_v0 §2):
1. **Volume needed to break.** Primary unit: every higher-timeframe bar that touches an ACTIVE level (bar range overlaps the
   zone, or the bar breaks it), labelled BREAK or HELD. Volume is the same-time-of-day ratio on that timeframe
   (`htf_rvol`: bar volume / mean of the same bar slot over the prior 20 slots). Also on 5m: the approach entry bar's
   same-time ratio and the mean over it and the 3 bars before, BROKE against REJECTED approaches.
2. **Indicator fingerprints** at the 5m approach entry, expressed in the break direction of the level's role at that time
   (resistance: up; support: down): RSI(14) in the break direction (support uses 100 - RSI), close beyond session VWAP,
   EMA200 and SMA20 in the break direction. Break rate by strength (timeframe, rejection count, age tercile).
3. **Retest timing:** share of breaks retested, minutes to retest, hold rate, by break-bar volume tercile.
4. **Run to the next level:** reach rate and time (lifecycle definition), retest-and-hold against the rest, and a
   first-passage comparison against random starts: from the break bar's close, does price reach the next level before the
   break-back price (far edge - 0.25 ATR), against random 5m starts with the same two distances and the same horizon.
5. **Speed:** breaks with break-bar volume ratio at or above the median against below: retest and reach shares.

Statistics: medians with level-clustered bootstrap CIs, Mann-Whitney U and Fisher exact p-values only when both groups
have at least MIN_N, Wilson intervals for shares, Holm across every p-value reported. Touches and approaches of one level
are not independent; the cluster bootstrap resamples levels, but the p-values do not, which the report states.
"""
from __future__ import annotations

import math
import random
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence, Tuple

from src.research import level_atlas_v2 as A

MIN_N = 5
LOOKBACK = 20
BOOT = 2000
BASELINE_DRAWS = 200
SEED = 20261130


# ------------------------------------------------------------------ volume
def htf_rvol(bars: List[dict], slot_of, lookback: int = LOOKBACK) -> List[Optional[float]]:
    """Volume / mean volume of the same slot (slot_of(bar)) over the previous `lookback` bars of that slot."""
    hist: Dict[object, List[float]] = {}
    out: List[Optional[float]] = []
    for b in bars:
        h = hist.setdefault(slot_of(b), [])
        prev = h[-lookback:]
        out.append(b["volume"] / (sum(prev) / len(prev)) if len(prev) == lookback and sum(prev) > 0 else None)
        h.append(b["volume"])
    return out


def et_slot(tz):
    """Slot = ET start time of day (4h: 09:30 or 13:30). Weekly bars all share one slot."""
    return lambda b: datetime.fromtimestamp(b["start_utc"] / 1000, timezone.utc).astimezone(tz).strftime("%H:%M")


def touch_bars(z: A.Zone, bars: List[dict]) -> List[dict]:
    """HTF bars while the level is ACTIVE (after its activation bar, up to retirement) that touch it or break it.
    Each is labelled BREAK (a recorded break of this level) or HELD, with the role the level had going into the bar."""
    brk_idx = {x["index"]: x for x in z.breaks}
    out = []
    for i, b in enumerate(bars):
        if z.active_from_utc is None or b["end_utc"] <= z.active_from_utc:
            continue
        if z.retired_utc is not None and b["end_utc"] > z.retired_utc:
            break
        overlap = b["low"] <= z.top and b["high"] >= z.bottom
        if not overlap and i not in brk_idx:
            continue
        role = A.role_at(z, b["end_utc"] - 1)
        out.append({"index": i, "outcome": "BREAK" if i in brk_idx else "HELD", "role": role, "end_utc": b["end_utc"]})
    return out


# ------------------------------------------------------------------ fingerprints
def direction(role: str) -> int:
    """Break direction of a level with this role: resistance breaks up (+1), support breaks down (-1)."""
    return 1 if role == "RESISTANCE" else -1


def fingerprint(t: int, d: int, bars5: List[dict], ind: Dict[str, list], rvol5: List[Optional[float]]) -> Dict[str, object]:
    c = bars5[t]["close"]

    def beyond(ref):
        return None if ref is None else (c > ref if d == 1 else c < ref)
    r = ind["rsi"][t]
    win = [rvol5[k] for k in range(max(0, t - 3), t + 1)]
    return {"rvol_entry": rvol5[t],
            "rvol_4bar": None if any(v is None for v in win) or len(win) < 4 else sum(win) / 4,
            "rsi_break_dir": None if r is None else (r if d == 1 else 100 - r),
            "vwap_beyond": beyond(ind["vwap"][t]), "ema200_beyond": beyond(ind["ema200"][t]), "sma20_beyond": beyond(ind["sma20"][t])}


# ------------------------------------------------------------------ first passage
def first_passage(bars5: List[dict], j0: int, d: int, target: float, stop: float, horizon: Optional[int] = None) -> str:
    """From 5m bar j0 on, 'REACH' if price touches target (in direction d) before stop, 'STOP' if the reverse, 'NEITHER'
    if neither within the horizon. A bar touching both counts as STOP (conservative)."""
    end = len(bars5) if horizon is None else min(len(bars5), j0 + horizon)
    for j in range(j0, end):
        b = bars5[j]
        hit_t = b["high"] >= target if d == 1 else b["low"] <= target
        hit_s = b["low"] <= stop if d == 1 else b["high"] >= stop
        if hit_s:
            return "STOP"
        if hit_t:
            return "REACH"
    return "NEITHER"


def baseline_reach(bars5: List[dict], d: int, up: float, dn: float, horizon: int, rng: random.Random,
                   draws: int = BASELINE_DRAWS) -> Optional[float]:
    """Share of random 5m starts (close of a random bar with at least `horizon` bars after it) that reach start + d*up
    before start - d*dn within `horizon` bars."""
    last = len(bars5) - 1 - horizon
    if last < 1:
        return None
    hits = 0
    for _ in range(draws):
        s = rng.randint(0, last)
        p = bars5[s]["close"]
        hits += first_passage(bars5, s + 1, d, p + d * up, p - d * dn, horizon) == "REACH"
    return hits / draws


def poisson_binomial_p(observed: int, probs: Sequence[float], rng: random.Random, sims: int = 20000) -> float:
    """Two-sided Monte Carlo p-value of `observed` successes under independent Bernoulli(probs)."""
    mu = sum(probs)
    dev = abs(observed - mu)
    extreme = 0
    for _ in range(sims):
        k = sum(1 for p in probs if rng.random() < p)
        extreme += abs(k - mu) >= dev - 1e-12
    return (extreme + 1) / (sims + 1)


# ------------------------------------------------------------------ statistics
def wilson(k: int, n: int, z: float = 1.959964) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    if n == 0:
        return None, None, None
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return p, max(0.0, c - h), min(1.0, c + h)


def median(v: Sequence[float]) -> Optional[float]:
    s = sorted(v)
    n = len(s)
    if not n:
        return None
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def quantiles(v: Sequence[float], ps=(0.1, 0.25, 0.5, 0.75, 0.9)) -> Dict[str, Optional[float]]:
    s = sorted(v)
    return {f"q{int(p * 100)}": (s[min(len(s) - 1, int(p * len(s)))] if s else None) for p in ps}


def cluster_boot_median_diff(rows: List[Tuple[str, bool, float]], rng: random.Random, n: int = BOOT):
    """rows = (cluster, in_group_a, value). Median(a) - median(b) with a 95% bootstrap CI resampling clusters."""
    a = [v for _, g, v in rows if g]
    b = [v for _, g, v in rows if not g]
    if len(a) < MIN_N or len(b) < MIN_N:
        return {"diff": None, "lo": None, "hi": None}
    by: Dict[str, List[Tuple[bool, float]]] = {}
    for c, g, v in rows:
        by.setdefault(c, []).append((g, v))
    keys = sorted(by)
    diffs = []
    for _ in range(n):
        pick = [by[keys[rng.randrange(len(keys))]] for _ in keys]
        aa = [v for grp in pick for g, v in grp if g]
        bb = [v for grp in pick for g, v in grp if not g]
        if aa and bb:
            diffs.append(median(aa) - median(bb))
    diffs.sort()
    lo = diffs[int(0.025 * len(diffs))] if diffs else None
    hi = diffs[min(len(diffs) - 1, int(0.975 * len(diffs)))] if diffs else None
    return {"diff": median(a) - median(b), "lo": lo, "hi": hi}


def mwu_p(a: Sequence[float], b: Sequence[float]) -> Optional[float]:
    if len(a) < MIN_N or len(b) < MIN_N:
        return None
    from scipy.stats import mannwhitneyu
    return float(mannwhitneyu(a, b, alternative="two-sided").pvalue)


def fisher_p(a_true: int, a_n: int, b_true: int, b_n: int) -> Optional[float]:
    if a_n < MIN_N or b_n < MIN_N:
        return None
    from scipy.stats import fisher_exact
    return float(fisher_exact([[a_true, a_n - a_true], [b_true, b_n - b_true]]).pvalue)


def holm(p: Dict[str, Optional[float]]) -> Dict[str, Optional[float]]:
    items = sorted(((k, v) for k, v in p.items() if v is not None), key=lambda kv: kv[1])
    m, out, running = len(items), {k: None for k in p}, 0.0
    for i, (k, v) in enumerate(items):
        running = max(running, min(1.0, (m - i) * v))
        out[k] = running
    return out


def tercile_edges(v: Sequence[float]) -> Tuple[float, float]:
    s = sorted(v)
    return s[len(s) // 3], s[2 * len(s) // 3]


def tercile(x: float, edges: Tuple[float, float]) -> str:
    return "low" if x < edges[0] else "mid" if x < edges[1] else "high"
