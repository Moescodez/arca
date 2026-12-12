"""Python twin of the VOLMAN-INDEX-v2 native TradingView study (docs/research/vol_managed/SPEC_v2_TV.json + addendum v2.1).

It defines, in plain Python, every calculation the Pine core performs (tradingview/pine/src/volman_core_v1.pine). It runs only
on synthetic bars: TradingView data is never processed by Arca software. The Pine self-test re-computes the same figures inside
TradingView and compares them with the expected values produced here.

Rule (unchanged from SPEC v2): w(t+1) = min(2, sigma_star / sigma_hat_20), decided at the close of bar t from returns through t,
executed at the open of bar t+1. sigma_hat_20 = sqrt(252 * mean(r^2) over the last 20 returns); sigma_star = sqrt(252) * sample
standard deviation of all returns in estimator scope (>= 252 returns). r_t = (adj_close_t - adj_close_{t-1}) / raw_close_{t-1}.
Positions are marked open to open on the back-adjusted series; costs are charged on executed contract changes and on contracts held
through a roll (two legs).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta

TICK = 0.25
PV_ES, PV_MES = 50.0, 5.0
FEE_SIDE = {"MES": 0.94, "ES": 2.87}          # NinjaTrader Free all-in per side (published 2026-08-14), illustrative
W1_END, GAP_START, GAP_END, W2_START, W2_END = 20221031, 20221101, 20241031, 20241101, 20251231
W1_LAST, W2_LAST = 20221031, 20251231         # both are CME trading days
CAPS = (50_000.0, 100_000.0, 250_000.0, 500_000.0, 1_000_000.0)
ROUTES = ("MES", "ES", "COMBO")
SCEN = {"BASE": (2.0, 1.0, 0.08), "STRESS": (5.0, 2.0, 0.16)}   # slip ticks a side, fee multiplier, margin share of notional
FORCED_SLIP = 5.0
PRIMARY_CAP, PRIMARY_ROUTE = 100_000.0, "MES"
CAP_W = 2.0
WARM = 252
WIN = 20
EPISODES = (
    ("COVID crash", 20200219, 20200430), ("COVID rebound", 20200501, 20201231), ("2021 low-vol bull", 20210104, 20211231),
    ("2022 bear", 20220103, 20221031), ("2025 tariff shock", 20250219, 20250530),
    ("1997-10", 19971001, 19971031), ("1998 LTCM", 19980801, 19981031), ("2000-02 bear", 20000301, 20021031),
    ("2007-02/03", 20070201, 20070330), ("GFC", 20080901, 20090331), ("2010 flash", 20100501, 20100630),
    ("2011 Aug", 20110801, 20111031), ("2015-16", 20150801, 20160229), ("2018 Feb", 20180201, 20180228),
    ("2018 Q4", 20181001, 20181231),
)
MODES = ("W1", "E1", "E2")
PERIODS = (("W1", 0, W1_END), ("W1 2020-22", 20200101, W1_END), ("W2", W2_START, W2_END)) + EPISODES


def fround(x: float) -> float:
    """Round half away from zero (Pine math.round)."""
    return math.floor(x + 0.5) if x >= 0 else -math.floor(-x + 0.5)


def next_weekday(d8: int) -> int:
    d = date(d8 // 10000, d8 // 100 % 100, d8 % 100) + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d.year * 10000 + d.month * 100 + d.day


def zone(d8: int) -> str:
    if d8 <= W1_END:
        return "W1"
    if GAP_START <= d8 <= GAP_END:
        return "GAP"
    if W2_START <= d8 <= W2_END:
        return "W2"
    return "AFTER"


def est_scope(z: str, mode: str) -> bool:
    return z == "W1" or (z == "GAP" and mode == "E1") or (z == "W2" and mode in ("E1", "E2"))


def pos_scope(z: str, mode: str) -> bool:
    return z == "W1" or (z == "W2" and mode in ("E1", "E2"))


def last_day(z: str) -> int:
    return W1_LAST if z == "W1" else W2_LAST


@dataclass
class Bar:
    d8: int
    ao: float      # back-adjusted open
    ac: float      # back-adjusted close (settlement)
    rc: float      # raw close (settlement)
    vol: float


class Est:
    def __init__(self):
        self.n = 0
        self.s1 = 0.0
        self.s2 = 0.0
        self.ring: list[float] = []
        self.rsum = 0.0

    def add(self, r: float) -> None:
        self.n += 1
        self.s1 += r
        self.s2 += r * r
        self.ring.append(r * r)
        self.rsum += r * r
        if len(self.ring) > WIN:
            self.rsum -= self.ring.pop(0)

    def ready(self) -> bool:
        return self.n >= WARM and len(self.ring) == WIN

    def weight(self) -> float:
        var = (self.s2 - self.s1 * self.s1 / self.n) / (self.n - 1)
        sstar = math.sqrt(252.0 * max(var, 0.0))
        shat = math.sqrt(252.0 * self.rsum / WIN)
        return CAP_W if shat <= 0 else min(CAP_W, sstar / shat)


@dataclass
class Arm:
    managed: bool
    cap: float
    route: str
    scen: str
    keep: bool = False
    nE: float = 0.0
    nM: float = 0.0
    tE: float = 0.0
    tM: float = 0.0
    forced_next: bool = False
    w_next: float = 0.0
    w_cur: float = 0.0
    equity: float = 0.0
    ruined: bool = False
    active: bool = False            # a decision exists for the next bar
    stats: dict = field(default_factory=dict)
    series: dict = field(default_factory=lambda: {k: [] for k in ("d8", "ret", "w", "exp", "eq", "cost")})

    def __post_init__(self):
        self.equity = self.cap
        for z in ("W1", "W2"):
            self.stats[z] = dict(n=0, s1=0.0, s2=0.0, dn2=0.0, cost=0.0, fees=0.0, slip=0.0, gross=0.0, cE=0.0, cM=0.0, maxC=0.0,
                                 err=0.0, trades=0.0, maxMargin=0.0, forced=0, cum=0.0, peak=0.0, mdd=0.0, liq=0)

    def side(self, kind: str, slip: float) -> float:
        fee = FEE_SIDE[kind] * SCEN[self.scen][1]
        return fee + slip * TICK * (PV_MES if kind == "MES" else PV_ES)

    def route_contracts(self, w: float, rc: float) -> tuple[float, float]:
        notional = w * self.cap
        if self.route == "MES":
            return 0.0, fround(notional / (rc * PV_MES))
        if self.route == "ES":
            return fround(notional / (rc * PV_ES)), 0.0
        e = math.floor(notional / (rc * PV_ES))
        return e, fround((notional - e * rc * PV_ES) / (rc * PV_MES))


def make_arms() -> list[Arm]:
    arms = [Arm(True, PRIMARY_CAP, PRIMARY_ROUTE, "BASE", keep=True), Arm(False, PRIMARY_CAP, PRIMARY_ROUTE, "BASE", keep=True),
            Arm(True, PRIMARY_CAP, PRIMARY_ROUTE, "STRESS", keep=True), Arm(False, PRIMARY_CAP, PRIMARY_ROUTE, "STRESS", keep=True)]
    for cap in CAPS:
        for route in ROUTES:
            arms.append(Arm(True, cap, route, "BASE"))
    return arms


def run(bars: list[Bar], mode: str) -> dict:
    """Process bars in chart order. Bars outside the mode's scopes are never read."""
    est = Est()
    arms = make_arms()
    prev: Bar | None = None            # previous bar that was in estimator scope AND immediately preceding
    prev_any_in = False
    rolls = {"W1": 0, "W2": 0}
    est_days = {"W1": 0, "GAP": 0, "W2": 0}
    for i, b in enumerate(bars):
        z = zone(b.d8)
        if not est_scope(z, mode):
            prev, prev_any_in = None, False
            continue
        est_days[z] += 1
        contiguous = prev is not None and prev_any_in
        if not contiguous:                   # after any break (start, or the gap under E2) sigma_hat_20 restarts
            est.ring.clear()
            est.rsum = 0.0
            for a in arms:                   # positions are always flat at a break (window ends exit at the open)
                a.active = False
        roll = False
        if contiguous:
            r = (b.ac - prev.ac) / prev.rc
            est.add(r)
            roll = abs((b.rc - b.ac) - (prev.rc - prev.ac)) > TICK / 2
            if roll and z in rolls:
                rolls[z] += 1
        if pos_scope(z, mode):
            for a in arms:
                step(a, b, prev if contiguous else None, roll, z)
        else:
            for a in arms:
                a.active = False
        # decision at the close of b, for the open of the next bar
        if pos_scope(z, mode) and est.ready():
            w = est.weight()
            for a in arms:
                decide(a, b, w, z)
        else:
            for a in arms:
                a.tE, a.tM, a.active = 0.0, 0.0, False
        prev, prev_any_in = b, True
    return {"mode": mode, "arms": arms, "rolls": rolls, "est_days": est_days, "est_n": est.n}


