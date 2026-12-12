"""QQQ-SUPPORT-BREAK-v3 study code (protocol docs/research/qqq_support_break/PROTOCOL_DRAFT_v0.md).

Versioned copy of the frozen v1/v2-TV module `qqq_support_break.py` (sha 76394cd2…, pinned by SPEC_v2_TV.json),
which stays untouched. Audit fixes land here one per commit; `tests/test_qqq_support_break_v3.py` lists every
function allowed to differ from the frozen module and checks that all others are unchanged.

Level-centred: every approach of QQQ to a known support level from above is one event. Features are measured at the
touch and outcomes afterwards. Every input to a level, a feature or a touch is known at that bar's close.

**Families** (bars, levels):
- **INTRA** (5m, session = date): prior-session low; opening-range low (first 15 minutes, active from 09:45); session
  swing lows (5/5 pivots, active from the bar after the confirming bar p+5; v3 audit item 5, v1/v2-TV allowed a touch
  on the confirming bar itself).
- **SWING** (1h, formations across sessions): prior-ISO-week low; daily swing lows (5/5 on daily bars, active from
  the session after confirmation).
- **POSITION** (1D): weekly swing lows (2/2 on weekly bars, active the week after confirmation); prior-month low.

A level retires once broken. It re-arms for a new touch after a close at or above L + 1 ATR.

**Touch at bar t:** prior close > L + 0.1 ATR and low ≤ L + 0.1 ATR.

**Outcome:**
- **Break:** the first close ≤ L − 0.25 ATR in the 24 bars after t (t+1..t+24), before any close ≥ L + 1 ATR (REJECT);
  otherwise NONE. INTRA windows end at the session close. v3 (audit item 1): the touch bar t is never its own outcome,
  because its close already feeds the features; v1/v2-TV scanned t..t+23.
- **Next support N:** the highest active level of the same family below L − 1 ATR at t; otherwise L − 2 ATR (flagged
  synthetic).
- **Follow-through:** after the break, low ≤ N (REACHED) before a close ≥ L (RECLAIMED), within the horizon. INTRA:
  the rest of the session. SWING: 70 bars. POSITION: 40 bars.
- **Retest:** a high ≥ L − 0.1 ATR within 12 bars after the break.
- **Entries (short):**
  - E1 at the open after the break bar;
  - E2 at the open after the first close < L − 0.1 ATR following the retest;
  - stop L + 0.5 ATR, target N, the same horizon, and phase 1's `simulate` rules and costs.
  - v3 audit item 19: the horizon counts from the signal bar, as the follow-through window counts from the break
    bar, so SWING/POSITION trades and their twins hold at most 70/40 bars from entry (v1/v2-TV: 71/41). INTRA is
    unchanged (the rest of the session).

**Benchmark:** 100 matched random twins per E1 trade.
"""
from __future__ import annotations

import math
import random
from bisect import bisect_left
from collections import defaultdict
from statistics import NormalDist, mean
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from src.research import qqq_indicators_mtf as I
from src.research import qqq_patterns_mtf as Q
from src.research.causal_patterns_v2 import CensusDetector
from src.research.qqq_mtf_data import atr14

STUDY_ID = "QQQ-SUPPORT-BREAK-v3"
FAMILIES = {"INTRA": "5m", "SWING": "1h", "POSITION": "1D"}
TOUCH_ATR, BREAK_ATR, REJECT_ATR, NEXT_MIN_ATR, SYNTH_ATR = 0.10, 0.25, 1.0, 1.0, 2.0
BREAK_BARS, RETEST_BARS = 24, 12
HORIZON = {"INTRA": None, "SWING": 70, "POSITION": 40}
STOP_ATR = 0.5
TWINS = 100
SLIP = 0.01
SCORE_FEATURES = ("WEDGE", "RSI_GE_60", "RVOL_GE_1_5", "VIX_HIGH", "BELOW_EMA200")
SPLIT_DATE = "2026-01-01"          # model fit on touches before, scored on touches from this date
N = NormalDist()


# ------------------------------------------------------------------ levels
def _pivots_low(lows: Sequence[float], k: int) -> List[int]:
    return [i for i in range(k, len(lows) - k) if all(lows[i] < lows[j] for j in range(i - k, i + k + 1) if j != i)]


