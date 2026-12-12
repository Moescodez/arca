"""ARCA-LEVEL-BREAK-FORECAST-v1 Phase 0: price-control diagnostics on the QQQFLOW discovery EVENTS export.

D1: H1 and H4 under a price control (Cochran-Mantel-Haenszel over touch-bar move terciles; H1 also by close-above-L,
    H4 restricted to touches that closed above L so the comparison group is not "closed below the level").
D2: out-of-fold log-loss of a price-only logistic model against price + QQQ flow, month-block cross-validation,
    month-block bootstrap of the per-touch log-loss difference.
Definitions mirror src/research/mnq_qqqflow_analysis.py (universe = touches resolved as break B or rejection R with
DR_TOUCH present; touch threshold -0.6805). Nothing here reads prices or trades; it reads the recorder's labels.
"""
from __future__ import annotations

import math
import random
from collections import Counter
from typing import Dict, List, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import StandardScaler

from src.research import mnq_qqqflow_analysis as A

THR_TOUCH = -0.6805
FOLDS = 10
BOOT_DRAWS = 2000
SEED = 20261201
EPS = 1e-12


def load_events(rows) -> List[Dict]:
    out = []
    for t in A.pair_trades(rows):
        es, xs = A._col(t["entry"], "signal"), A._col(t["exit"], "signal")
        if not es.startswith("T|") or not xs.startswith("X|"):
            continue
        e, x = A._kv(es), A._kv(xs)
        out.append({"b": x["b"], "drt": A._f(e.get("drt")), "cd6": A._f(e.get("cd6")), "rt": A._f(e.get("rt")),
                    "cab": e.get("cab") == "1", "lv": e["lv"], "sy": e.get("sy") == "1", "s20": e.get("s20"),
                    "e200": e.get("e200"), "rv15": e.get("rv15"), "m": int(e["m"]), "d": e["d"]})
    return out


def universe(evs: Sequence[Dict]) -> List[Dict]:
    return [e for e in evs if e["b"] in ("B", "R") and e["drt"] is not None and e["rt"] is not None]