def step(a: Arm, b: Bar, prev: Bar | None, roll: bool, z: str) -> None:
    if not a.active:
        return
    st = a.stats[z]
    gross = 0.0
    cost = fees = slipc = 0.0
    if prev is not None and (a.nE or a.nM):
        gross = (a.nE * PV_ES + a.nM * PV_MES) * (b.ao - prev.ao)
        if roll:
            for kind, n in (("ES", a.nE), ("MES", a.nM)):
                if n:
                    s = SCEN[a.scen][0]
                    c = 2 * abs(n) * a.side(kind, s)
                    f = 2 * abs(n) * FEE_SIDE[kind] * SCEN[a.scen][1]
                    cost += c
                    fees += f
                    slipc += c - f
    s = FORCED_SLIP if a.forced_next else SCEN[a.scen][0]
    for kind, d in (("ES", a.tE - a.nE), ("MES", a.tM - a.nM)):
        if d:
            c = abs(d) * a.side(kind, s)
            f = abs(d) * FEE_SIDE[kind] * SCEN[a.scen][1]
            cost += c
            fees += f
            slipc += c - f
            st["trades"] += abs(d)
    a.nE, a.nM = a.tE, a.tM
    a.w_cur = a.w_next
    net = gross - cost
    a.equity += net
    ret = net / a.cap
    exp = (a.nE * PV_ES + a.nM * PV_MES) * b.rc / a.cap
    st["n"] += 1
    st["s1"] += ret
    st["s2"] += ret * ret
    st["dn2"] += min(ret, 0.0) ** 2
    st["cost"] += cost
    st["fees"] += fees
    st["slip"] += slipc
    st["gross"] += gross
    st["cE"] += a.nE
    st["cM"] += a.nM
    st["maxC"] = max(st["maxC"], a.nE * 10 + a.nM)
    st["err"] += abs(exp - a.w_cur)
    st["cum"] += ret
    st["peak"] = max(st["peak"], st["cum"])
    st["mdd"] = max(st["mdd"], st["peak"] - st["cum"])
    if a.keep:
        for k, v in (("d8", b.d8), ("ret", ret), ("w", a.w_cur), ("exp", exp), ("eq", a.equity), ("cost", cost / a.cap)):
            a.series[k].append(v)


