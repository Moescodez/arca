"""QQQ-PATTERNS-MTF-v1 study code (protocol docs/research/qqq_patterns_mtf/PROTOCOL_DRAFT_v1.md).

**Detection.** CAUSAL_PATTERNS_V2 runs unchanged on each timeframe's bars.
- On 5m, 15m and 1h, the session label is the date. That is exactly V2's intraday behaviour.
- On 4h, 1D and 1W, the session label is "ALL", so formations may span sessions. This is the "V2_MTF" variant, and its
  geometry and parameters are V2's.
- Level breaks, and the sweep and retest events they produce, are not chart patterns and are dropped.

**Entry.** At the open of the bar after the CONFIRMED bar, in the confirmed direction.
- The stop is the event's invalidation and the target the event's measured target.
- R is |entry − stop|, floored at 0.25 × ATR14 at confirmation (gates v3 G2).
- An entry that opens through its stop or target is recorded as ENTRY_GAPPED and excluded from the trade statistics,
  with its count reported.

**Exit.** The first of stop, target and time.
- The horizon is 24 bars, or 6 for flags and pennants.
- On 5m, 15m and 1h, the trade also ends at the session close.
- A bar touching both the stop and the target counts as a stop.
- A stop fill is the worse of the stop and that bar's open; a target fill is the target.
- A time exit fills at the close of the last bar.

**Costs.** Slippage of $0.01 a share on each side (base) or $0.03 (stress), with no commission. Net R = (exit − entry)
× direction / R − 2 × slip / R.

**Benchmark: matched random twins.**
- For each event, TWINS random bars come from the same session (5m, 15m, 1h) or the same calendar quarter (4h, 1D, 1W).
- Each twin has the same direction, the same stop and target distances in ATR units, and the same exit rules.
- excess = event net R − mean twin net R.
- The test is one-sided, on the excess averaged per date, with a t statistic over dates (dates cluster the events).
- Hit rate is target-first, compared the same way.
"""
from __future__ import annotations

import math
import random
from collections import defaultdict
from statistics import NormalDist, mean, stdev
from typing import Dict, List, Optional, Sequence

import numpy as np

from src.research.causal_patterns_v2 import CensusDetector
from src.research.qqq_mtf_data import INTRADAY, atr14

STUDY_ID = "QQQ-PATTERNS-MTF-v1"
TICK = 0.01
SLIP = {"base": 0.01, "stress": 0.03}
R_FLOOR_ATR = 0.25
HORIZON = 24
FLAG_HORIZON = 6
TWINS = 200
MIN_EVENTS = 30
LEVEL_EVENTS = {"LEVEL_BREAK", "SWEEP_REVERSAL", "BREAKOUT_RETEST"}
WINDOWS = {"3y_available": "2024-11-04", "2y": "2024-11-27", "12m": "2025-11-27", "6m": "2026-05-27"}
WINDOW_END = "2026-11-26"
PRIMARY_WINDOW = "2y"
N = NormalDist()


def detect(bars: List[dict]) -> Dict:
    """Run V2 on the bars. Returns ALL armed counts (census) and CONFIRMED events mapped to bar indices."""
    det = CensusDetector(tick=TICK)
    end_index = {}
    for i, b in enumerate(bars):
        det.add_bar({k: b[k] for k in ("session", "end_utc", "minute", "open", "high", "low", "close")})
        end_index[b["end_utc"]] = i
    events = []
    for e in det.events:
        if e.pattern in LEVEL_EVENTS or e.state != "CONFIRMED":
            continue
        i = end_index.get(e.resolved_utc)
        if i is None:
            continue
        events.append({"pattern": e.pattern, "direction": e.direction, "confirm_index": i, "date": bars[i]["date"],
                       "stop": e.invalidation, "target": e.target, "breakout": e.breakout})
    states = defaultdict(lambda: defaultdict(int))
    for e in det.events:
        if e.pattern not in LEVEL_EVENTS:
            states[e.pattern][e.state] += 1
    return {"events": events, "armed_by": {k: v for k, v in det.armed_by.items() if k != "LEVEL_BREAK"},
            "states": {k: dict(v) for k, v in states.items()}}