def rt_cuts(u: Sequence[Dict]) -> List[float]:
    moves = sorted(e["rt"] for e in u)
    return [moves[len(moves) // 3], moves[2 * len(moves) // 3]]


def _tercile(rt: float, cuts: Sequence[float]) -> int:
    return 0 if rt < cuts[0] else (1 if rt < cuts[1] else 2)


def mh_odds_ratio(strata) -> float | None:
    num = den = 0.0
    for ah, an, bh, bn in strata:
        n = an + bn
        if an == 0 or bn == 0:
            continue
        num += ah * (bn - bh) / n
        den += (an - ah) * bh / n
    return num / den if den > 0 else None


def d1(u: Sequence[Dict], thr: float = THR_TOUCH) -> Dict:
    cuts = rt_cuts(u)
    flow = lambda e: e["drt"] <= thr
    h1 = [A._split([e for e in u if _tercile(e["rt"], cuts) == k and e["cab"] == c], flow, lambda e: e["b"] == "B")
          for k in range(3) for c in (False, True)]
    above = [e for e in u if e["cab"]]
    h4 = [A._split([e for e in above if _tercile(e["rt"], cuts) == k], flow, lambda e: e["b"] == "R") for k in range(3)]
    return {"rt_cuts": cuts,
            "H1": {"strata": h1, "p": A.cmh(h1), "mh_or": mh_odds_ratio(h1),
                   "strata_order": "rt tercile 0..2 x close_above_L False/True; (flagged hits, n, other hits, n); hit = break"},
            "H4": {"strata": h4, "p": A.cmh(h4), "mh_or": mh_odds_ratio(h4),
                   "strata_order": "touches closing above L only; rt tercile 0..2; hit = rejection"}}


def _price_features(e: Dict) -> List[float]:
    mm = (e["m"] - 570) / 390.0
    return [e["rt"], float(e["cab"]), float(e["lv"] == "PSL"), float(e["lv"] == "ORL"), float(e["sy"]),
            float(e["s20"] == "1"), float(e["e200"] == "1"), float(e["e200"] == "na"), float(e["rv15"] == "1"),
            mm, mm * mm]


def _flow_features(e: Dict) -> List[float]:
    return [e["drt"], 0.0 if e["cd6"] is None else e["cd6"], float(e["cd6"] is None)]


def _oof_probs(X: np.ndarray, y: np.ndarray, fold: np.ndarray) -> np.ndarray:
    p = np.zeros(len(y))
    for f in np.unique(fold):
        tr, te = fold != f, fold == f
        sc = StandardScaler().fit(X[tr])
        model = LogisticRegression(C=1.0, max_iter=2000).fit(sc.transform(X[tr]), y[tr])
        p[te] = model.predict_proba(sc.transform(X[te]))[:, 1]
    return np.clip(p, EPS, 1 - EPS)


def d2(u: Sequence[Dict], folds: int = FOLDS, draws: int = BOOT_DRAWS, seed: int = SEED) -> Dict:
    months = sorted({e["d"][:6] for e in u})
    block = {m: i for i, chunk in enumerate(np.array_split(np.array(months), folds)) for m in chunk}
    y = np.array([e["b"] == "B" for e in u], dtype=int)
    fold = np.array([block[e["d"][:6]] for e in u])
    xp = np.array([_price_features(e) for e in u])
    xf = np.hstack([xp, np.array([_flow_features(e) for e in u])])
    pp, pf = _oof_probs(xp, y, fold), _oof_probs(xf, y, fold)
    llp = -(y * np.log(pp) + (1 - y) * np.log(1 - pp))
    llf = -(y * np.log(pf) + (1 - y) * np.log(1 - pf))
    delta = llp - llf                                   # > 0: flow lowers log-loss
    by_month: Dict[str, List[int]] = {}
    for i, e in enumerate(u):
        by_month.setdefault(e["d"][:6], []).append(i)
    rng = random.Random(seed)
    boots = []
    for _ in range(draws):
        idx = [i for m in (rng.choice(months) for _ in months) for i in by_month[m]]
        boots.append(float(delta[idx].mean()))
    boots.sort()
    return {"n": int(len(y)), "months": len(months), "folds": folds, "break_share": float(y.mean()),
            "logloss_price": float(llp.mean()), "logloss_flow": float(llf.mean()), "delta_mean": float(delta.mean()),
            "delta_ci95": [boots[int(0.025 * draws)], boots[int(0.975 * draws) - 1]],
            "p_one_sided": sum(b <= 0 for b in boots) / draws,
            "auc_price": float(roc_auc_score(y, pp)), "auc_flow": float(roc_auc_score(y, pf)),
            "brier_price": float(np.mean((pp - y) ** 2)), "brier_flow": float(np.mean((pf - y) ** 2))}


def analyse(evs: Sequence[Dict]) -> Dict:
    u = universe(evs)
    r1, r2 = d1(u), d2(u)
    p = {"D1_H1": r1["H1"]["p"], "D1_H4": r1["H4"]["p"], "D2": r2["p_one_sided"]}
    adj = A.holm(p)
    ok = lambda k, orr: adj[k] is not None and adj[k] < 0.05 and orr is not None and orr > 1
    d1_pass = ok("D1_H1", r1["H1"]["mh_or"]) or ok("D1_H4", r1["H4"]["mh_or"])
    d2_pass = adj["D2"] is not None and adj["D2"] < 0.05 and r2["delta_ci95"][0] > 0
    return {"counts": {"touches": len(evs), "universe": len(u)},
            "monthly_touches": dict(sorted(Counter(e["d"][:6] for e in evs).items())),
            "D1": r1, "D2": r2, "p_raw": p, "p_holm": adj,
            "d1_pass": bool(d1_pass), "d2_pass": bool(d2_pass), "proceed_to_phase1": bool(d1_pass and d2_pass)}
