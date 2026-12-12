"""F1 models and forecast evaluation: fitting, Diebold-Mariano with Newey-West variance, Holm, Brier, calibration."""

from __future__ import annotations

import math

import numpy as np
from scipy.stats import norm, spearmanr
from sklearn.linear_model import LogisticRegression

from src.backtest.gold.f1_features import DIRECTION_FEATURES, MAGNITUDE_FEATURES


def fit(dev_rows: list) -> dict:
    X = np.array([[r[f] for f in DIRECTION_FEATURES] for r in dev_rows])
    y = np.array([r["y_dir"] for r in dev_rows])
    mu, sd = X.mean(axis=0), X.std(axis=0, ddof=0)
    Z = (X - mu) / sd
    lr = LogisticRegression(C=1.0, max_iter=1000).fit(Z, y)
    b3 = LogisticRegression(C=1.0, max_iter=1000).fit(Z[:, :1], y)
    H = np.column_stack([np.ones(len(dev_rows))] + [[r[f] for r in dev_rows] for f in MAGNITUDE_FEATURES])
    ym = np.array([r["y_mag"] for r in dev_rows])
    beta = np.linalg.lstsq(H, ym, rcond=None)[0]
    lnf4 = np.log([r["f4_atr_ratio"] for r in dev_rows])
    return {"n_dev": len(dev_rows), "dir_mean": mu.tolist(), "dir_sd": sd.tolist(), "dir_coef": lr.coef_[0].tolist(), "dir_intercept": float(lr.intercept_[0]),
            "b3_coef": float(b3.coef_[0][0]), "b3_intercept": float(b3.intercept_[0]), "dev_up_rate": float(y.mean()),
            "mag_beta": beta.tolist(), "m1_mean": float(ym.mean()), "m3_c": float((ym - lnf4).mean())}


def predict(c: dict, rows: list) -> dict:
    X = np.array([[r[f] for f in DIRECTION_FEATURES] for r in rows])
    Z = (X - np.array(c["dir_mean"])) / np.array(c["dir_sd"])
    sig = lambda v: 1 / (1 + np.exp(-v))
    H = np.column_stack([np.ones(len(rows))] + [[r[f] for r in rows] for f in MAGNITUDE_FEATURES])
    return {"p_model": sig(Z @ np.array(c["dir_coef"]) + c["dir_intercept"]), "p_B1": np.full(len(rows), 0.5),
            "p_B2": np.full(len(rows), c["dev_up_rate"]), "p_B3": sig(Z[:, 0] * c["b3_coef"] + c["b3_intercept"]),
            "mag_model": H @ np.array(c["mag_beta"]), "mag_M1": np.full(len(rows), c["m1_mean"]),
            "mag_M2": np.array([r["h1"] for r in rows]), "mag_M3": np.log([r["f4_atr_ratio"] for r in rows]) + c["m3_c"]}


def newey_west_var(x: np.ndarray, lags: int = 5) -> float:
    x = x - x.mean()
    n = len(x)
    v = float(x @ x) / n
    for k in range(1, lags + 1):
        w = 1 - k / (lags + 1)
        v += 2 * w * float(x[k:] @ x[:-k]) / n
    return v / n


def dm_one_sided(loss_base: np.ndarray, loss_model: np.ndarray, lags: int = 5) -> dict:
    d = loss_base - loss_model
    var = newey_west_var(d, lags)
    stat = float(d.mean() / math.sqrt(var)) if var > 0 else 0.0
    return {"mean_loss_diff": float(d.mean()), "dm_stat": stat, "p_one_sided": float(1 - norm.cdf(stat))}


def holm(ps: dict) -> dict:
    items = sorted(ps.items(), key=lambda kv: kv[1])
    out, running = {}, 0.0
    for rank, (k, p) in enumerate(items):
        running = max(running, min(1.0, p * (len(items) - rank)))
        out[k] = running
    return out


