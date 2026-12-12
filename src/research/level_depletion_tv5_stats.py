"""LEVEL-DEPLETION-TV5-v1 discovery statistics (protocol §C-§E; owner-approved 2026-11-18). Frozen before any outcome is read.

Input: a parsed recorder-v2 export in RESEARCH mode (scripts/tradingview/level_depletion_parity.parse): LD (real) and LP
(placebo) touch events, LS sessions and LO outcome labels (LO.q = the event's record number N). Everything here is a pure
function of that export; nothing reads market data.

Prespecified choices (all fixed here, before outcomes exist):
- Units: primary (non-confluent) LD events in complete sessions (78 five-minute bars); B1 placebo = LP events, same sessions.
- Outcome: BREAK = 1, HOLD = 0; NEITHER and CENSORED unresolved. SAME_BAR_AMBIGUOUS: excluded (primary), HOLD (bound A),
  BREAK (bound B). A classification that differs between the primary and either bound is AMBIGUITY_SENSITIVE.
- Strata: level family (PD/OR) x 30-minute clock bin ((T - 600) // 30) x causal volatility tercile (the event's ATR ranked
  against strictly earlier primary events, >= 200 needed; earlier events form a 'warm' stratum). Placebo events are ranked
  against the same real history and never extend it.
- Statistic: Cochran-Mantel-Haenszel risk difference, w_s = n1 n0 / (n1 + n0). Session-cluster bootstrap, 2,000 draws,
  seed 2341: 95% percentile interval; two-sided p from the bootstrap SE (z = RD / SE). Holm across H1-H3 at 0.05.
- SUPPORTED: Holm p < 0.05, RD >= +0.075, CI lower > 0, B1 placebo RD has the same sign, same sign in >= 5 of the 7 full
  years 2012-2018, not FRAGILE, not AMBIGUITY_SENSITIVE. CONTRADICTED: Holm p < 0.05 and RD < 0. Otherwise NOT SUPPORTED.
- Model reported alongside: logistic regression of BREAK on the condition plus covariates (touch ordinal for H2/H3,
  minutes-since-active bins 0-30/30-90/90-180/180+, minutes since the previous touch (+ missing flag), PD family,
  PD x previous-range/ATR, two-day extreme, distance from the open/ATR, volatility tercile, clock bin), SE clustered by session.
- FRAGILE (v2 §E): the sign of the condition effect differs between the primary RD and either sensitivity:
  (a) random intercept per level (session x level name), maximum likelihood with 20-node Gauss-Hermite quadrature (numpy/scipy;
      the protocol named statsmodels' BinomialBayesMixedGLM, which is not installed; same model class, stated in the report);
  (b) the CMH RD with strata further split by the |distance from open| tercile of the test's events.
- Dependence: events, sessions, levels, measured ICC_y and rho_x, m, deff = 1 + (m - 1) ICC_y rho_x, Kish ESS = n / deff.
"""
from __future__ import annotations

import bisect
import math
from collections import Counter, defaultdict

import numpy as np

BOOT, SEED, ALPHA, EFFECT = 2000, 2341, .05, .075
YEARS = [str(y) for y in range(2012, 2019)]
MIN_YEARS_SAME_SIGN = 5
TESTS = {
    "H1": (lambda e: e["k"] >= 3, lambda e: e["k"] == 1),
    "H2": (lambda e: e["speed_tercile"] == 2, lambda e: e["speed_tercile"] == 0),
    "H3": (lambda e: e["rvol_tercile"] == 2, lambda e: e["rvol_tercile"] == 0),
}
LABELS = ("BREAK", "HOLD", "SAME_BAR_AMBIGUOUS", "NEITHER", "CENSORED")
VARIANTS = {"primary": None, "ambiguous_as_hold": 0, "ambiguous_as_break": 1}