def _last_index(bars: List[dict], e: int, horizon: int, intraday: bool) -> int:
    last = min(len(bars) - 1, e + horizon - 1)
    if intraday:
        s = bars[e]["session"]
        while last > e and bars[last]["session"] != s:
            last -= 1
    return last


def simulate(bars: List[dict], e: int, d: int, stop: float, target: float, horizon: int, intraday: bool) -> Optional[Dict]:
    """One trade entered at bars[e].open. Returns None when the entry opens through its stop or target."""
    o = bars[e]["open"]
    if d * (o - stop) <= 0 or d * (target - o) <= 0:
        return None
    last = _last_index(bars, e, horizon, intraday)
    for j in range(e, last + 1):
        b = bars[j]
        hit_stop = b["low"] <= stop if d == 1 else b["high"] >= stop
        hit_tgt = b["high"] >= target if d == 1 else b["low"] <= target
        if hit_stop:
            px = min(stop, b["open"]) if d == 1 else max(stop, b["open"])
            return {"exit": px, "reason": "STOP", "exit_index": j, "entry": o}
        if hit_tgt:
            return {"exit": target, "reason": "TARGET", "exit_index": j, "entry": o}
    return {"exit": bars[last]["close"], "reason": "TIME", "exit_index": last, "entry": o}


def trade_r(sim: Dict, d: int, r_points: float, slip: float) -> float:
    return (sim["exit"] - sim["entry"]) * d / r_points - 2 * slip / r_points


def measure(bars: List[dict], events: List[dict], tf: str, seed: int = 20261128) -> List[Dict]:
    intraday = tf in INTRADAY
    atr = atr14(bars)
    rng = random.Random(seed)
    by_group = defaultdict(list)
    for i, b in enumerate(bars):
        by_group[_group(b, intraday)].append(i)
    out = []
    for ev in events:
        c, d = ev["confirm_index"], ev["direction"]
        e = c + 1
        if e >= len(bars) or atr[c] is None or (intraday and bars[e]["session"] != bars[c]["session"]):
            out.append({**ev, "status": "NO_NEXT_BAR"})
            continue
        horizon = FLAG_HORIZON if ev["pattern"].endswith(("FLAG", "PENNANT")) else HORIZON
        sim = simulate(bars, e, d, ev["stop"], ev["target"], horizon, intraday)
        if sim is None:
            out.append({**ev, "status": "ENTRY_GAPPED"})
            continue
        r_pts = max(abs(sim["entry"] - ev["stop"]), R_FLOOR_ATR * atr[c])
        stop_atr, tgt_atr = abs(sim["entry"] - ev["stop"]) / atr[c], abs(ev["target"] - sim["entry"]) / atr[c]
        rec = {**ev, "status": "TRADE", "tf": tf, "entry": sim["entry"], "exit": sim["exit"], "reason": sim["reason"],
               "r_points": r_pts, "atr": atr[c], "stop_atr": stop_atr, "target_atr": tgt_atr,
               "net_R": trade_r(sim, d, r_pts, SLIP["base"]), "stress_R": trade_r(sim, d, r_pts, SLIP["stress"]),
               "target_first": sim["reason"] == "TARGET"}
        for k in (1, 3, 10):
            j = c + k
            ok = j < len(bars) and (not intraday or bars[j]["session"] == bars[c]["session"])
            rec[f"fwd_{k}_atr"] = (bars[j]["close"] - bars[c]["close"]) * d / atr[c] if ok else None
        # matched random twins
        pool = [i for i in by_group[_group(bars[c], intraday)] if i + 1 < len(bars) and atr[i] is not None
                and (not intraday or bars[i + 1]["session"] == bars[i]["session"])]
        tw_r, tw_hit = [], []
        for _ in range(TWINS if pool else 0):
            i = rng.choice(pool)
            o = bars[i + 1]["open"]
            st, tg = o - d * stop_atr * atr[i], o + d * tgt_atr * atr[i]
            s2 = simulate(bars, i + 1, d, st, tg, horizon, intraday)
            if s2 is None:
                continue
            rp = max(abs(o - st), R_FLOOR_ATR * atr[i])
            tw_r.append(trade_r(s2, d, rp, SLIP["base"]))
            tw_hit.append(s2["reason"] == "TARGET")
        rec["twin_n"] = len(tw_r)
        rec["twin_mean_R"] = mean(tw_r) if tw_r else None
        rec["twin_hit_rate"] = mean(tw_hit) if tw_hit else None
        out.append(rec)
    return out


