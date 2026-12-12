"""MOMVOL-CENSUS-v1: momentum/volume continuation census and condition map (edge-discovery programme, family A, S1-S2).

Python twin of tradingview/pine/src/momvol_census_core_v1.pine; both must agree record for record (self-test).

Features and thresholds are exactly MOMVOL-CONTINUATION-v1's (src/research/momvol.py, owner-approved 2026-11-18): ATR14 Wilder,
m = 15-minute move / ATR, rv = 15-minute volume / same-clock median of the prior 20 sessions, causal top-tercile thresholds
fixed at each session's first bar from the previous 250 full sessions, matched random draws u < p_cell. The census differs
only in what it measures:
- every eligible bar where an arm's condition holds is an EVENT (no one-position lockout, no bracket);
- entry is the next bar's open; the exit-free forward move after h bars held (entry bar = 1) is
  x_h = dir x (close of bar h - entry) / decision ATR, for h in 3, 6, 12, 18 (15, 30, 60, 90 minutes). Eligible decisions end
  at 14:25, so every horizon ends by the 15:55 bar on a full session;
- events are aggregated in-engine by arm x horizon x factor level (no per-event export): N, sum x, sum x^2, sum 1/ATR (for
  costs), and per-session cluster sums (sum S_s^2, sum S_s n_s, sum n_s^2, sessions); plus cross sums for the pairs
  SIG-RND and SIG-MOM (ALL level) so the paired difference has a session-clustered variance.
Factors (fixed before data): ALL; TOD by decision minute (10:00-11:25, 11:30-12:55, 13:00-14:25); VOL = causal ATR
tercile; SIDE (short, long); YEAR 2012..2018 (earlier pooled into 2012, later into 2018); RVT = causal rv tercile.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

from src.research import momvol as M

HORIZONS = (3, 6, 12, 18)
ARMS = ("SIG", "MOM", "RND")
FACTORS = (("ALL", (0,)), ("TOD", (0, 1, 2)), ("VOL", (0, 1, 2)), ("SIDE", (-1, 1)),
           ("YEAR", tuple(range(2012, 2019))), ("RVT", (0, 1, 2)))
PAIRS = (("SR", "SIG", "RND"), ("SM", "SIG", "MOM"))
COST_POINTS = {"base": 2 * 0.25 + 2 * 2.25 / 50.0, "stress": 2 * 0.5 + 2 * 2.25 / 50.0}   # ES: 1 or 2 ticks a side + $2.25 a side


def keys() -> list[tuple]:
    return [(a, h, f, lv) for a in ARMS for h in HORIZONS for f, lvls in FACTORS for lv in lvls]


KEYS = keys()
KIDX = {k: i for i, k in enumerate(KEYS)}


def tod(minute: int) -> int:
    return 0 if minute <= 685 else 1 if minute <= 775 else 2


@dataclass
class Census:
    record_from: int = 0
    record_until: int = 99999999

    def __post_init__(self):
        n = len(KEYS)
        self.N, self.S1, self.S2, self.C = [0] * n, [0.0] * n, [0.0] * n, [0.0] * n
        self.Q, self.R, self.P, self.G = [0.0] * n, [0.0] * n, [0.0] * n, [0] * n
        self.dS, self.dN = [0.0] * n, [0] * n
        self.X = {(p, h): [0.0, 0.0, 0.0, 0.0] for p, _, _ in PAIRS for h in HORIZONS}
        self.sessions = self.full = 0
        self.first = self.last_sess = None
        # MOMVOL feature state (identical to momvol.Engine)
        self.atr = self.pc = None
        self.n_tr, self.sum_tr = 0, 0.0
        self.d8, self.nf = None, False
        self.cl, self.vo, self.v15 = {}, {}, {}
        self.m_hist, self.rv_hist, self.a_hist = M.Rolling(), M.Rolling(), M.Rolling()
        self.m_day, self.rv_day, self.a_day = [], [], []
        self.v_hist = {s: deque(maxlen=M.RV_SESSIONS) for s in range(78)}
        self.cell_sig, self.cell_n = deque(), deque()
        self.day_sig, self.day_n = [0] * M.NCELLS, [0] * M.NCELLS
        self.thr = {}
        self.thr_log = {}
        self.pending, self.open = [], []

    # ------------------------------------------------------------------ session boundary
    def _end_session(self):
        self.pending, self.open = [], []
        if not self.nf:
            self.m_hist.push(self.m_day)
            self.rv_hist.push(self.rv_day)
            self.a_hist.push(self.a_day)
            self.cell_sig.append(self.day_sig)
            self.cell_n.append(self.day_n)
            if len(self.cell_sig) > M.LOOKBACK:
                self.cell_sig.popleft()
                self.cell_n.popleft()
        for s, v in self.v15.items():
            if v is not None:
                self.v_hist[s].append(v)
        for i in range(len(KEYS)):
            if self.dN[i] > 0:
                self.Q[i] += self.dS[i] * self.dS[i]
                self.R[i] += self.dS[i] * self.dN[i]
                self.P[i] += self.dN[i] * self.dN[i]
                self.G[i] += 1
        for p, a, b in PAIRS:
            for h in HORIZONS:
                ia, ib = KIDX[(a, h, "ALL", 0)], KIDX[(b, h, "ALL", 0)]
                x = self.X[(p, h)]
                x[0] += self.dS[ia] * self.dS[ib]
                x[1] += self.dS[ia] * self.dN[ib]
                x[2] += self.dN[ia] * self.dS[ib]
                x[3] += self.dN[ia] * self.dN[ib]
        self.dS, self.dN = [0.0] * len(KEYS), [0] * len(KEYS)

    def _start_session(self, bar: M.Bar):
        self.d8, self.nf = bar.d8, bar.nonfull
        if self.record_from <= bar.d8 <= self.record_until:
            self.sessions += 1
            self.full += 0 if bar.nonfull else 1
            self.first = bar.d8 if self.first is None else self.first
            self.last_sess = bar.d8
        self.cl, self.vo, self.v15 = {}, {}, {}
        self.m_day, self.rv_day, self.a_day = [], [], []
        self.day_sig, self.day_n = [0] * M.NCELLS, [0] * M.NCELLS
        mv, rvv, av = self.m_hist.values(), self.rv_hist.values(), self.a_hist.values()
        sig_tot = [sum(d[c] for d in self.cell_sig) for c in range(M.NCELLS)]
        n_tot = [sum(d[c] for d in self.cell_n) for c in range(M.NCELLS)]
        self.thr = {"m": M.cut(mv, 2, 3), "rv": M.cut(rvv, 2, 3), "rv_lo": M.cut(rvv, 1, 3), "a_lo": M.cut(av, 1, 3),
                    "a_hi": M.cut(av, 2, 3), "p": [sig_tot[c] / n_tot[c] if n_tot[c] > 0 else None for c in range(M.NCELLS)]}
        self.thr_log[bar.d8] = self.thr

    # ------------------------------------------------------------------ events
    def _add(self, ev: dict, h: int, x: float):
        year = min(max(ev["d8"] // 10000, 2012), 2018)
        levels = [("ALL", 0), ("TOD", tod(ev["minute"])), ("SIDE", ev["dir"]), ("YEAR", year), ("RVT", ev["rvt"])]
        if ev["terc"] >= 0:
            levels.append(("VOL", ev["terc"]))
        for f, lv in levels:
            i = KIDX[(ev["arm"], h, f, lv)]
            self.N[i] += 1
            self.S1[i] += x
            self.S2[i] += x * x
            self.C[i] += 1.0 / ev["atr"]
            self.dS[i] += x
            self.dN[i] += 1

    def _advance(self, bar: M.Bar):
        for ev in self.pending:
            ev["entry"], ev["held"] = bar.open, 0
            self.open.append(ev)
        self.pending = []
        keep = []
        for ev in self.open:
            ev["held"] += 1
            if ev["held"] in HORIZONS:
                self._add(ev, ev["held"], ev["dir"] * (bar.close - ev["entry"]) / ev["atr"])
            if ev["held"] < HORIZONS[-1]:
                keep.append(ev)
        self.open = keep

    # ------------------------------------------------------------------ one bar (feature code identical to momvol.Engine.step)
    def step(self, bar: M.Bar):
        if bar.minute < M.OPENM or bar.minute > M.LASTM:
            return
        if self.d8 != bar.d8:
            if self.d8 is not None:
                self._end_session()
            self._start_session(bar)
        tr = bar.high - bar.low if self.pc is None else max(bar.high - bar.low, abs(bar.high - self.pc), abs(bar.low - self.pc))
        if self.n_tr < 14:
            self.sum_tr += tr
            self.n_tr += 1
            self.atr = self.sum_tr / 14 if self.n_tr == 14 else None
        else:
            self.atr = (self.atr * 13 + tr) / 14
        self.pc = bar.close
        self._advance(bar)
        slot = (bar.minute - M.OPENM) // 5
        self.cl[slot], self.vo[slot] = bar.close, bar.volume
        v15 = bar.volume + self.vo[slot - 1] + self.vo[slot - 2] if slot >= 2 and slot - 1 in self.vo and slot - 2 in self.vo else None
        self.v15[slot] = v15
        if self.nf or not (M.ELIG_FROM <= bar.minute <= M.ELIG_TO) or self.atr is None or self.atr <= 0:
            return
        c15 = self.cl.get(slot - 3)
        m = None if c15 is None else (bar.close - c15) / self.atr
        base = list(self.v_hist[slot])
        if len(base) >= M.RV_MIN:
            sb = sorted(base)
            k = len(sb)
            med = sb[k // 2] if k % 2 else (sb[k // 2 - 1] + sb[k // 2]) / 2
        else:
            med = None
        rv = None if v15 is None or med is None or med <= 0 else v15 / med
        if m is not None:
            self.m_day.append(abs(m))
        if rv is not None:
            self.rv_day.append(rv)
        self.a_day.append(self.atr)
        t = self.thr
        terc = -1 if t["a_lo"] is None else (0 if self.atr < t["a_lo"] else 2 if self.atr >= t["a_hi"] else 1)
        cell = None if terc < 0 else ((bar.minute - M.OPENM) // 30) * 3 + terc
        if m is None or rv is None or t["m"] is None or t["rv"] is None:
            return
        sig = abs(m) >= t["m"] and rv >= t["rv"]
        mom = abs(m) >= t["m"]
        if cell is not None:
            self.day_n[cell] += 1
            self.day_sig[cell] += 1 if sig else 0
        u = M.draw(bar.d8, bar.minute)
        p = None if cell is None else t["p"][cell]
        rnd = p is not None and u < p
        if m == 0 or not (self.record_from <= bar.d8 <= self.record_until):
            return
        d = 1 if m > 0 else -1
        rvt = 0 if rv < t["rv_lo"] else 2 if rv >= t["rv"] else 1
        for arm, on in (("SIG", sig), ("MOM", mom), ("RND", rnd)):
            if on:
                self.pending.append({"arm": arm, "d8": bar.d8, "minute": bar.minute, "dir": d, "atr": self.atr,
                                     "terc": terc, "rvt": rvt})

    def finish(self):
        if self.d8 is not None:
            self._end_session()

    # ------------------------------------------------------------------ records (Pine emission order)
    def records(self) -> list[str]:
        out = []
        for i, (a, h, f, lv) in enumerate(KEYS):
            out.append(",".join(["K", a, str(h), f, str(lv), str(self.N[i]), M.f6(self.S1[i]), M.f6(self.S2[i]), M.f6(self.C[i]),
                                 M.f6(self.Q[i]), M.f6(self.R[i]), M.f6(self.P[i]), str(self.G[i])]))
        for p, _, _ in PAIRS:
            for h in HORIZONS:
                out.append(",".join(["X", p, str(h)] + [M.f6(v) for v in self.X[(p, h)]]))
        out.append(",".join(["M", str(self.sessions), str(self.full), str(self.first or 0), str(self.last_sess or 0)]))
        return out


# ---------------------------------------------------------------------------------------------- analysis of records
def parse(records: list[str]) -> dict:
    K, X, meta = {}, {}, None
    for r in records:
        f = r.split(",")
        if f[0] == "K":
            K[(f[1], int(f[2]), f[3], int(f[4]))] = {"N": int(f[5]), "S1": float(f[6]), "S2": float(f[7]), "C": float(f[8]),
                                                   "Q": float(f[9]), "R": float(f[10]), "P": float(f[11]), "G": int(f[12])}
        elif f[0] == "X":
            X[(f[1], int(f[2]))] = [float(v) for v in f[3:7]]
        elif f[0] == "M":
            meta = {"sessions": int(f[1]), "full": int(f[2]), "first": int(f[3]), "last": int(f[4])}
    return {"K": K, "X": X, "meta": meta}


def _phi(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def cell_stats(k: dict, sessions: int) -> dict:
    n = k["N"]
    if n == 0:
        return {"N": 0}
    m = k["S1"] / n
    g = max(sessions, 2)
    var = g / (g - 1) * (k["Q"] - 2 * m * k["R"] + m * m * k["P"]) / (n * n)
    se = math.sqrt(max(var, 0.0))
    inv = k["C"] / n
    return {"N": n, "sessions_with_events": k["G"], "mean_atr": m, "se": se,
            "sd_event": math.sqrt(max(k["S2"] / n - m * m, 0.0)),
            "net_base_atr": m - COST_POINTS["base"] * inv, "net_stress_atr": m - COST_POINTS["stress"] * inv,
            "cost_base_atr": COST_POINTS["base"] * inv, "t": m / se if se > 0 else None}


def pair_stats(a: dict, b: dict, x: list, sessions: int) -> dict:
    na_, nb = a["N"], b["N"]
    if na_ == 0 or nb == 0:
        return {"diff": None}
    ma, mb = a["S1"] / na_, b["S1"] / nb
    ss, sn, ns, nn = x
    va = (a["Q"] - 2 * ma * a["R"] + ma * ma * a["P"]) / na_ ** 2
    vb = (b["Q"] - 2 * mb * b["R"] + mb * mb * b["P"]) / nb ** 2
    cov = (ss - mb * sn - ma * ns + ma * mb * nn) / (na_ * nb)
    g = max(sessions, 2)
    se = math.sqrt(max(g / (g - 1) * (va + vb - 2 * cov), 0.0))
    d = ma - mb
    z = d / se if se > 0 else None
    return {"diff": d, "se": se, "z": z, "p_one_sided": None if z is None else 1 - _phi(z)}


def holm(ps: dict) -> dict:
    items = sorted((p, k) for k, p in ps.items() if p is not None)
    out, run, m = {}, 0.0, len(items)
    for i, (p, k) in enumerate(items):
        run = max(run, min(1.0, (m - i) * p))
        out[k] = run
    return out


def analyse(records: list[str]) -> dict:
    d = parse(records)
    s = d["meta"]["full"] if d["meta"] else 0
    K, X = d["K"], d["X"]
    s1 = {}
    for h in HORIZONS:
        sig, mom, rnd = (K[(a, h, "ALL", 0)] for a in ARMS)   # ARMS = SIG, MOM, RND
        s1[h] = {"SIG": cell_stats(sig, s), "MOM": cell_stats(mom, s), "RND": cell_stats(rnd, s),
                 "SIG_minus_RND": pair_stats(sig, rnd, X[("SR", h)], s), "SIG_minus_MOM": pair_stats(sig, mom, X[("SM", h)], s)}
    adj = holm({h: s1[h]["SIG_minus_RND"]["p_one_sided"] for h in HORIZONS})
    for h in HORIZONS:
        s1[h]["SIG_minus_RND"]["holm_p"] = adj.get(h)
    s2 = {}
    for f, lvls in FACTORS[1:]:
        s2[f] = {}
        for h in HORIZONS:
            for lv in lvls:
                a, b = cell_stats(K[("SIG", h, f, lv)], s), cell_stats(K[("RND", h, f, lv)], s)
                diff = None if not a.get("N") or not b.get("N") else a["mean_atr"] - b["mean_atr"]
                se = None if diff is None else math.sqrt(a["se"] ** 2 + b["se"] ** 2)   # covariance ignored (conservative)
                p = None if not se else 1 - _phi(diff / se)
                s2[f][(h, lv)] = {"SIG": a, "RND": b, "diff": diff, "se_no_cov": se, "p_one_sided": p}
        adj = holm({k: v["p_one_sided"] for k, v in s2[f].items()})
        for k in s2[f]:
            s2[f][k]["holm_p_within_factor"] = adj.get(k)
    return {"meta": d["meta"], "S1": s1, "S2": s2}