# ------------------------------------------------------------------------------------------------ preparation
def prepare(rec: dict, complete_sessions: set[str]) -> dict:
    """Attach labels and prespecified strata to real and placebo events (record order = causal order)."""
    lab = {o["q"]: o["label"] for o in rec["outcomes"]}
    allev = [dict(e, placebo=False) for e in rec["events"] if not e["confluent"]] + [dict(e, placebo=True) for e in rec["placebo_events"]]
    allev = [e for e in allev if e["session"] in complete_sessions]
    allev.sort(key=lambda e: e["seq"])
    hist: list[float] = []
    for e in allev:
        e["label"] = lab.get(e["seq"], "MISSING")
        n = len(hist)
        if n >= 200 and e["atr"] is not None:
            lo, hi = hist[n // 3], hist[2 * n // 3]
            e["vol_tercile"] = 0 if e["atr"] < lo else 2 if e["atr"] >= hi else 1
        else:
            e["vol_tercile"] = "warm"
        if not e["placebo"] and e["atr"] is not None:
            bisect.insort(hist, e["atr"])
        e["family"] = "PD" if e["level"].endswith(("PDH", "PDL")) else "OR"
        e["clock"] = (e["minute"] - 600) // 30
        e["stratum"] = (e["family"], e["clock"], e["vol_tercile"])
        e["year"] = e["session"][:4]
        e["level_id"] = e["session"] + ":" + e["level"]
    real = [e for e in allev if not e["placebo"]]
    pl = [e for e in allev if e["placebo"]]
    return {"real": real, "placebo": pl, "labels_missing": sum(e["label"] == "MISSING" for e in allev),
            "label_counts": dict(Counter(e["label"] for e in real)), "placebo_label_counts": dict(Counter(e["label"] for e in pl))}


def outcome(label: str, ambiguous):
    if label == "BREAK":
        return 1
    if label == "HOLD":
        return 0
    if label == "SAME_BAR_AMBIGUOUS":
        return ambiguous
    return None


def rows_for(events: list[dict], test: str, ambiguous=None, extra_stratum=None) -> list[tuple]:
    tr, co = TESTS[test]
    out = []
    for e in events:
        x = 1 if tr(e) else 0 if co(e) else None
        y = outcome(e["label"], ambiguous)
        if x is None or y is None:
            continue
        s = e["stratum"] if extra_stratum is None else e["stratum"] + (extra_stratum(e),)
        out.append((e["session"], s, x, y, e))
    return out


# ------------------------------------------------------------------------------------------------ CMH risk difference
def _tables(rows):
    sessions = sorted({r[0] for r in rows})
    strata = sorted({r[1] for r in rows}, key=str)
    si, ti = {s: i for i, s in enumerate(sessions)}, {s: i for i, s in enumerate(strata)}
    T = np.zeros((len(sessions), len(strata), 4))           # n1, breaks1, n0, breaks0
    for s, st, x, y, _ in rows:
        j = 0 if x == 1 else 2
        T[si[s], ti[st], j] += 1
        T[si[s], ti[st], j + 1] += y
    return T


def _rd(tab) -> float | None:
    n1, b1, n0, b0 = tab[..., 0], tab[..., 1], tab[..., 2], tab[..., 3]
    ok = (n1 > 0) & (n0 > 0)
    if not ok.any():
        return None
    w = np.where(ok, n1 * n0 / np.where(ok, n1 + n0, 1), 0)
    d = np.where(ok, b1 / np.where(n1 > 0, n1, 1) - b0 / np.where(n0 > 0, n0, 1), 0)
    return float((w * d).sum() / w.sum())


def cmh(rows, boot: int = BOOT, seed: int = SEED) -> dict:
    if not rows:
        return {"rd": None, "n": 0}
    T = _tables(rows)
    est = _rd(T.sum(0))
    rng = np.random.default_rng(seed)
    k = T.shape[0]
    draws = []
    for _ in range(boot):
        v = _rd(T[rng.integers(0, k, k)].sum(0))
        if v is not None:
            draws.append(v)
    draws = np.array(draws)
    se = float(draws.std(ddof=1)) if len(draws) > 1 else float("nan")
    p = float(math.erfc(abs(est / se) / math.sqrt(2))) if est is not None and se > 0 else 1.0
    n1 = sum(1 for r in rows if r[2] == 1)
    return {"rd": est, "se": se, "ci95": [float(np.percentile(draws, 2.5)), float(np.percentile(draws, 97.5))] if len(draws) else None,
            "p_two_sided": p, "n": len(rows), "n_treated": n1, "n_comparison": len(rows) - n1, "sessions": k,
            "break_rate_treated": float(np.mean([r[3] for r in rows if r[2] == 1])) if n1 else None,
            "break_rate_comparison": float(np.mean([r[3] for r in rows if r[2] == 0])) if len(rows) > n1 else None}


def holm(ps: dict[str, float]) -> dict[str, float]:
    order = sorted(ps, key=ps.get)
    out, run = {}, 0.0
    for i, k in enumerate(order):
        run = max(run, min(1.0, (len(order) - i) * ps[k]))
        out[k] = run
    return out


# ------------------------------------------------------------------------------------------------ models
def _design(rows, test):
    cols, X = [], []
    for _, _, x, _, e in rows:
        sa, sp = e.get("since_active"), e.get("since_prev")
        v = {"condition": x,
             "sa_30_90": 1.0 if sa is not None and 30 <= sa < 90 else 0.0, "sa_90_180": 1.0 if sa is not None and 90 <= sa < 180 else 0.0,
             "sa_180p": 1.0 if sa is not None and sa >= 180 else 0.0,
             "since_prev": (sp or 0.0) / 60.0, "since_prev_missing": 1.0 if sp is None else 0.0,
             "family_pd": 1.0 if e["family"] == "PD" else 0.0,
             "pd_prev_range_atr": (e.get("prev_range_atr") or 0.0) if e["family"] == "PD" else 0.0,
             "two_day": 1.0 if e.get("two_day") else 0.0, "dist_open_atr": e.get("dist_open_atr") or 0.0,
             "vol_1": 1.0 if e["vol_tercile"] == 1 else 0.0, "vol_2": 1.0 if e["vol_tercile"] == 2 else 0.0,
             "vol_warm": 1.0 if e["vol_tercile"] == "warm" else 0.0}
        if test != "H1":
            v["k2"] = 1.0 if e["k"] == 2 else 0.0
            v["k3p"] = 1.0 if e["k"] >= 3 else 0.0
        for c in range(1, 11):
            v[f"clock_{c}"] = 1.0 if e["clock"] == c else 0.0
        if not cols:
            cols = ["const"] + list(v)
        X.append([1.0] + [float(v[c]) for c in cols[1:]])
    X = np.array(X)
    keep = [0] + [j for j in range(1, X.shape[1]) if X[:, j].std() > 0]      # drop constant columns
    return X[:, keep], [cols[j] for j in keep]


def logit_cluster(rows, test, ridge: float = 1e-6) -> dict:
    if len(rows) < 30:
        return {"coef": None}
    X, cols = _design(rows, test)
    y = np.array([r[3] for r in rows], float)
    b = np.zeros(X.shape[1])
    for _ in range(50):
        p = 1 / (1 + np.exp(-X @ b))
        W = p * (1 - p)
        H = X.T @ (X * W[:, None]) + ridge * np.eye(len(b))
        step = np.linalg.solve(H, X.T @ (y - p) - ridge * b)
        b += step
        if np.abs(step).max() < 1e-9:
            break
    p = 1 / (1 + np.exp(-X @ b))
    Hinv = np.linalg.inv(X.T @ (X * (p * (1 - p))[:, None]) + ridge * np.eye(len(b)))
    g = defaultdict(lambda: np.zeros(len(b)))
    for i, r in enumerate(rows):
        g[r[0]] += X[i] * (y[i] - p[i])
    G = len(g)
    meat = sum(np.outer(v, v) for v in g.values()) * (G / max(G - 1, 1))
    V = Hinv @ meat @ Hinv
    j = cols.index("condition")
    se = float(math.sqrt(max(V[j, j], 0)))
    return {"coef": float(b[j]), "se_cluster_session": se, "p_two_sided": float(math.erfc(abs(b[j] / se) / math.sqrt(2))) if se > 0 else 1.0,
            "n": len(rows), "clusters": G, "covariates": cols}


def logit_random_intercept(rows, test, nodes: int = 20) -> dict:
    """Random intercept per level, ML with Gauss-Hermite quadrature."""
    from scipy.optimize import minimize
    if len(rows) < 30:
        return {"coef": None}
    X, cols = _design(rows, test)
    y = np.array([r[3] for r in rows], float)
    ids = {}
    gidx = np.array([ids.setdefault(r[4]["level_id"], len(ids)) for r in rows])
    z, wq = np.polynomial.hermite.hermgauss(nodes)
    z, wq = z * math.sqrt(2), wq / math.sqrt(math.pi)
    G = len(ids)

    def nll(theta):
        b, s = theta[:-1], math.exp(theta[-1])
        eta = (X @ b)[:, None] + s * z[None, :]
        ll = y[:, None] * eta - np.logaddexp(0, eta)               # rows x nodes
        per = np.zeros((G, nodes))
        np.add.at(per, gidx, ll)
        m = per.max(1, keepdims=True)
        return -float((m[:, 0] + np.log((np.exp(per - m) * wq).sum(1))).sum())
    start = np.zeros(X.shape[1] + 1)
    start[-1] = math.log(.5)
    res = minimize(nll, start, method="L-BFGS-B")
    j = cols.index("condition")
    return {"coef": float(res.x[j]), "sigma_level": float(math.exp(res.x[-1])), "converged": bool(res.success), "levels": G, "n": len(rows),
            "method": "ML random intercept per level, 20-node Gauss-Hermite (numpy/scipy)"}


def strength_split(events, test, ambiguous=None) -> dict:
    tr, co = TESTS[test]
    vals = sorted(abs(e.get("dist_open_atr") or 0.0) for e in events if (tr(e) or co(e)))
    if len(vals) < 3:
        return {"rd": None}
    c1, c2 = vals[len(vals) // 3], vals[2 * len(vals) // 3]
    tert = lambda e: 0 if abs(e.get("dist_open_atr") or 0.0) < c1 else 2 if abs(e.get("dist_open_atr") or 0.0) >= c2 else 1
    return cmh(rows_for(events, test, ambiguous, extra_stratum=tert), boot=200)


def dependence(rows) -> dict:
    from src.research.event_study import inference
    if len(rows) < 3:
        return {}
    x = np.array([r[2] for r in rows], float)
    y = np.array([r[3] for r in rows], float)
    s = np.array([r[0] for r in rows])
    m = float(np.mean(list(Counter(s).values())))
    icc_y, rho_x = inference.icc_binary(y, s), inference.icc_binary(x, s)
    deff = 1 + max(m - 1, 0) * max(icc_y, 0) * max(rho_x, 0)
    return {"events": len(rows), "sessions": len(set(s)), "levels": len({r[4]["level_id"] for r in rows}), "m": round(m, 3),
            "icc_y": round(float(icc_y), 4), "rho_x": round(float(rho_x), 4), "design_effect": round(deff, 4), "kish_ess": round(len(rows) / deff, 1)}


def _sign(v):
    return 0 if v is None or v == 0 else (1 if v > 0 else -1)


# ------------------------------------------------------------------------------------------------ the analysis
def analyse(prep: dict, boot: int = BOOT) -> dict:
    real, pl = prep["real"], prep["placebo"]
    per = {}
    for vname, amb in VARIANTS.items():
        per[vname] = {t: cmh(rows_for(real, t, amb), boot=boot) for t in TESTS}
        hp = holm({t: per[vname][t]["p_two_sided"] for t in TESTS})
        for t in TESTS:
            per[vname][t]["holm_p"] = hp[t]
    out = {}
    for t in TESTS:
        prim = per["primary"][t]
        rows = rows_for(real, t)
        years = {y: cmh([r for r in rows if r[4]["year"] == y], boot=0)["rd"] for y in YEARS}
        same = sum(_sign(v) == _sign(prim["rd"]) and _sign(v) != 0 for v in years.values())
        plac = cmh(rows_for(pl, t), boot=boot)
        lg, ri, ss = logit_cluster(rows, t), logit_random_intercept(rows, t), strength_split(real, t)
        fragile = _sign(prim["rd"]) == 0 or _sign(ri["coef"]) != _sign(prim["rd"]) or _sign(ss["rd"]) != _sign(prim["rd"])

        def cls(r):
            if r["rd"] is None:
                return "NOT SUPPORTED"
            if r["holm_p"] < ALPHA and r["rd"] < 0:
                return "CONTRADICTED"
            if r["holm_p"] < ALPHA and r["rd"] >= EFFECT and r["ci95"][0] > 0:
                return "SIGNIFICANT_INCREASE"
            return "NOT SUPPORTED"
        base = {v: cls(per[v][t]) for v in VARIANTS}
        amb_sensitive = len(set(base.values())) > 1
        gates = {"holm_p_lt_0.05": prim["rd"] is not None and prim["holm_p"] < ALPHA,
                 "rd_ge_7.5pp_and_ci_lower_gt_0": prim["rd"] is not None and prim["rd"] >= EFFECT and prim["ci95"][0] > 0,
                 "placebo_same_sign": _sign(plac["rd"]) == _sign(prim["rd"]) != 0,
                 "years_same_sign_ge_5_of_7": same >= MIN_YEARS_SAME_SIGN, "not_fragile": not fragile, "not_ambiguity_sensitive": not amb_sensitive}
        if base["primary"] == "CONTRADICTED":
            verdict = "CONTRADICTED"
        elif base["primary"] == "SIGNIFICANT_INCREASE" and all(gates.values()):
            verdict = "SUPPORTED"
        else:
            verdict = "NOT SUPPORTED"
        out[t] = {"verdict": verdict, "gates": gates, "primary": prim, "ambiguity_variants": {v: per[v][t] for v in VARIANTS if v != "primary"},
                  "classification_by_variant": base, "placebo_b1": plac, "years": years, "years_same_sign": same,
                  "logit_cluster": lg, "random_intercept_level": ri, "strength_tercile_split": ss, "fragile": fragile,
                  "dependence": dependence(rows),
                  "ambiguous_share": round(sum(r[4]["label"] == "SAME_BAR_AMBIGUOUS" for r in rows_for(real, t, 0)) / max(len(rows_for(real, t, 0)), 1), 4)}
    supported = [t for t in TESTS if out[t]["verdict"] == "SUPPORTED"]
    return {"tests": out, "supported": supported,
            "study_verdict": "SUPPORTED: " + ", ".join(supported) if supported else "NO_CONDITIONAL_EFFECT",
            "label_counts": prep["label_counts"], "placebo_label_counts": prep["placebo_label_counts"], "labels_missing": prep["labels_missing"]}