def _group(b: dict, intraday: bool) -> str:
    if intraday:
        return b["session"]
    y, m = b["date"][:4], int(b["date"][5:7])
    return f"{y}Q{(m - 1) // 3 + 1}"


def _date_t(values_by_date: Dict[str, List[float]]):
    per = [mean(v) for v in values_by_date.values() if v]
    if len(per) < 3 or stdev(per) == 0:
        return None, None
    t = mean(per) / (stdev(per) / math.sqrt(len(per)))
    return t, 1 - N.cdf(t)


def cell_stats(trades: List[Dict]) -> Dict:
    t = [x for x in trades if x["status"] == "TRADE" and x["twin_mean_R"] is not None]
    n = len(t)
    out = {"events": n}
    if n == 0:
        return out
    ex_r, ex_hit = defaultdict(list), defaultdict(list)
    for x in t:
        ex_r[x["date"]].append(x["net_R"] - x["twin_mean_R"])
        ex_hit[x["date"]].append(float(x["target_first"]) - x["twin_hit_rate"])
    tr, pr = _date_t(ex_r)
    th, ph = _date_t(ex_hit)
    hit = mean(float(x["target_first"]) for x in t)
    se = math.sqrt(hit * (1 - hit) / n) if n else None
    out.update({
        "target_first_rate": hit, "target_first_ci95": [max(0, hit - 1.96 * se), min(1, hit + 1.96 * se)] if se is not None else None,
        "twin_target_first_rate": mean(x["twin_hit_rate"] for x in t),
        "mean_net_R": mean(x["net_R"] for x in t), "mean_stress_R": mean(x["stress_R"] for x in t),
        "twin_mean_net_R": mean(x["twin_mean_R"] for x in t),
        "excess_net_R": mean(x["net_R"] - x["twin_mean_R"] for x in t), "excess_t_dates": tr, "p_excess_net_R": pr,
        "excess_hit": mean(float(x["target_first"]) - x["twin_hit_rate"] for x in t), "excess_hit_t_dates": th, "p_excess_hit": ph,
        "dates": len(ex_r), "long": sum(1 for x in t if x["direction"] == 1), "short": sum(1 for x in t if x["direction"] == -1),
        "exits": {k: sum(1 for x in t if x["reason"] == k) for k in ("TARGET", "STOP", "TIME")},
        **{f"fwd_{k}_atr_mean": (mean(v) if (v := [x[f"fwd_{k}_atr"] for x in t if x[f"fwd_{k}_atr"] is not None]) else None)
           for k in (1, 3, 10)},
    })
    return out


def holm(p: Dict[str, float]) -> Dict[str, float]:
    items = sorted(p.items(), key=lambda kv: kv[1])
    m, run, out = len(items), 0.0, {}
    for i, (k, v) in enumerate(items):
        run = max(run, min(1.0, (m - i) * v))
        out[k] = run
    return out


def verdict(s: Dict, adj_r: Optional[float], adj_hit: Optional[float], alpha: float = 0.05) -> str:
    if s["events"] < MIN_EVENTS:
        return "INSUFFICIENT_SAMPLE"
    r_ok = adj_r is not None and adj_r < alpha and s["excess_net_R"] > 0
    h_ok = adj_hit is not None and adj_hit < alpha and s["excess_hit"] > 0
    if r_ok and s["mean_net_R"] > 0:
        return "CANDIDATE"
    if h_ok:
        return "ACCURACY_ONLY"
    return "NO_INFORMATION"