def level_schedule(fam: str, bars: List[dict], daily: List[dict], weekly: List[dict]) -> List[List[Tuple[str, float]]]:
    """For each bar index, the candidate support levels known at that bar: [(name, price)]."""
    out: List[List[Tuple[str, float]]] = [[] for _ in bars]
    if fam == "INTRA":
        by_sess = defaultdict(list)
        for i, b in enumerate(bars):
            by_sess[b["session"]].append(i)
        sessions = list(by_sess)
        for si, s in enumerate(sessions):
            idx = by_sess[s]
            pdl = min(bars[j]["low"] for j in by_sess[sessions[si - 1]]) if si > 0 else None
            orl = min(bars[j]["low"] for j in idx[:3]) if len(idx) >= 3 else None
            lows = [bars[j]["low"] for j in idx]
            piv = _pivots_low(lows, 5)
            for pos, j in enumerate(idx):
                lv = []
                if pdl is not None:
                    lv.append(("PREV_SESSION_LOW", pdl))
                if orl is not None and pos >= 3:
                    lv.append(("OPENING_RANGE_LOW", orl))
                lv += [("SESSION_SWING_LOW", lows[p]) for p in piv if p + 5 < pos]   # v3 audit item 5
                out[j] = lv
        return out
    if fam == "SWING":
        # prior ISO week low (from daily) and daily swing lows confirmed by the previous session
        dates = [d["date"] for d in daily]
        piv = _pivots_low([d["low"] for d in daily], 5)
        week_low: Dict[tuple, float] = {}
        for d in daily:
            from datetime import date as _d
            y, w, _ = _d.fromisoformat(d["date"]).isocalendar()
            week_low[(y, w)] = min(week_low.get((y, w), 1e18), d["low"])
        weeks = sorted(week_low)
        for i, b in enumerate(bars):
            from datetime import date as _d
            y, w, _ = _d.fromisoformat(b["date"]).isocalendar()
            k = bisect_left(weeks, (y, w))
            lv = [("PREV_WEEK_LOW", week_low[weeks[k - 1]])] if k > 0 else []
            di = bisect_left(dates, b["date"])          # sessions strictly before this bar's date: [0, di)
            lv += [("DAILY_SWING_LOW", daily[p]["low"]) for p in piv if p + 5 < di and di - p <= 60]
            out[i] = lv
        return out
    if fam == "POSITION":
        wdates = [w["date"] for w in weekly]
        piv = _pivots_low([w["low"] for w in weekly], 2)
        month_low: Dict[str, float] = {}
        for d in daily:
            month_low[d["date"][:7]] = min(month_low.get(d["date"][:7], 1e18), d["low"])
        months = sorted(month_low)
        for i, b in enumerate(bars):
            m = bisect_left(months, b["date"][:7])
            lv = [("PREV_MONTH_LOW", month_low[months[m - 1]])] if m > 0 else []
            wi = bisect_left(wdates, b["date"])          # weeks whose last session is before this date
            lv += [("WEEKLY_SWING_LOW", weekly[p]["low"]) for p in piv if p + 2 < wi]
            out[i] = lv
        return out
    raise ValueError(fam)


# ------------------------------------------------------------------ touches and outcomes
def touches(fam: str, bars: List[dict], levels: List[List[Tuple[str, float]]], atr: List[Optional[float]]) -> List[dict]:
    intraday = fam == "INTRA"
    retired, armed_after = set(), {}
    events = []
    for t in range(1, len(bars)):
        a = atr[t - 1]
        if a is None or a <= 0:
            continue
        pc = bars[t - 1]["close"]
        for name, L in levels[t]:
            key = (name, round(L, 4), bars[t]["session"] if intraday else "ALL")
            if key in retired:
                continue
            if pc <= L + TOUCH_ATR * a or bars[t]["low"] > L + TOUCH_ATR * a:
                continue
            if key in armed_after and t <= armed_after[key]:
                continue
            ev = outcome(fam, bars, t, name, L, a, levels, atr)
            events.append(ev)
            if ev["break"] == "BREAK":
                retired.add(key)
            armed_after[key] = ev.get("rearm_index", t + BREAK_BARS)
    return events


def _same_sess(bars, i, j):
    return bars[i]["session"] == bars[j]["session"]


