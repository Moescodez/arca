"""ORB-BOX-PRIOR v1: reference engine (owner design, approved 2026-12-01). Mirrors
tradingview/pine/arca_orb_box_prior_recorder_v1.pine line for line, so the Pine export and this code can be compared
on the same bars (parity), and parses/scores the owner's TradingView export.

Rules (docs/research/orb_box_prior/SPEC_v1.json):
- Regular-hours 5-minute bars starting 09:30..15:55 ET. Box = high/low of the 09:30, 09:35 and 09:40 bars (all required).
- Break: the first bar starting 09:45..11:25 (ending 09:50..11:30) that closes >= box high + 1 tick (long) or
  <= box low - 1 tick (short). Each side is decided by its first break; sides are independent.
- Retest: within the next 6 bars, a close back inside the box (long: close < box high) cancels; otherwise a bar whose
  low reaches box high + 1 tick and closes above box high is the signal (shorts mirror). Entry = next bar's open.
- Stop = 1 tick beyond the opposite side of the box. Skip if risk <= 0 or risk < 0.25 x ATR(14) at the signal bar,
  or if the entry bar is the 15:55 bar or later.
- Exits (stop first when stop and target share a bar; everything is flat at the 15:55 bar's open):
  X1 2R; X2 prior session high/low, else (already broken or < 1R away) hold to close; X3 entry +/- box height;
  X4 order-flow flip (BVC proxy pressure <= -2 against the trade and a close against it -> exit next open); X5 close.
- R = (direction x (exit - entry) - cost) / risk; cost 1.41 points (1 tick each side + $1.82 at $2/pt), stress 2.41.
- Twins: 100 causal random entries per signal at or after the real entry bar, same direction, stop = same ATR multiple
  (ATR at the bar before the twin entry), same exits; deterministic Park-Miller generator seeded by date and side.
- Flow proxy (Bulk Volume Classification, Easley, Lopez de Prado & O'Hara 2012): buy share = Phi((C - O) / sigma),
  sigma = population SD of (C - O) over the previous 100 regular-hours bars; delta = V x (2 x share - 1).
  Pressure = (sum of delta over the bar and the 2 before it, same session) / population SD of that sum at the same
  time slot over the previous 20 sessions.
"""
from __future__ import annotations

import math
import statistics
from collections import defaultdict, deque
from typing import Dict, Iterable, List, Optional, Sequence

TICK = 0.25
COST = 1.41
STRESS = 2.41
N_TWINS = 100
RETEST_BARS = 6
FLOW_THR = -2.0
EXITS = ("X1", "X2", "X3", "X4", "X5")


def erf(x: float) -> float:
    """Abramowitz & Stegun 7.1.26 (the Pine recorder uses the same formula)."""
    s = 1.0 if x >= 0 else -1.0
    x = abs(x)
    t = 1.0 / (1.0 + 0.3275911 * x)
    y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * math.exp(-x * x)
    return s * y


def phi(z: float) -> float:
    return 0.5 * (1.0 + erf(z / math.sqrt(2.0)))


def lcg(s: int) -> int:
    """Park-Miller minimal standard. Products stay below 2^53, so Pine's arithmetic is exact too."""
    return (s * 48271) % 2147483647


def pop_sd(xs: Sequence[float]) -> float:
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))


def _simulate(O, H, L, C, P, e: int, d: int, stop: float, targets: Dict[str, Optional[float]], end: int) -> Dict[str, tuple]:
    """Walk bars e..end-1 once for all exits. Returns {exit: (price, reason)}; flat at O[end]."""
    out: Dict[str, tuple] = {}
    for j in range(e, end):
        for k in EXITS:
            if k in out:
                continue
            hit_stop = (L[j] <= stop) if d > 0 else (H[j] >= stop)
            if hit_stop:
                out[k] = ((min(stop, O[j]) if d > 0 else max(stop, O[j])), "STOP")
                continue
            tg = targets.get(k)
            if tg is not None and ((H[j] >= tg + TICK) if d > 0 else (L[j] <= tg - TICK)):
                out[k] = ((max(tg, O[j]) if d > 0 else min(tg, O[j])), "TARGET")
                continue
            if k == "X4" and j >= 1 and P[j] is not None and d * P[j] <= FLOW_THR and d * (C[j] - C[j - 1]) < 0 and j + 1 <= end:
                out[k] = (O[j + 1], "FLOW")
        if len(out) == len(EXITS):
            break
    for k in EXITS:
        out.setdefault(k, (O[end], "CLOSE"))
    return out


def _r(d, entry, px, risk, cost):
    return (d * (px - entry) - cost) / risk


