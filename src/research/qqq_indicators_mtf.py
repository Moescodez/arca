"""QQQ-INDICATORS-MTF-v1 (phase 2) study code. Protocol: docs/research/qqq_indicators_mtf/PROTOCOL_DRAFT_v0.md.

**Indicators**, computed on each timeframe's bars as TradingView does on that chart:
- **VWAP:** session-anchored on hlc3 × volume. The ±1σ bands use the volume-weighted standard deviation of hlc3 around
  VWAP. Intraday timeframes only.
- **SMA(20) and EMA(200):** of close. The EMA uses alpha 2/(n+1) and is seeded with the SMA of its first n closes.
- **RSI(14):** Wilder (RMA), seeded with simple means, as Pine's ta.rma does.
- **Regular RSI divergence:** follows TradingView's standard script `STD;Divergence%1Indicator` v37.
  - Pivots use 5 bars left and 5 right on RSI.
  - On bar t, a pivot found at t−5 is compared with the previous pivot, which must lie 5..60 bars back (counted from
    t−1).
  - Bullish: price low lower and RSI higher. Bearish: price high higher and RSI lower.
  - The signal is on bar t (causal).
- **RVOL:** volume ÷ mean volume of the previous 20 bars.

**Signals** (part B) come at bar t's close, with entry at the open of t+1. For intraday timeframes, t+1 must be in the
same session, and a VWAP cross needs t−1 in the same session. Exit uses a fixed bracket: stop 1 × ATR14(t), target
2 × ATR14(t), 24 bars, and the session close on intraday timeframes. One position per rule and side at a time; skipped
signals are counted.

**Benchmark:** matched random twins, vectorized. The rules match phase 1's `simulate`, and a test checks they are
equal.
"""
from __future__ import annotations

import math
from collections import defaultdict
from statistics import mean
from typing import Dict, List, Optional, Sequence

import numpy as np

from src.research.qqq_mtf_data import INTRADAY, atr14

STUDY_ID = "QQQ-INDICATORS-MTF-v1"
STOP_ATR, TARGET_ATR, HORIZON = 1.0, 2.0, 24
TWINS = 200
SLIP = {"base": 0.01, "stress": 0.03}
RULES = ("VWAP_CROSS", "VWAP_BAND_BREAKOUT", "VWAP_BAND_REENTRY", "SMA20_CROSS", "EMA200_CROSS", "RSI_DIVERGENCE", "VOLUME_SPIKE")
VWAP_RULES = {"VWAP_CROSS", "VWAP_BAND_BREAKOUT", "VWAP_BAND_REENTRY"}
LB_L = LB_R = 5
RANGE_LO, RANGE_HI = 5, 60


# ------------------------------------------------------------------ indicators
def sma(x: Sequence[float], n: int) -> List[Optional[float]]:
    out, s = [], 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        out.append(s / n if i >= n - 1 else None)
    return out


def ema(x: Sequence[float], n: int) -> List[Optional[float]]:
    out, e, a = [], None, 2.0 / (n + 1)
    for i, v in enumerate(x):
        if i < n - 1:
            out.append(None)
            continue
        e = sum(x[:n]) / n if e is None else a * v + (1 - a) * e
        out.append(e)
    return out


def rsi(x: Sequence[float], n: int = 14) -> List[Optional[float]]:
    out: List[Optional[float]] = [None]
    up = dn = None
    gains, losses = [], []
    for i in range(1, len(x)):
        ch = x[i] - x[i - 1]
        g, l = max(ch, 0.0), max(-ch, 0.0)
        if up is None:
            gains.append(g); losses.append(l)
            if len(gains) == n:
                up, dn = sum(gains) / n, sum(losses) / n
            else:
                out.append(None)
                continue
        else:
            up, dn = (up * (n - 1) + g) / n, (dn * (n - 1) + l) / n
        out.append(100.0 if dn == 0 else 100 - 100 / (1 + up / dn))
    return out