def outcome(fam, bars, t, name, L, a, levels, atr) -> dict:
    intraday = fam == "INTRA"
    lower = sorted({p for n, p in levels[t] if p < L - NEXT_MIN_ATR * a}, reverse=True)
    nxt, synth = (lower[0], False) if lower else (L - SYNTH_ATR * a, True)
    ev = {"family": fam, "level": name, "L": L, "atr": a, "touch_index": t, "date": bars[t]["date"],
          "touch_end_utc": bars[t]["end_utc"], "next_support": nxt, "next_synthetic": synth, "break": "NONE"}
    j_end = min(len(bars) - 1, t + BREAK_BARS)
    for j in range(t + 1, j_end + 1):          # v3 audit item 1: outcome strictly after the touch bar
        if intraday and not _same_sess(bars, t, j):
            break
        c = bars[j]["close"]
        if c <= L - BREAK_ATR * a:
            ev.update(**{"break": "BREAK", "break_index": j, "touch_to_break_bars": j - t,
                         "touch_to_break_minutes": (bars[j]["end_utc"] - bars[t]["end_utc"]) / 60000})
            break
        if c >= L + REJECT_ATR * a:
            ev.update(**{"break": "REJECT", "rearm_index": j})
            break
    if ev["break"] != "BREAK":
        return ev
    b = ev["break_index"]
    last = _horizon_last(fam, bars, b)
    ev["follow"] = "NONE"
    for j in range(b + 1, last + 1):
        if bars[j]["low"] <= nxt:
            ev.update(follow="REACHED", break_to_next_bars=j - b, break_to_next_minutes=(bars[j]["end_utc"] - bars[b]["end_utc"]) / 60000)
            break
        if bars[j]["close"] >= L:
            ev.update(follow="RECLAIMED", break_to_reclaim_bars=j - b)
            break
    r = None
    for j in range(b + 1, min(last, b + RETEST_BARS) + 1):
        if bars[j]["high"] >= L - TOUCH_ATR * a:
            r = j
            break
    ev["retest"] = r is not None
    if r is not None:
        ev["retest_index"] = r
        for k in range(r, min(last, b + RETEST_BARS) + 1):
            if bars[k]["close"] < L - TOUCH_ATR * a:
                ev["e2_signal_index"] = k
                break
    return ev


def _horizon_last(fam, bars, b):
    if fam == "INTRA":
        last = b
        while last + 1 < len(bars) and _same_sess(bars, b, last + 1):
            last += 1
        return last
    return min(len(bars) - 1, b + HORIZON[fam])


def entry_trade(fam, bars, sig: int, L: float, a: float, nxt: float) -> Optional[dict]:
    e = sig + 1
    if e >= len(bars) or (fam == "INTRA" and not _same_sess(bars, sig, e)):
        return None
    stop = L + STOP_ATR * a
    h = _horizon_last(fam, bars, sig) - e + 1          # v3 audit item 19: horizon from the signal bar
    s = Q.simulate(bars, e, -1, stop, nxt, h, fam == "INTRA")
    if s is None:
        return None
    r = stop - s["entry"]
    if r <= 0:
        return None
    return {"entry": s["entry"], "exit": s["exit"], "reason": s["reason"], "r_points": r,
            "net_R": ((s["entry"] - s["exit"]) - 2 * SLIP) / r, "stress_R": ((s["entry"] - s["exit"]) - 6 * SLIP) / r,
            "stop_atr": r / a, "target_atr": (s["entry"] - nxt) / a}


def _group(fam, b):
    return b["session"] if fam == "INTRA" else f"{b['date'][:4]}Q{(int(b['date'][5:7]) - 1) // 3 + 1}"


def twin_pools(fam, bars, atr) -> Dict[str, List[int]]:
    pools: Dict[str, List[int]] = defaultdict(list)
    for i, b in enumerate(bars):
        if i + 1 < len(bars) and atr[i] and (fam != "INTRA" or _same_sess(bars, i, i + 1)):
            pools[_group(fam, b)].append(i)
    return pools


def twins(fam, bars, atr, sig: int, stop_atr: float, target_atr: float, rng: random.Random, pools) -> List[float]:
    pool = pools.get(_group(fam, bars[sig]), [])
    out = []
    for _ in range(TWINS if pool else 0):
        i = rng.choice(pool)
        o = bars[i + 1]["open"]
        st, tg = o + stop_atr * atr[i], o - target_atr * atr[i]
        h = _horizon_last(fam, bars, i) - i            # v3 audit item 19: same horizon as the trades
        s = Q.simulate(bars, i + 1, -1, st, tg, max(1, h), fam == "INTRA")
        if s is None:
            continue
        out.append(((s["entry"] - s["exit"]) - 2 * SLIP) / (st - o))
    return out