def decide(a: Arm, b: Bar, w: float, z: str) -> None:
    st = a.stats[z]
    a.forced_next = False
    notional = (a.nE * PV_ES + a.nM * PV_MES) * b.rc
    margin = SCEN[a.scen][2]
    if notional > 0 and a.equity > 0:
        st["maxMargin"] = max(st["maxMargin"], margin * notional / a.equity)
    if a.equity <= 0:
        a.ruined = True
    tw = (w if a.managed else 1.0)
    if a.ruined or next_weekday(b.d8) >= last_day(z):
        tw = 0.0
    tE, tM = a.route_contracts(tw, b.rc) if tw > 0 else (0.0, 0.0)
    # margin affordability: required margin on the target must not exceed equity
    need = margin * (tE * PV_ES + tM * PV_MES) * b.rc
    if tw > 0 and need > a.equity:
        scale = max(a.equity, 0.0) / need
        tE, tM = math.floor(tE * scale), math.floor(tM * scale)
        st["forced"] += 1                    # margin-constrained decision (counted every session it binds)
        a.forced_next = True
    # liquidity: change in ES-equivalent contracts <= 1% of this bar's volume
    allow = math.floor(0.01 * b.vol * 10.0)          # in MES-equivalents
    dE, dM = tE - a.nE, tM - a.nM
    needq = abs(dE) * 10 + abs(dM)
    if needq > allow:
        f = allow / needq if needq > 0 else 0.0
        tE = a.nE + math.trunc(dE * f)
        tM = a.nM + math.trunc(dM * f)
        st["liq"] += 1
    a.tE, a.tM, a.w_next, a.active = tE, tM, tw, True