class Engine:
    """Feed regular-hours 5m bars in time order with feed(); signals are finalised at each session change and by
    finish(). Each signal dict carries everything the Pine EVENTS export carries."""

    def __init__(self, emit_from: int = 0, emit_to: int = 99999999, n_twins: int = N_TWINS):
        self.emit_from, self.emit_to, self.n_twins = emit_from, emit_to, n_twins
        self.prev_close = None
        self.tr_seed: List[float] = []
        self.atr = None
        self.co_hist: deque = deque(maxlen=100)
        self.slot_hist: Dict[int, deque] = defaultdict(lambda: deque(maxlen=20))
        self.sess = None
        self.prior = None                      # (high, low) of the previous session
        self.cur_hl = None
        self.bars: Dict[str, list] = {}
        self.signals: List[dict] = []
        self.out: List[dict] = []

    def _new_session(self, d8: int):
        if self.sess is not None:
            self._finalise()
            self.prior = self.cur_hl
        self.sess, self.cur_hl = d8, None
        self.bars = {k: [] for k in ("m", "O", "H", "L", "C", "A", "P", "D")}
        self.signals = []
        self.box = None
        self.side = {1: {"state": 0}, -1: {"state": 0}}

    def feed(self, d8: int, m: int, o: float, h: float, l: float, c: float, v: float):
        if self.sess != d8:
            self._new_session(d8)
        B = self.bars
        # ATR(14), Wilder, seeded with the mean of the first 14 true ranges
        tr = h - l if self.prev_close is None else max(h - l, abs(h - self.prev_close), abs(l - self.prev_close))
        if self.atr is None:
            self.tr_seed.append(tr)
            if len(self.tr_seed) == 14:
                self.atr = sum(self.tr_seed) / 14
        else:
            self.atr = (self.atr * 13 + tr) / 14
        self.prev_close = c
        # BVC delta (sigma from the previous 100 bars), then 3-bar pressure against the slot's last 20 sessions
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
        i = n - 1
        # box from the 09:30, 09:35, 09:40 bars
        if m == 580 and n == 3 and B["m"][:3] == [570, 575, 580]:
            self.box = (max(B["H"]), min(B["L"]))
        if self.box is None or self.atr is None:
            return
        hi, lo = self.box
        for d in (1, -1):
            s = self.side[d]
            lvl = hi if d > 0 else lo
            if s["state"] == 1 and i > s["b"]:
                if d * (c - lvl) < -1e-9:
                    s["state"] = 3                                     # closed back inside: cancelled
                elif ((l <= hi + TICK + 1e-9) if d > 0 else (h >= lo - TICK - 1e-9)) and d * (c - lvl) > 1e-9:
                    s["state"] = 2
                    self.signals.append({"d": d, "j": i, "atr": self.atr})
                elif i - s["b"] >= RETEST_BARS:
                    s["state"] = 3
            if s["state"] == 0 and 585 <= m <= 685 and ((c >= hi + TICK - 1e-9) if d > 0 else (c <= lo - TICK + 1e-9)):
                s["state"], s["b"] = 1, i

    def finish(self):
        if self.sess is not None:
            self._finalise()
            self.sess = None

    def _finalise(self):
        B, d8 = self.bars, self.sess
        protected = 20221101 <= d8 <= 20241031 or d8 >= 20260103
        if protected or not (self.emit_from <= d8 <= self.emit_to) or self.box is None:
            return
        O, H, L, C, A, P, M = B["O"], B["H"], B["L"], B["C"], B["A"], B["P"], B["m"]
        end = M.index(955) if 955 in M else len(O) - 1
        hi, lo = self.box
        boxh = hi - lo
        for sgn in self.signals:
            d, j = sgn["d"], sgn["j"]
            e = j + 1
            rec = {"date": d8, "d": d, "j": j, "box_hi": hi, "box_lo": lo, "atr": sgn["atr"],
                   "prior_hi": None if self.prior is None else self.prior[0],
                   "prior_lo": None if self.prior is None else self.prior[1], "status": "OK"}
            if e >= end:
                rec["status"] = "NO_ENTRY_BAR"
                self.out.append(rec)
                continue
            entry = O[e]
            stop = lo - TICK if d > 0 else hi + TICK
            risk = d * (entry - stop)
            if risk <= 0 or risk < 0.25 * sgn["atr"]:
                rec.update(status="RISK_TOO_SMALL", entry=entry, stop=stop)
                self.out.append(rec)
                continue
            res = self._exits(O, H, L, C, P, e, d, entry, stop, risk, boxh, end)
            best = max([d * ((H[k] if d > 0 else L[k]) - entry) for k in range(e, end)] + [d * (O[end] - entry), 0.0])
            rec.update(entry=entry, stop=stop, risk=risk, best=best, **res)
            for x in EXITS:
                rec[x + "_cap"] = (d * (rec[x + "_px"] - entry)) / best if best > 0 else None
            # twins: causal random entries at or after the real entry bar
            stop_atr = risk / sgn["atr"]
            seed = (d8 * 2 + (1 if d > 0 else 2)) % 2147483647
            pool = list(range(e, end))
            sums = {x: [0.0, 0.0] for x in EXITS}
            tn = 0
            for _ in range(self.n_twins):
                seed = lcg(seed)
                i = pool[seed % len(pool)]
                o2 = O[i]
                r2 = stop_atr * A[i - 1]
                st2 = o2 - d * r2
                if r2 <= 0:
                    continue
                t = self._exits(O, H, L, C, P, i, d, o2, st2, r2, boxh, end)
                for x in EXITS:
                    sums[x][0] += t[x + "_r"]
                    sums[x][1] += t[x + "_rs"]
                tn += 1
            for x in EXITS:
                rec[x + "_tw"] = sums[x][0] / tn if tn else None
                rec[x + "_tws"] = sums[x][1] / tn if tn else None
            rec["tn"] = tn
            self.out.append(rec)

    def _exits(self, O, H, L, C, P, e, d, entry, stop, risk, boxh, end) -> dict:
        prior = None if self.prior is None else (self.prior[0] if d > 0 else self.prior[1])
        x2 = prior if prior is not None and d * (prior - entry) >= risk else None
        targets = {"X1": entry + d * 2 * risk, "X2": x2, "X3": entry + d * boxh, "X4": None, "X5": None}
        sim = _simulate(O, H, L, C, P, e, d, stop, targets, end)
        out = {"X2_fallback": x2 is None}
        for x in EXITS:
            px, why = sim[x]
            out[x + "_px"], out[x + "_why"] = px, why
            out[x + "_r"] = _r(d, entry, px, risk, COST)
            out[x + "_rs"] = _r(d, entry, px, risk, STRESS)
            out[x + "_g"] = _r(d, entry, px, risk, 0.0)
        return out


