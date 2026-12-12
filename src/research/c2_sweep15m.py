"""C2-SWEEP-15M v1: reference engine (engine C2 re-test, owner approved 2026-12-01). Mirrors
tradingview/pine/arca_c2_sweep15m_recorder_v1.pine line for line, so the Pine export and this code can be compared on
the same bars (parity), and parses/scores the owner's TradingView export.

Rules (docs/research/c2_sweep_15m/SPEC_DRAFT_v1.md; frozen copy SPEC_v1.json):
- Regular-hours 5-minute bars starting 09:30..15:55 ET, fed as one continuous series (TradingView NQ1!/ES1!).
- Prices are unadjusted. Prior levels: the previous regular session's high and low. No signal on a roll session (a
  session whose contract differs from the previous session's), passed in as `roll_sessions`; the recorder detects it
  from a change in TradingView's raw-minus-back-adjusted offset.
- Signal bar: starts 09:40..11:25 (ends 09:45..11:30), is at least the 4th bar of its session, ATR(14) > 0.
  Long: low <= prior low - 1 tick and close >= prior low + 1 tick. Short mirrors at the prior high. Both: none.
- 15m trend: regular-hours 15m bars built from three 5m bars (a bucket needs all three). EMA20, EMA50 of the close
  (seeded with the first close, valid from 20 / 50 bars); slope = EMA50 minus EMA50 five 15m bars earlier. The last
  15m bar completed at or before the signal bar's end is used. +1 if EMA20 > EMA50 and slope > 0; -1 mirrored; else 0.
- Entry: next 5m bar's open, only if within the limit close +/- 0.25 x ATR (rounded to a tick toward the signal close);
  otherwise GAP_SKIP. Stop 1 tick beyond the signal bar's extreme; RISK_NONPOS if entry is at or beyond it.
- Picks, per side and per session: C2 = the first aligned (trend == side) signal that fills; C1 control = the first
  signal that fills, aligned or not. Every signal a track looked at is emitted (OK picks and the skips before them).
- Exits (stop first; everything flat at the 15:55 bar's open): X1 2R; X2 order-flow flip (BVC pressure <= -2 against
  the trade and a close against it -> next open; identical to ORB-BOX-PRIOR v1 X4); X3 close.
- R = (direction x (exit - entry) - cost) / risk. Costs in points per round trip: NQ 1.41 (stress 2.41),
  ES 0.86 (stress 1.86) = 1 tick each side plus $1.82 at the micro point value; stress adds 2 ticks a side.
- Twins: 100 causal random entries per trade at or after the real entry bar, same direction, stop = same ATR
  multiple (ATR at the bar before the twin entry), same exits; Park-Miller generator seeded by date and side.
- ATR, BVC and the flow pressure are computed exactly as src/research/orb_box_prior.py.
"""
from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict, deque
from typing import Dict, Iterable, List, Optional, Sequence

from src.research.orb_box_prior import lcg, phi, pop_sd

TICK = 0.25
COSTS = {"NQ": (1.41, 2.41), "ES": (0.86, 1.86)}
N_TWINS = 100
FLOW_THR = -2.0
EXITS = ("X1", "X2", "X3")


def tick_toward(x: float, d: int) -> float:
    """Limit rounding: long floors (never pays more than close + 0.25 ATR), short ceils."""
    q = x / TICK
    return (math.floor(q + 1e-9) if d > 0 else math.ceil(q - 1e-9)) * TICK


def _simulate(O, H, L, C, P, e: int, d: int, stop: float, target: float, end: int) -> Dict[str, tuple]:
    out: Dict[str, tuple] = {}
    for j in range(e, end):
        for k in EXITS:
            if k in out:
                continue
            if (L[j] <= stop) if d > 0 else (H[j] >= stop):
                out[k] = ((min(stop, O[j]) if d > 0 else max(stop, O[j])), "S")
                continue
            if k == "X1" and ((H[j] >= target + TICK) if d > 0 else (L[j] <= target - TICK)):
                out[k] = ((max(target, O[j]) if d > 0 else min(target, O[j])), "T")
                continue
            if k == "X2" and j >= 1 and P[j] is not None and d * P[j] <= FLOW_THR and d * (C[j] - C[j - 1]) < 0 and j + 1 <= end:
                out[k] = (O[j + 1], "F")
        if len(out) == len(EXITS):
            break
    for k in EXITS:
        out.setdefault(k, (O[end], "C"))
    return out