# ---------- analytics (identical in Pine) ----------
def norm_cdf(x: float) -> float:
    """Abramowitz-Stegun 7.1.26 via erf; same constants in Pine."""
    s = 1.0 if x >= 0 else -1.0
    z = abs(x) / math.sqrt(2.0)
    t = 1.0 / (1.0 + 0.3275911 * z)
    y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * math.exp(-z * z)
    return 0.5 * (1.0 + s * y)


def sharpe_pop(x: list[float]) -> float:
    n = len(x)
    m = sum(x) / n
    g = sum(v * v for v in x) / n
    sd = math.sqrt(max(g - m * m, 0.0))
    return math.nan if sd == 0 else math.sqrt(252.0) * m / sd


def hac_dsr(m: list[float], c: list[float]) -> tuple[float, float, int]:
    """Ledoit-Wolf (2008) HAC delta-method SE of the annualised Sharpe difference (population moments), Bartlett kernel."""
    n = len(m)
    L = int(math.floor(4.0 * (n / 100.0) ** (2.0 / 9.0)))
    ys = [(m[t], c[t], m[t] * m[t], c[t] * c[t]) for t in range(n)]
    mu = [sum(y[k] for y in ys) / n for k in range(4)]
    d = [[y[k] - mu[k] for k in range(4)] for y in ys]
    psi = [[0.0] * 4 for _ in range(4)]
    for j in range(L + 1):
        wj = 1.0 if j == 0 else 1.0 - j / (L + 1.0)
        for a in range(4):
            for b in range(4):
                s = 0.0
                for t in range(j, n):
                    s += d[t][a] * d[t - j][b]
                g = s / n
                if j == 0:
                    psi[a][b] += g
                else:
                    psi[a][b] += wj * g
                    psi[b][a] += wj * g
    sm = math.sqrt(mu[2] - mu[0] ** 2)
    sc = math.sqrt(mu[3] - mu[1] ** 2)
    grad = [mu[2] / sm ** 3, -mu[0] / (2 * sm ** 3), -mu[3] / sc ** 3, mu[1] / (2 * sc ** 3)]
    v = sum(grad[a] * psi[a][b] * grad[b] for a in range(4) for b in range(4)) / n
    return math.sqrt(252.0) * (mu[0] / sm - mu[1] / sc), math.sqrt(252.0 * max(v, 0.0)), L


def path_stats(x: list[float]) -> tuple[float, int]:
    cum = peak = mdd = 0.0
    dur = run_ = 0
    for v in x:
        cum += v
        if cum >= peak:
            peak, run_ = cum, 0
        else:
            run_ += 1
            dur = max(dur, run_)
        mdd = max(mdd, peak - cum)
    return mdd, dur


def worst_window(x: list[float], k: int = 252) -> float:
    if len(x) < k:
        return math.nan
    s = sum(x[:k])
    w = s
    for t in range(k, len(x)):
        s += x[t] - x[t - k]
        w = min(w, s)
    return w


def cvar(x: list[float], q: float = 0.01) -> float:
    k = max(1, math.ceil(q * len(x)))
    return sum(sorted(x)[:k]) / k