def evaluate(rows: list, pred: dict) -> dict:
    y_mag, y_dir = np.array([r["y_mag"] for r in rows]), np.array([r["y_dir"] for r in rows])
    se = {k: (pred[k] - y_mag) ** 2 for k in ("mag_model", "mag_M1", "mag_M2", "mag_M3")}
    mag_dm = {b: dm_one_sided(se[f"mag_{b}"], se["mag_model"]) for b in ("M1", "M2", "M3")}
    mag_holm = holm({b: v["p_one_sided"] for b, v in mag_dm.items()})
    r2 = 1 - se["mag_model"].sum() / se["mag_M1"].sum()
    mz = np.polyfit(pred["mag_model"], y_mag, 1)
    p0 = np.array([r["p0"] for r in rows])
    mag = {"n": len(rows), "mse": {k: float(v.mean()) for k, v in se.items()}, "mae_log": {k: float(np.abs(pred[k] - y_mag).mean()) for k in se},
           "mae_usd_per_contract_model": float(np.abs(np.exp(pred["mag_model"]) * p0 - np.exp(y_mag) * p0).mean() * 10),
           "r2_oos_vs_M1": float(r2), "dm": mag_dm, "holm": mag_holm, "mincer_zarnowitz": {"slope": float(mz[0]), "intercept": float(mz[1])},
           "spearman": float(spearmanr(pred["mag_model"], y_mag).statistic),
           "by_ann": {str(a): {"n": int((np.array([r["ann"] for r in rows]) == a).sum()),
                               "mse_model": float(se["mag_model"][np.array([r["ann"] for r in rows]) == a].mean()) if (np.array([r["ann"] for r in rows]) == a).any() else None,
                               "mse_M2": float(se["mag_M2"][np.array([r["ann"] for r in rows]) == a].mean()) if (np.array([r["ann"] for r in rows]) == a).any() else None}
                      for a in (0, 1)}}
    mag["verdict"] = ("MAGNITUDE_SKILL_DEMONSTRATED" if all(p < 0.05 for p in mag_holm.values()) and r2 > 0 else "MAGNITUDE_SKILL_NOT_DEMONSTRATED")
    brier = {k: (pred[k] - y_dir) ** 2 for k in ("p_model", "p_B1", "p_B2", "p_B3")}
    dir_dm = {b: dm_one_sided(brier[f"p_{b}"], brier["p_model"]) for b in ("B1", "B2", "B3")}
    dir_holm = holm({b: v["p_one_sided"] for b, v in dir_dm.items()})
    bss = 1 - brier["p_model"].mean() / brier["p_B2"].mean()
    eps = 1e-12
    q = np.quantile(pred["p_model"], [0, .2, .4, .6, .8, 1])
    bins = np.clip(np.searchsorted(q[1:-1], pred["p_model"], "right"), 0, 4)
    reliability = [{"bin": int(b), "n": int((bins == b).sum()), "mean_p": float(pred["p_model"][bins == b].mean()), "up_rate": float(y_dir[bins == b].mean())}
                   for b in range(5) if (bins == b).any()]
    logit = np.log(np.clip(pred["p_model"], eps, 1 - eps) / np.clip(1 - pred["p_model"], eps, 1))
    cal = LogisticRegression(C=1e6, max_iter=1000).fit(logit.reshape(-1, 1), y_dir) if len(set(y_dir)) > 1 else None
    direction = {"n": len(rows), "up_rate": float(y_dir.mean()), "ties": int(sum(r["tie"] for r in rows)), "brier": {k: float(v.mean()) for k, v in brier.items()},
                 "brier_skill_vs_B2": float(bss), "accuracy": float(((pred["p_model"] > 0.5) == (y_dir == 1)).mean()),
                 "log_loss_model": float(-np.mean(y_dir * np.log(pred["p_model"] + eps) + (1 - y_dir) * np.log(1 - pred["p_model"] + eps))),
                 "dm": dir_dm, "holm": dir_holm, "reliability": reliability, "calibration_slope": float(cal.coef_[0][0]) if cal else None}
    direction["verdict"] = ("DIRECTION_SKILL_DEMONSTRATED" if all(p < 0.05 for p in dir_holm.values()) and bss > 0 else "DIRECTION_SKILL_NOT_DEMONSTRATED")
    return {"magnitude": mag, "direction": direction}