def vwap_bands(bars: List[dict]):
    vw, upper, lower = [], [], []
    sess, pv = None, None
    for b in bars:
        if b["session"] != sess:
            sess, pv, v, pv2 = b["session"], 0.0, 0.0, 0.0
        tp = (b["high"] + b["low"] + b["close"]) / 3
        pv += tp * b["volume"]; v += b["volume"]; pv2 += tp * tp * b["volume"]
        if v > 0:
            m = pv / v
            sd = math.sqrt(max(pv2 / v - m * m, 0.0))
            vw.append(m); upper.append(m + sd); lower.append(m - sd)
        else:
            vw.append(None); upper.append(None); lower.append(None)
    return vw, upper, lower


def _pivot(osc, c, low):
    """Pine-style pivot at index c: strictly lower (low=True) or higher than 5 bars on each side."""
    if c - LB_L < 0 or c + LB_R >= len(osc) or osc[c] is None:
        return False
    win = osc[c - LB_L:c] + osc[c + 1:c + LB_R + 1]
    if any(w is None for w in win):
        return False
    return all(osc[c] < w for w in win) if low else all(osc[c] > w for w in win)


def divergences(bars: List[dict], osc: List[Optional[float]]) -> Dict[int, int]:
    """{signal bar t: +1 bullish / -1 bearish} following TradingView's standard RSI divergence logic."""
    out = {}
    prev = {True: None, False: None}       # last pivot index for lows / highs, found at bar index (pivot + LB_R)
    for t in range(len(bars)):
        c = t - LB_R
        for low in (True, False):
            if c < 0 or not _pivot(osc, c, low):
                continue
            p = prev[low]
            if p is not None:
                found_at = p + LB_R
                since = (t - 1) - found_at
                if RANGE_LO <= since <= RANGE_HI:
                    if low and osc[c] > osc[p] and bars[c]["low"] < bars[p]["low"]:
                        out[t] = 1
                    if not low and osc[c] < osc[p] and bars[c]["high"] > bars[p]["high"]:
                        out[t] = -1
            prev[low] = c
    return out


def indicators(bars: List[dict]) -> Dict[str, list]:
    close = [b["close"] for b in bars]
    vol = [b["volume"] for b in bars]
    vw, up, lo = vwap_bands(bars)
    rv = [None] * len(bars)
    for i in range(20, len(bars)):
        m = sum(vol[i - 20:i]) / 20
        rv[i] = vol[i] / m if m > 0 else None
    o = rsi(close)
    return {"vwap": vw, "upper": up, "lower": lo, "sma20": sma(close, 20), "ema200": ema(close, 200), "rsi": o,
            "div": divergences(bars, o), "rvol": rv, "atr": atr14(bars)}


# ------------------------------------------------------------------ signals
def _cross(c0, c1, i0, i1, up):
    if None in (c0, c1, i0, i1):
        return False
    return (c0 <= i0 and c1 > i1) if up else (c0 >= i0 and c1 < i1)


def signals(bars: List[dict], ind: Dict[str, list], tf: str) -> Dict[tuple, List[int]]:
    """{(rule, side): [signal bar indices]}"""
    intraday = tf in INTRADAY
    out = defaultdict(list)
    for t in range(1, len(bars)):
        p, b = bars[t - 1], bars[t]
        same = p["session"] == b["session"]
        c0, c1 = p["close"], b["close"]
        if intraday and same:
            for d in (1, -1):
                if _cross(c0, c1, ind["vwap"][t - 1], ind["vwap"][t], d == 1):
                    out[("VWAP_CROSS", d)].append(t)
            if _cross(c0, c1, ind["upper"][t - 1], ind["upper"][t], True):
                out[("VWAP_BAND_BREAKOUT", 1)].append(t)
            if _cross(c0, c1, ind["lower"][t - 1], ind["lower"][t], False):
                out[("VWAP_BAND_BREAKOUT", -1)].append(t)
            lo0, lo1, up0, up1 = ind["lower"][t - 1], ind["lower"][t], ind["upper"][t - 1], ind["upper"][t]
            if None not in (lo0, lo1) and c0 < lo0 and c1 >= lo1:
                out[("VWAP_BAND_REENTRY", 1)].append(t)
            if None not in (up0, up1) and c0 > up0 and c1 <= up1:
                out[("VWAP_BAND_REENTRY", -1)].append(t)
        for name, key in (("SMA20_CROSS", "sma20"), ("EMA200_CROSS", "ema200")):
            for d in (1, -1):
                if _cross(c0, c1, ind[key][t - 1], ind[key][t], d == 1):
                    out[(name, d)].append(t)
        if t in ind["div"]:
            out[("RSI_DIVERGENCE", ind["div"][t])].append(t)
        rv = ind["rvol"][t]
        if rv is not None and rv >= 2.0 and b["close"] != b["open"]:
            out[("VOLUME_SPIKE", 1 if b["close"] > b["open"] else -1)].append(t)
    return out