class Engine:
    """Feed regular-hours 5m bars in time order with feed(); signals are finalised at each session change and by
    finish(). Each record carries everything the Pine EVENTS export carries."""

    def __init__(self, market: str = "NQ", emit_from: int = 0, emit_to: int = 99999999, n_twins: int = N_TWINS,
                 roll_sessions: Iterable[int] = ()):
        self.cost, self.stress = COSTS[market]
        self.emit_from, self.emit_to, self.n_twins = emit_from, emit_to, n_twins
        self.roll = set(roll_sessions)
        self.prev_close = None
        self.tr_seed: List[float] = []
        self.atr = None
        self.co_hist: deque = deque(maxlen=100)
        self.slot_hist: Dict[int, deque] = defaultdict(lambda: deque(maxlen=20))
        # 15m trend state (continuous)
        self.q_key, self.q_n, self.q_c = None, 0, None
        self.e20 = self.e50 = None
        self.n15 = 0
        self.e50_hist: deque = deque(maxlen=6)
        self.htf = 0
        self.sess = None
        self.prior = None
        self.cur_hl = None
        self.out: List[dict] = []
        self.census = Counter()

    def _new_session(self, d8: int):
        if self.sess is not None:
            self._finalise()
            self.prior = self.cur_hl
        self.sess, self.cur_hl = d8, None
        self.bars = {k: [] for k in ("m", "O", "H", "L", "C", "A", "P", "D")}
        self.signals: List[dict] = []

    def _trend(self, m: int, c: float):
        key = (self.sess, (m - 570) // 15)
        if key != self.q_key:
            self.q_key, self.q_n = key, 0
        self.q_n += 1
        if (m - 570) % 15 != 10 or self.q_n != 3:
            return
        self.n15 += 1
        self.e20 = c if self.e20 is None else c * (2 / 21) + self.e20 * (1 - 2 / 21)
        self.e50 = c if self.e50 is None else c * (2 / 51) + self.e50 * (1 - 2 / 51)
        self.e50_hist.append(self.e50)
        if self.n15 >= 55:
            slope = self.e50 - self.e50_hist[0]
            self.htf = 1 if self.e20 > self.e50 and slope > 0 else -1 if self.e20 < self.e50 and slope < 0 else 0
        else:
            self.htf = 0

    def feed(self, d8: int, m: int, o: float, h: float, l: float, c: float, v: float):
        if self.sess != d8:
            self._new_session(d8)
        B = self.bars
        tr = h - l if self.prev_close is None else max(h - l, abs(h - self.prev_close), abs(l - self.prev_close))
        if self.atr is None:
            self.tr_seed.append(tr)
            if len(self.tr_seed) == 14:
                self.atr = sum(self.tr_seed) / 14
        else:
            self.atr = (self.atr * 13 + tr) / 14
        self.prev_close = c
        sig = pop_sd(list(self.co_hist)) if len(self.co_hist) == 100 else None
        delta = (v or 0.0) * (2 * phi((c - o) / sig) - 1) if sig and sig > 0 else None
        self.co_hist.append(c - o)
        B["m"].append(m), B["O"].append(o), B["H"].append(h), B["L"].append(l), B["C"].append(c), B["A"].append(self.atr)
        B["D"].append(delta)
        n = len(B["O"])
        p = None
        if n >= 3 and None not in B["D"][-3:]:
            s3 = sum(B["D"][-3:])
            hist = self.slot_hist[m]
            if len(hist) == 20:
                sd = pop_sd(list(hist))
                p = s3 / sd if sd > 0 else None
            hist.append(s3)
        B["P"].append(p)
        self.cur_hl = (h, l) if self.cur_hl is None else (max(self.cur_hl[0], h), min(self.cur_hl[1], l))
        self._trend(m, c)
        i = n - 1
        if not (580 <= m <= 685) or i < 3 or self.atr is None or self.atr <= 0 or self.prior is None or d8 in self.roll:
            return
        ph, pl = self.prior
        lg = l <= pl - TICK + 1e-9 and c >= pl + TICK - 1e-9
        sh = h >= ph + TICK - 1e-9 and c <= ph - TICK + 1e-9
        d = 1 if lg and not sh else -1 if sh and not lg else 0
        if d:
            self.signals.append({"d": d, "j": i, "atr": self.atr, "htf": self.htf, "c": c, "x": l if d > 0 else h})

    def finish(self):
        if self.sess is not None:
            self._finalise()
            self.sess = None

    def _finalise(self):
        B, d8 = self.bars, self.sess
        protected = 20221101 <= d8 <= 20241031 or d8 >= 20260103
        if protected or not (self.emit_from <= d8 <= self.emit_to):
            return
        O, H, L, C, A, P, M = B["O"], B["H"], B["L"], B["C"], B["A"], B["P"], B["m"]
        end = M.index(955) if 955 in M else len(O) - 1
        ym = d8 // 100
        self.census[(ym, "sweeps")] += len(self.signals)
        for side in (1, -1):
            done1 = done2 = False
            for s in [s for s in self.signals if s["d"] == side]:
                aligned = s["htf"] == side
                look1, look2 = not done1, aligned and not done2
                if not (look1 or look2):
                    continue
                d, j = side, s["j"]
                e = j + 1
                rec = {"date": d8, "d": d, "j": j, "atr": s["atr"], "htf": s["htf"], "close": s["c"],
                       "prior_hi": self.prior[0], "prior_lo": self.prior[1], "status": "OK", "k1": 0, "k2": 0}
                limit = tick_toward(s["c"] + d * 0.25 * s["atr"], d)
                stop = s["x"] - d * TICK
                rec.update(limit=limit, stop=stop)
                if e >= end:
                    rec["status"] = "NO_ENTRY_BAR"
                elif d * (limit - O[e]) < -1e-9:
                    rec.update(status="GAP_SKIP", entry=O[e])
                elif d * (O[e] - stop) <= 1e-9:
                    rec.update(status="RISK_NONPOS", entry=O[e])
                if rec["status"] != "OK":
                    if look2:
                        self.census[(ym, "c2_skips")] += 1
                    self.out.append(rec)
                    continue
                done1 = done1 or look1
                done2 = done2 or look2
                rec["k1"], rec["k2"] = int(look1), int(look2)
                self.census[(ym, "c2_trades")] += rec["k2"]
                self.census[(ym, "c1_trades")] += rec["k1"]
                entry = O[e]
                risk = d * (entry - stop)
                res = self._exits(O, H, L, C, P, e, d, entry, stop, risk, end)
                best = max([d * ((H[k] if d > 0 else L[k]) - entry) for k in range(e, end)] + [d * (O[end] - entry), 0.0])
                rec.update(entry=entry, risk=risk, best=best, **res)
                stop_atr = risk / s["atr"]
                seed = (d8 * 2 + (1 if d > 0 else 2)) % 2147483647
                ps = end - e
                sums = {x: 0.0 for x in EXITS}
                tn = 0
                for _ in range(self.n_twins):
                    seed = lcg(seed)
                    i = e + seed % ps
                    o2 = O[i]
                    r2 = stop_atr * A[i - 1]
                    if r2 <= 0:
                        continue
                    t = self._exits(O, H, L, C, P, i, d, o2, o2 - d * r2, r2, end)
                    for x in EXITS:
                        sums[x] += t[x + "_r"]
                    tn += 1
                for x in EXITS:
                    rec[x + "_tw"] = sums[x] / tn if tn else None
                rec["tn"] = tn
                self.out.append(rec)

    def _exits(self, O, H, L, C, P, e, d, entry, stop, risk, end) -> dict:
        sim = _simulate(O, H, L, C, P, e, d, stop, entry + d * 2 * risk, end)
        out = {}
        for x in EXITS:
            px, why = sim[x]
            pts = d * (px - entry)
            out[x + "_px"], out[x + "_why"] = px, why
            out[x + "_r"] = (pts - self.cost) / risk
            out[x + "_rs"] = (pts - self.stress) / risk
            out[x + "_g"] = pts / risk
        return out


def run_bars(rows: Iterable[tuple], market: str = "NQ", emit_from: int = 0, emit_to: int = 99999999,
             n_twins: int = N_TWINS, roll_sessions: Iterable[int] = ()) -> List[dict]:
    """rows: (d8, minute_of_day_start, o, h, l, c, v) for regular-hours 5m bars, in time order."""
    eng = Engine(market, emit_from, emit_to, n_twins, roll_sessions)
    for r in rows:
        eng.feed(*r)
    eng.finish()
    return eng.out


def roll_sessions_from_contracts(contract_by_session: Dict[int, str]) -> set:
    """Sessions whose contract differs from the previous session's (the recorder detects the same thing on TradingView
    from a change in the raw-minus-back-adjusted offset)."""
    days = sorted(contract_by_session)
    return {d for p, d in zip(days, days[1:]) if contract_by_session[d] != contract_by_session[p]}


# ------------------------------------------------------------------ export parsing and scoring
def _kv(s: str) -> Dict[str, str]:
    return dict(x.split("=", 1) for x in s.split("|")[1:] if "=" in x)


def _f(v):
    return None if v in (None, "", "na", "NaN") else float(v)


def events_from_export(rows: Iterable[Dict[str, str]], market: str = "NQ") -> List[dict]:
    """One marker trade per event; everything is in its entry comment 'E|...' (the exit comment is M_EXIT)."""
    from src.research.mnq_qqqflow_analysis import _col, pair_trades
    cost, stress = COSTS[market]
    out = []
    for t in pair_trades(rows):
        es = _col(t["entry"], "signal")
        if not es.startswith("E|"):
            continue
        x = _kv(es)
        risk, best = _f(x.get("rk")), _f(x.get("best"))
        rec = {"date": int(x["d8"]), "d": int(x["dir"]), "j": int(x["j"]), "htf": int(x["htf"]), "status": x.get("st", "OK"),
               "k1": int(x.get("k1", "0")), "k2": int(x.get("k2", "0")), "entry": _f(x.get("en")), "stop": _f(x.get("sp")),
               "risk": risk, "best": best, "tn": int(x.get("tn", "0") or 0), "market": market}
        for i, k in enumerate(EXITS, 1):
            r = _f(x.get(f"r{i}"))
            rec[f"{k}_r"], rec[f"{k}_tw"], rec[f"{k}_why"] = r, _f(x.get(f"t{i}")), x.get(f"w{i}")
            if r is not None and risk:
                pts = r * risk + cost
                rec[f"{k}_rs"] = (pts - stress) / risk
                rec[f"{k}_g"] = pts / risk
                rec[f"{k}_cap"] = pts / best if best else None
        out.append(rec)
    return out


def score(events: Sequence[dict], track: str = "k2") -> dict:
    """Per exit on one track's trades (k2 = C2, the registered study; k1 = C1 control): net, stress, gross R; win
    rate; streak; drawdown; capture; longs/shorts; paired one-sided test against twins, Holm over the three exits."""
    from src.research.mnq_qqqflow_analysis import holm
    ok = sorted([e for e in events if e["status"] == "OK" and e.get(track) == 1 and e.get("X1_r") is not None],
                key=lambda e: (e["date"], e.get("market", ""), e["d"]))
    res, p = {}, {}
    mean = statistics.mean
    for x in EXITS:
        r = [e[f"{x}_r"] for e in ok]
        diff = [e[f"{x}_r"] - e[f"{x}_tw"] for e in ok if e.get(f"{x}_tw") is not None]
        eq = peak = dd = 0.0
        streak = worst = 0
        for v in r:
            eq += v
            peak = max(peak, eq)
            dd = max(dd, peak - eq)
            streak = streak + 1 if v < 0 else 0
            worst = max(worst, streak)
        caps = [e[f"{x}_cap"] for e in ok if e.get(f"{x}_cap") is not None]
        side = lambda s: [e[f"{x}_r"] for e in ok if e["d"] == s]
        res[x] = {"n": len(r), "net_R": mean(r) if r else None,
                  "stress_R": mean([e[f"{x}_rs"] for e in ok]) if r else None,
                  "gross_R": mean([e[f"{x}_g"] for e in ok]) if r else None,
                  "win_rate": sum(v > 0 for v in r) / len(r) if r else None,
                  "worst_losing_streak": worst, "max_drawdown_R": dd, "total_R": sum(r),
                  "capture_median": statistics.median(caps) if caps else None,
                  "long": {"n": len(side(1)), "net_R": mean(side(1)) if side(1) else None},
                  "short": {"n": len(side(-1)), "net_R": mean(side(-1)) if side(-1) else None},
                  "twin_mean_R": mean([e[f"{x}_tw"] for e in ok if e.get(f"{x}_tw") is not None]) if diff else None,
                  "diff_vs_twins_R": mean(diff) if diff else None}
        if len(diff) >= 3 and statistics.stdev(diff) > 0:
            tstat = mean(diff) / (statistics.stdev(diff) / math.sqrt(len(diff)))
            p[x] = 1 - statistics.NormalDist().cdf(tstat)
        else:
            p[x] = None
    adj = holm(p)
    best = max(EXITS, key=lambda x: (res[x]["net_R"] if res[x]["net_R"] is not None else -1e9))
    b = res[best]
    promote = bool(b["n"] >= 200 and b["net_R"] >= 0.10 and b["stress_R"] >= 0.05 and b["gross_R"] >= 0.15
                   and adj[best] is not None and adj[best] < 0.05)
    return {"track": track, "exits": res, "p_raw": p, "p_holm": adj, "best_exit": best, "promote_to_confirmation": promote,
            "counts": {"events": len(events), "traded": len(ok), "by_status": dict(Counter(e["status"] for e in events))}}