def period_metrics(res: dict, start: int, end: int, k_by_zone: dict, hac: bool) -> dict | None:
    A = res["arms"]
    mb, cb, ms, cs = A[0].series, A[1].series, A[2].series, A[3].series
    idx = [i for i, d in enumerate(mb["d8"]) if start <= d <= end]
    if len(idx) < 2:
        return None
    m = [mb["ret"][i] for i in idx]
    c = [cb["ret"][i] for i in idx]
    z = zone(mb["d8"][idx[0]])
    k = k_by_zone[z]
    cm = [k * v for v in c]
    n = len(idx)
    out = {"n": n, "first": mb["d8"][idx[0]], "last": mb["d8"][idx[-1]], "k": k}
    for name, x in (("m", m), ("c", c), ("cm", cm)):
        mdd, dur = path_stats(x)
        dn = math.sqrt(sum(min(v, 0.0) ** 2 for v in x) / n)
        out[name] = {"ret_ann": 252.0 * sum(x) / n, "tot": sum(x), "sr": sharpe_pop(x),
                     "sortino": math.nan if dn == 0 else 252.0 * (sum(x) / n) / (math.sqrt(252.0) * dn),
                     "mdd": mdd, "mdd_dur": dur, "worst252": worst_window(x), "cvar1": cvar(x)}
    out["dsr"] = out["m"]["sr"] - out["c"]["sr"]
    if hac and n >= 60:
        d, se, L = hac_dsr(m, c)
        out.update(hac_dsr=d, hac_se=se, hac_L=L, p_one=1.0 - norm_cdf(d / se) if se > 0 else math.nan)
    ms_ = [ms["ret"][i] for i in idx]
    cs_ = [cs["ret"][i] for i in idx]
    out["dsr_stress"] = sharpe_pop(ms_) - sharpe_pop(cs_)
    ex = [mb["exp"][i] for i in idx]
    ws = [mb["w"][i] for i in idx]
    out["exp_entry"], out["exp_max"], out["exp_mean"] = ex[0], max(ex), sum(ex) / n
    out["share_cap"] = sum(1 for v in ws if v >= CAP_W - 1e-9) / n
    capd = [m[j] for j in range(n) if ws[j] >= CAP_W - 1e-9]
    out["worst_day_at_cap"] = min(capd) if capd else math.nan
    out["cost_ann"] = 252.0 * sum(mb["cost"][i] for i in idx) / n
    # recovery: from the managed trough in this period, sessions until the window-cumulative path regains its prior peak
    allm = mb["ret"]
    zi = [i for i, d in enumerate(mb["d8"]) if zone(d) == z]
    cum, peak = 0.0, 0.0
    cums, peaks = {}, {}
    for i in zi:
        cum += allm[i]
        peak = max(peak, cum)
        cums[i], peaks[i] = cum, peak
    trough = min(idx, key=lambda i: (cums[i], i))
    target = peaks[trough]
    rec = math.nan
    for i in zi:
        if i > trough and cums[i] >= target - 1e-12:
            rec = float(i - trough)
            break
    out["recovery_sessions"] = rec
    return out


def analyse(res: dict) -> dict:
    A = res["arms"]
    mb, cb = A[0].series, A[1].series
    k_by_zone = {}
    for z in ("W1", "W2"):
        ii = [i for i, d in enumerate(mb["d8"]) if zone(d) == z]
        if len(ii) > 1:
            m = [mb["ret"][i] for i in ii]
            c = [cb["ret"][i] for i in ii]
            sd = lambda x: math.sqrt(max(sum(v * v for v in x) / len(x) - (sum(x) / len(x)) ** 2, 0.0))
            k_by_zone[z] = sd(m) / sd(c) if sd(c) > 0 else math.nan
        else:
            k_by_zone[z] = math.nan
    out = {"periods": {}, "k": k_by_zone}
    for i, (name, s, e) in enumerate(PERIODS):
        pm = period_metrics(res, s, e, k_by_zone, hac=i < 3)
        if pm:
            out["periods"][name] = pm
    # hypothetical -20% overnight gap at the session of maximum exposure (primary managed, base)
    if mb["exp"]:
        j = max(range(len(mb["exp"])), key=lambda i: (mb["exp"][i], -i))
        loss = 0.20 * mb["exp"][j] * PRIMARY_CAP
        post = mb["eq"][j] - loss
        out["gap20"] = {"d8": mb["d8"][j], "exp": mb["exp"][j], "post_equity_pct": 100.0 * post / PRIMARY_CAP,
                        "margin_breach": post < 0.08 * mb["exp"][j] * 0.8 * PRIMARY_CAP, "ruin": post <= 0}
    cap_tbl = []
    for a in A[4:]:
        for z in ("W1", "W2"):
            st = a.stats[z]
            n = st["n"]
            if n < 2:
                continue
            mu = st["s1"] / n
            sd = math.sqrt(max(st["s2"] / n - mu * mu, 0.0))
            cap_tbl.append({"cap": a.cap, "route": a.route, "zone": z, "n": n, "ret_ann": 252 * mu,
                            "sr": math.nan if sd == 0 else math.sqrt(252) * mu / sd, "mdd": st["mdd"],
                            "cost_ann": 252 * st["cost"] / a.cap / n, "err": st["err"] / n, "cE": st["cE"] / n, "cM": st["cM"] / n,
                            "maxC": st["maxC"], "maxMargin": st["maxMargin"], "forced": st["forced"], "ruined": a.ruined,
                            "liq": st["liq"]})
    out["capital"] = cap_tbl
    return out