# ------------------------------------------------------------------ features
def wedge_armed(bars: List[dict]) -> List[int]:
    """Bar end times at which a RISING_WEDGE was armed (CAUSAL_PATTERNS_V2 on these bars)."""
    det = CensusDetector(tick=0.01)
    for b in bars:
        det.add_bar({k: b[k] for k in ("session", "end_utc", "minute", "open", "high", "low", "close")})
    times = sorted({e.armed_utc for e in det.events if e.pattern == "RISING_WEDGE"} |
                   {f.armed_utc for f in det.armed if f.pattern == "RISING_WEDGE"})
    return times


def vix_state(vix: List[dict], day: str) -> Dict[str, Optional[bool]]:
    """Prior session's VIX close vs its trailing 252-close 70th percentile; VIX up on that day."""
    dates = [v["date"] for v in vix]
    k = bisect_left(dates, day) - 1
    if k < 252:
        return {"VIX_HIGH": None, "VIX_UP": None}
    hist = sorted(v["close"] for v in vix[k - 252:k])
    p70 = hist[int(0.7 * len(hist))]
    return {"VIX_HIGH": vix[k]["close"] > p70, "VIX_UP": vix[k]["close"] > vix[k - 1]["close"]}


def features(fam, bars, ind, wedge_times, t, vix) -> Dict[str, Optional[bool]]:
    c = bars[t]["close"]
    t_end = bars[t]["end_utc"]
    lo = bars[max(0, t - 24)]["end_utc"]
    k = bisect_left(wedge_times, lo)
    f: Dict[str, Optional[bool]] = {"WEDGE": k < len(wedge_times) and wedge_times[k] <= t_end}
    r = ind["rsi"][t]
    f["RSI_GE_60"] = None if r is None else r >= 60
    f["RSI_GE_70"] = None if r is None else r >= 70
    f["BEAR_DIVERGENCE"] = any(ind["div"].get(j) == -1 for j in range(max(0, t - 11), t + 1))
    rv = ind["rvol"][t]
    f["RVOL_GE_1_5"] = None if rv is None else rv >= 1.5
    f["RVOL_GE_2_0"] = None if rv is None else rv >= 2.0
    if fam == "INTRA":
        f["BELOW_VWAP"] = None if ind["vwap"][t] is None else c < ind["vwap"][t]
        f["BELOW_LOWER_BAND"] = None if ind["lower"][t] is None else c < ind["lower"][t]
    f["BELOW_EMA200"] = None if ind["ema200"][t] is None else c < ind["ema200"][t]
    f["BELOW_SMA20"] = None if ind["sma20"][t] is None else c < ind["sma20"][t]
    f.update(vix_state(vix, bars[t]["date"]))
    f["SCORE"] = sum(1 for x in SCORE_FEATURES if f.get(x) is True)
    return f


# ------------------------------------------------------------------ statistics
def two_prop_p(a_hits, a_n, b_hits, b_n) -> Optional[float]:
    if min(a_n, b_n) < 15:
        return None
    p = (a_hits + b_hits) / (a_n + b_n)
    se = math.sqrt(p * (1 - p) * (1 / a_n + 1 / b_n))
    if se == 0:
        return None
    z = (a_hits / a_n - b_hits / b_n) / se
    return 2 * (1 - N.cdf(abs(z)))


def logistic_fit(X: np.ndarray, y: np.ndarray, ridge: float = 1.0, iters: int = 50) -> np.ndarray:
    Xb = np.c_[np.ones(len(X)), X]
    w = np.zeros(Xb.shape[1])
    lam = np.r_[0.0, np.full(X.shape[1], ridge)]
    for _ in range(iters):
        p = 1 / (1 + np.exp(-Xb @ w))
        g = Xb.T @ (p - y) + lam * w
        H = Xb.T @ (Xb * (p * (1 - p))[:, None]) + np.diag(lam)
        step = np.linalg.solve(H, g)
        w -= step
        if np.abs(step).max() < 1e-8:
            break
    return w


def predict(w: np.ndarray, X: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-(np.c_[np.ones(len(X)), X] @ w)))


def auc(y: np.ndarray, s: np.ndarray) -> Optional[float]:
    pos, neg = s[y == 1], s[y == 0]
    if not len(pos) or not len(neg):
        return None
    order = np.argsort(np.r_[pos, neg], kind="mergesort")
    ranks = np.empty(len(order)); ranks[order] = np.arange(1, len(order) + 1)
    allv = np.r_[pos, neg]
    for v in np.unique(allv):                      # average ranks for ties
        m = allv == v
        ranks[m] = ranks[m].mean()
    return float((ranks[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def holm(p: Dict[str, float]) -> Dict[str, float]:
    return Q.holm(p)