def run_bars(rows: Iterable[tuple], emit_from: int = 0, emit_to: int = 99999999, n_twins: int = N_TWINS) -> List[dict]:
    """rows: (d8, minute_of_day_start, o, h, l, c, v) for regular-hours 5m bars, in time order."""
    eng = Engine(emit_from, emit_to, n_twins)
    for r in rows:
        eng.feed(*r)
    eng.finish()
    return eng.out


# ------------------------------------------------------------------ export parsing and scoring
def _kv(s: str) -> Dict[str, str]:
    return dict(x.split("=", 1) for x in s.split("|")[1:] if "=" in x)


def _f(v):
    return None if v in (None, "", "na", "NaN") else float(v)


def events_from_export(rows: Iterable[Dict[str, str]]) -> List[dict]:
    """Pair the recorder's marker trades: entry comment 'S|...', exit comment 'X|...'."""
    from src.research.mnq_qqqflow_analysis import _col, pair_trades
    out = []
    for t in pair_trades(rows):
        es, xs = _col(t["entry"], "signal"), _col(t["exit"], "signal")
        if not es.startswith("S|") or not xs.startswith("X|"):
            continue
        e, x = _kv(es), _kv(xs)
        risk, best = _f(x.get("rk")), _f(x.get("best"))
        rec = {"date": int(e["d8"]), "d": int(e["dir"]), "status": x.get("st", "OK"),
               "box_hi": _f(e.get("bh")), "box_lo": _f(e.get("bl")), "entry": _f(x.get("en")), "stop": _f(x.get("sp")),
               "risk": risk, "best": best, "tn": int(x.get("tn", "0") or 0), "X2_fallback": x.get("x2f") == "1"}
        for i, k in enumerate(EXITS, 1):
            r = _f(x.get(f"r{i}"))
            rec[f"{k}_r"], rec[f"{k}_tw"], rec[f"{k}_why"] = r, _f(x.get(f"t{i}")), x.get(f"w{i}")
            if r is not None and risk:
                pts = r * risk + COST                     # direction x (exit - entry), recovered exactly
                rec[f"{k}_rs"] = (pts - STRESS) / risk
                rec[f"{k}_g"] = pts / risk
                rec[f"{k}_cap"] = pts / best if best else None
        out.append(rec)
    return out


def score(events: Sequence[dict]) -> dict:
    """Per exit: net, stress, gross R; win rate; streak; drawdown; capture; longs/shorts; paired test against twins."""
    from src.research.mnq_qqqflow_analysis import holm
    ok = sorted([e for e in events if e["status"] == "OK" and e.get("X1_r") is not None], key=lambda e: (e["date"], e["d"]))
    res, p = {}, {}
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
        mean = statistics.mean
        res[x] = {"n": len(r), "net_R": mean(r) if r else None,
                  "stress_R": mean([e[f"{x}_rs"] for e in ok]) if r else None,
                  "gross_R": mean([e[f"{x}_g"] for e in ok]) if r else None,
                  "win_rate": sum(v > 0 for v in r) / len(r) if r else None,
                  "worst_losing_streak": worst, "max_drawdown_R": dd, "total_R": sum(r),
                  "capture_median": statistics.median(caps) if caps else None,
                  "long": {"n": sum(e["d"] > 0 for e in ok), "net_R": mean([e[f"{x}_r"] for e in ok if e["d"] > 0]) if any(e["d"] > 0 for e in ok) else None},
                  "short": {"n": sum(e["d"] < 0 for e in ok), "net_R": mean([e[f"{x}_r"] for e in ok if e["d"] < 0]) if any(e["d"] < 0 for e in ok) else None},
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
    return {"exits": res, "p_raw": p, "p_holm": adj, "best_exit": best, "promote_to_confirmation": promote,
            "counts": {"signals": len(events), "traded": len(ok), "by_status": dict(__import__("collections").Counter(e["status"] for e in events))}}