# ------------------------------------------------------------------ vectorized bracket simulation
def last_index(sess_id: np.ndarray, n: int, e: np.ndarray, intraday: bool) -> np.ndarray:
    last = np.minimum(e + HORIZON - 1, n - 1)
    if intraday:
        # last bar of e's session
        ends = np.r_[np.nonzero(np.diff(sess_id))[0], n - 1]
        sess_end = ends[np.searchsorted(ends, e)]
        last = np.minimum(last, sess_end)
    return last


def simulate_batch(O, H, L, C, e, d, stop, tgt, last):
    """Vectorized phase-1 exit rules. Returns (exit price, reason code 0 time / 1 stop / 2 target)."""
    n = len(e)
    done = np.zeros(n, bool)
    px = np.full(n, np.nan)
    why = np.zeros(n, np.int8)
    for j in range(HORIZON):
        idx = e + j
        act = (~done) & (idx <= last)
        if not act.any():
            break
        ii = idx[act]
        dd, st, tg = d[act], stop[act], tgt[act]
        hs = np.where(dd == 1, L[ii] <= st, H[ii] >= st)
        ht = np.where(dd == 1, H[ii] >= tg, L[ii] <= tg)
        spx = np.where(dd == 1, np.minimum(st, O[ii]), np.maximum(st, O[ii]))
        a_idx = np.nonzero(act)[0]
        s_rows, t_rows = a_idx[hs], a_idx[~hs & ht]
        px[s_rows], why[s_rows] = spx[hs], 1
        px[t_rows], why[t_rows] = tg[~hs & ht], 2
        done[s_rows] = True
        done[t_rows] = True
    rem = ~done
    px[rem] = C[last[rem]]
    return px, why


class Series:
    def __init__(self, bars: List[dict], tf: str):
        self.bars, self.tf, self.intraday = bars, tf, tf in INTRADAY
        self.O = np.array([b["open"] for b in bars]); self.H = np.array([b["high"] for b in bars])
        self.L = np.array([b["low"] for b in bars]); self.C = np.array([b["close"] for b in bars])
        labels = [b["session"] if self.intraday else b["date"] for b in bars]
        _, self.sess = np.unique(np.array(labels), return_inverse=True)
        if self.intraday:   # keep session order monotone for diff-based ends
            m, k, prev = [], -1, None
            for lab in labels:
                if lab != prev:
                    k += 1; prev = lab
                m.append(k)
            self.sess = np.array(m)
        g = [b["session"] if self.intraday else f"{b['date'][:4]}Q{(int(b['date'][5:7]) - 1) // 3 + 1}" for b in bars]
        self.group = g
        self.group_index = defaultdict(list)
        for i, k in enumerate(g):
            self.group_index[k].append(i)
        self.atr = np.array([a if a is not None else np.nan for a in atr14(bars)])

    def bracket(self, sig: np.ndarray, d: np.ndarray):
        e = sig + 1
        ok = e < len(self.bars)
        if self.intraday:
            ok &= np.r_[self.sess[1:] == self.sess[:-1], False][np.minimum(sig, len(self.bars) - 1)]
        ok &= ~np.isnan(self.atr[np.minimum(sig, len(self.bars) - 1)])
        sig, d, e = sig[ok], d[ok], e[ok]
        a = self.atr[sig]
        ent = self.O[e]
        stop, tgt = ent - d * STOP_ATR * a, ent + d * TARGET_ATR * a
        last = last_index(self.sess, len(self.bars), e, self.intraday)
        px, why = simulate_batch(self.O, self.H, self.L, self.C, e, d, stop, tgt, last)
        r = STOP_ATR * a
        net = ((px - ent) * d - 2 * SLIP["base"]) / r
        stress = ((px - ent) * d - 2 * SLIP["stress"]) / r
        return {"sig": sig, "e": e, "d": d, "entry": ent, "exit": px, "why": why, "net": net, "stress": stress,
                "last_exit": np.where(why > 0, 0, 0) + last, "atr": a}