# ---------- deterministic synthetic bars (identical generator in Pine) ----------
def synthetic(start: date = date(2021, 3, 1), end: date = date(2025, 12, 31)) -> list[Bar]:
    """Weekday calendar; LCG uniforms (exact in float64); volatility regimes (calm / volatile / normal, 120 sessions each), a -6%
    shock every 211 sessions and one -45% crash at session 1150 (exercises margin cuts and ruin), quarterly rolls (raw = adjusted + a growing offset), one near-zero-volume day. Index points."""
    seed = 12345.0
    def u():
        nonlocal seed
        seed = (seed * 9301.0 + 49297.0) % 233280.0
        return seed / 233280.0
    bars, d, k = [], start, 0
    p, off = 4000.0, 0.0
    while d <= end:
        if d.weekday() < 5:
            d8 = d.year * 10000 + d.month * 100 + d.day
            reg = (k // 120) % 3
            vol_regime = 0.004 if reg == 0 else (0.012 if reg == 1 else 0.007)
            shock = -0.45 if k == 1150 else (-0.06 if k % 211 == 150 else 0.0)
            z = (u() + u() + u() + u() - 2.0) * 1.7320508075688772
            r = 0.0003 + vol_regime * z + shock
            o = p * (1.0 + 0.25 * vol_regime * (u() - 0.5))
            p = p * (1.0 + r)
            if k % 63 == 62:
                off += 12.5
            vol = 5.0 if 400 <= k < 410 else 200000.0
            bars.append(Bar(d8, fround(o / TICK) * TICK, fround(p / TICK) * TICK, fround((p + off) / TICK) * TICK, vol))
            k += 1
        d += timedelta(days=1)
    return bars


# ---------- parity fingerprint (the Pine self-test computes the same) ----------
NAN = -999.0


def _f(x) -> float:
    return NAN if x is None or (isinstance(x, float) and math.isnan(x)) else float(x)


def fingerprint(res: dict, an: dict) -> dict:
    ints: list[float] = [res["est_n"], res["rolls"]["W1"], res["rolls"]["W2"], res["est_days"]["W1"], res["est_days"]["GAP"],
                         res["est_days"]["W2"]]
    flts: list[float] = []
    for name, _, _ in PERIODS:
        pm = an["periods"].get(name)
        if pm is None:
            ints += [0, 0, 0]
            continue
        ints += [pm["n"], pm["first"], pm["last"]]
        flts += [pm["m"]["sr"], pm["c"]["sr"], pm["dsr"], pm.get("hac_se", NAN), pm["m"]["mdd"], pm["cm"]["mdd"],
                 pm["m"]["mdd_dur"], pm["m"]["worst252"], pm["m"]["cvar1"], pm["m"]["sortino"], pm["exp_entry"], pm["exp_max"],
                 pm["exp_mean"], pm["share_cap"], pm["worst_day_at_cap"], pm["cost_ann"], pm["recovery_sessions"],
                 pm["dsr_stress"], pm["m"]["ret_ann"], pm["cm"]["ret_ann"], pm["k"]]
    g = an.get("gap20")
    flts += [g["exp"], g["post_equity_pct"]] if g else [NAN, NAN]
    for a in res["arms"][4:]:
        for z in ("W1", "W2"):
            st = a.stats[z]
            n = st["n"]
            ints += [n, st["forced"], st["liq"], 1 if a.ruined else 0, st["maxC"]]
            if n >= 2:
                mu = st["s1"] / n
                sd = math.sqrt(max(st["s2"] / n - mu * mu, 0.0))
                flts += [252 * mu, NAN if sd == 0 else math.sqrt(252) * mu / sd, st["mdd"], 252 * st["cost"] / a.cap / n,
                         st["err"] / n, st["cE"] / n, st["cM"] / n, st["maxMargin"]]
    flts = [_f(x) for x in flts]
    I1 = sum(float(v) * (i + 1) for i, v in enumerate(ints))
    F1 = sum(v * (1.0 + (i % 7) * 0.1) for i, v in enumerate(flts))
    F2 = sum(v * (1.0 + (i % 11) * 0.01) for i, v in enumerate(flts))
    return {"n_int": len(ints), "I1": I1, "n_flt": len(flts), "F1": F1, "F2": F2}
