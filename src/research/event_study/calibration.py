"""Probability-forecast evaluation and calibration (validation step 5, owner approved 2026-11-18).

Scores: Brier, Brier skill against a reference forecast, log loss, accuracy. Calibration: quantile-bin reliability table
(the binning of the verified gold F1 evaluator), logistic calibration slope, Spiegelhalter's z test, Murphy decomposition on
fixed bins, and a session-cluster interval for the Brier skill. Comparison of two forecasts: Diebold-Mariano with Newey-West
variance, reused from `src/backtest/gold/f1_eval.py` (verified, not edited).

Acceptance (tests/test_power_and_calibration.py): exact reproduction of the gold F1 validation direction metrics from its
saved predictions; Murphy identity; Spiegelhalter size near 5% for a calibrated forecaster and power against an
overconfident one; a base-rate forecaster has Brier skill near 0.
"""
from __future__ import annotations

import numpy as np
from scipy.stats import norm

from src.backtest.gold.f1_eval import dm_one_sided  # noqa: F401  (reused, verified)

EPS = 1e-12


def brier(p, y) -> float:
    p, y = np.asarray(p, float), np.asarray(y, float)
    return float(((p - y) ** 2).mean())


def brier_skill(p, y, p_ref) -> float:
    return float(1 - brier(p, y) / brier(p_ref, y))


def log_loss(p, y) -> float:
    p, y = np.asarray(p, float), np.asarray(y, float)
    return float(-np.mean(y * np.log(p + EPS) + (1 - y) * np.log(1 - p + EPS)))


def reliability(p, y, bins: int = 5) -> list[dict]:
    """Quantile bins of the forecast (as the F1 evaluator): mean forecast vs observed rate per bin, with a Wilson interval."""
    p, y = np.asarray(p, float), np.asarray(y, float)
    q = np.quantile(p, np.linspace(0, 1, bins + 1))
    b = np.clip(np.searchsorted(q[1:-1], p, "right"), 0, bins - 1)
    out = []
    for k in range(bins):
        m = b == k
        if m.any():
            n, s = int(m.sum()), float(y[m].sum())
            z, ph = 1.959964, s / n
            c = (ph + z * z / (2 * n)) / (1 + z * z / n)
            h = z * np.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / (1 + z * z / n)
            out.append({"bin": k, "n": n, "mean_p": float(p[m].mean()), "up_rate": float(y[m].mean()), "wilson95": [round(c - h, 4), round(c + h, 4)]})
    return out


def calibration_slope(p, y) -> float | None:
    """Slope of the logistic regression of the outcome on the forecast's logit (1 = calibrated spread; < 1 overconfident)."""
    from sklearn.linear_model import LogisticRegression
    p, y = np.asarray(p, float), np.asarray(y, float)
    if len(set(y)) < 2:
        return None
    logit = np.log(np.clip(p, EPS, 1 - EPS) / np.clip(1 - p, EPS, 1))
    return float(LogisticRegression(C=1e6, max_iter=1000).fit(logit.reshape(-1, 1), y).coef_[0][0])


def spiegelhalter(p, y) -> dict:
    """Spiegelhalter's z for calibration (H0: every forecast equals its event probability)."""
    p, y = np.asarray(p, float), np.asarray(y, float)
    num = float(((y - p) * (1 - 2 * p)).sum())
    den = float(np.sqrt((((1 - 2 * p) ** 2) * p * (1 - p)).sum()))
    z = num / den if den > 0 else 0.0
    return {"z": z, "p_two_sided": float(2 * norm.sf(abs(z)))}


def murphy(p, y, edges=(0, .1, .2, .3, .4, .5, .6, .7, .8, .9, 1.0000001)) -> dict:
    """Brier = reliability - resolution + uncertainty on fixed bins. Exact when forecasts are constant within each bin;
    otherwise a within-bin variance term remains and is reported."""
    p, y = np.asarray(p, float), np.asarray(y, float)
    n, ybar = len(p), float(y.mean())
    b = np.digitize(p, edges[1:-1])
    rel = res = within = 0.0
    for k in np.unique(b):
        m = b == k
        pk, ok, nk = float(p[m].mean()), float(y[m].mean()), int(m.sum())
        rel += nk * (pk - ok) ** 2
        res += nk * (ok - ybar) ** 2
        within += float(((p[m] - pk) ** 2).sum()) + 2 * float(((p[m] - pk) * (pk - y[m])).sum())
    out = {"brier": brier(p, y), "reliability": rel / n, "resolution": res / n, "uncertainty": ybar * (1 - ybar), "within_bin": within / n}
    out["identity_error"] = out["brier"] - (out["reliability"] - out["resolution"] + out["uncertainty"] + out["within_bin"])
    return out


def brier_skill_cluster_ci(p, y, p_ref, clusters, draws: int = 2000, seed: int = 11) -> list:
    """Percentile 95% interval of the Brier skill, resampling whole clusters (sessions or blocks)."""
    p, y, r, c = (np.asarray(v) for v in (p, y, p_ref, clusters))
    ids = np.unique(c)
    lm = np.array([((p[c == k] - y[c == k]) ** 2).sum() for k in ids])
    lr = np.array([((r[c == k] - y[c == k]) ** 2).sum() for k in ids])
    idx = np.random.default_rng(seed).integers(0, len(ids), size=(draws, len(ids)))
    s = 1 - lm[idx].sum(axis=1) / lr[idx].sum(axis=1)
    return [round(float(np.quantile(s, .025)), 6), round(float(np.quantile(s, .975)), 6)]


def evaluate(p, y, references: dict, *, clusters=None, lags: int = 5) -> dict:
    """Full report for one probability forecast against named reference forecasts."""
    p, y = np.asarray(p, float), np.asarray(y, float)
    out = {"n": len(p), "base_rate": float(y.mean()), "brier": brier(p, y), "log_loss": log_loss(p, y),
           "accuracy": float(((p > .5) == (y == 1)).mean()), "reliability": reliability(p, y), "calibration_slope": calibration_slope(p, y),
           "spiegelhalter": spiegelhalter(p, y), "murphy": murphy(p, y), "references": {}}
    for name, r in references.items():
        r = np.asarray(r, float)
        row = {"brier": brier(r, y), "brier_skill": brier_skill(p, y, r),
               "dm_one_sided": dm_one_sided((r - y) ** 2, (p - y) ** 2, lags)}
        if clusters is not None:
            row["brier_skill_cluster_ci95"] = brier_skill_cluster_ci(p, y, r, clusters)
        out["references"][name] = row
    return out