def run_rule(S: Series, sig_idx: List[int], d: int, seed: int) -> List[dict]:
    """Trades for one rule and side (one position at a time), each with TWINS matched random twins."""
    if not sig_idx:
        return []
    res = S.bracket(np.array(sig_idx), np.full(len(sig_idx), d))
    # exit index for overlap: first bar where stop/target hit, else last; recompute cheaply
    trades, busy_until = [], -1
    rng = np.random.default_rng(seed)
    pools: Dict[str, np.ndarray] = {}
    valid = ~np.isnan(S.atr)
    for k in range(len(res["sig"])):
        s, e = int(res["sig"][k]), int(res["e"][k])
        if e <= busy_until:
            trades.append({"status": "SKIPPED_OVERLAP", "confirm_index": s})
            continue
        ex_i = _exit_index(S, e, d, float(res["entry"][k] - d * STOP_ATR * res["atr"][k]), float(res["entry"][k] + d * TARGET_ATR * res["atr"][k]))
        busy_until = ex_i
        gkey = S.group[s]
        if gkey not in pools:
            cand = np.array(S.group_index[gkey])
            cand = cand[(cand + 1 < len(S.bars))]
            if S.intraday:
                cand = cand[S.sess[np.minimum(cand + 1, len(S.bars) - 1)] == S.sess[cand]]
            pools[gkey] = cand[valid[cand]]
        pool = pools[gkey]
        tw = S.bracket(rng.choice(pool, TWINS), np.full(TWINS, d)) if len(pool) else None
        b = S.bars[s]
        fwd = {}
        for h in (1, 3, 10):
            j = s + h
            same = j < len(S.bars) and (not S.intraday or S.bars[j]["session"] == b["session"])
            fwd[f"fwd_{h}_atr"] = float((S.C[j] - S.C[s]) * d / S.atr[s]) if same else None
        trades.append({"status": "TRADE", "confirm_index": s, "date": b["date"], "direction": d, "entry": float(res["entry"][k]),
                       "exit": float(res["exit"][k]), "reason": ("TIME", "STOP", "TARGET")[int(res["why"][k])],
                       "net_R": float(res["net"][k]), "stress_R": float(res["stress"][k]), "target_first": int(res["why"][k]) == 2,
                       "twin_n": 0 if tw is None else len(tw["net"]),
                       "twin_mean_R": None if tw is None or not len(tw["net"]) else float(np.mean(tw["net"])),
                       "twin_hit_rate": None if tw is None or not len(tw["net"]) else float(np.mean(tw["why"] == 2)), **fwd})
    return trades


def _exit_index(S: Series, e: int, d: int, stop: float, tgt: float) -> int:
    last = int(last_index(S.sess, len(S.bars), np.array([e]), S.intraday)[0])
    for j in range(e, last + 1):
        if (S.L[j] <= stop if d == 1 else S.H[j] >= stop) or (S.H[j] >= tgt if d == 1 else S.L[j] <= tgt):
            return j
    return last


# ------------------------------------------------------------------ part A: conditions on phase-1 trades
def conditions_at(ind: Dict[str, list], bars: List[dict], c: int, d: int, tf: str) -> Dict[str, Optional[bool]]:
    cl = bars[c]["close"]
    out: Dict[str, Optional[bool]] = {}
    if tf in INTRADAY:
        v, up, lo = ind["vwap"][c], ind["upper"][c], ind["lower"][c]
        out["VWAP_SIDE_ALIGNED"] = None if v is None else (cl > v if d == 1 else cl < v)
        out["OUTSIDE_BAND_ALIGNED"] = None if up is None else (cl > up if d == 1 else cl < lo)
    s, e = ind["sma20"][c], ind["ema200"][c]
    out["SMA20_ALIGNED"] = None if s is None else (cl > s if d == 1 else cl < s)
    out["EMA200_ALIGNED"] = None if e is None else (cl > e if d == 1 else cl < e)
    out["RSI_DIVERGENCE_ALIGNED"] = any(ind["div"].get(t) == d for t in range(max(0, c - 11), c + 1))
    rv = ind["rvol"][c]
    out["RVOL_GE_1_5"] = None if rv is None else rv >= 1.5
    return out
