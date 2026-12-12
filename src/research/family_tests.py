"""B3: family-wise tests of a selection process, NumPy only and read-only.

`arch` is not installed, and no package was added. These tests answer whether the best of a family is better than
luck, given that it was picked from the family.

- **cscv_pbo:** probability of backtest overfitting by combinatorially symmetric cross-validation (Bailey, Borwein,
  López de Prado & Zhu 2017). The period rows are split into S blocks. In every half/half split, the configuration that
  is best in sample is ranked out of sample. PBO is the share of splits where that configuration falls in the bottom
  half out of sample.
- **reality_check / spa:** White (2000) reality check and Hansen (2005) SPA (consistent recentering), with a
  Politis–Romano stationary bootstrap. H0: no configuration has a positive mean.
- **stepm:** Romano–Wolf (2005) stepwise multiple testing on the same bootstrap. It returns the configurations whose
  positive mean survives family-wise error control.

Inputs are a (T periods x N configurations) array of per-period returns on a common calendar. NaN is treated as 0:
the configuration was flat that period.
"""
from __future__ import annotations

import itertools
import math
from typing import Dict, List, Optional, Sequence

import numpy as np


def _clean(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=float)
    return np.where(np.isnan(m), 0.0, m)


def _sharpe(x: np.ndarray) -> np.ndarray:
    sd = x.std(axis=0, ddof=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(sd > 0, x.mean(axis=0) / sd, 0.0)


def cscv_pbo(matrix: np.ndarray, s: int = 16, max_splits: int = 20000, seed: int = 7) -> Dict:
    m = _clean(matrix)
    t, n = m.shape
    if n < 2:
        raise ValueError("needs at least 2 configurations")
    s = min(s, t - t % 2)
    s -= s % 2
    if s < 4:
        raise ValueError("too few periods for CSCV")
    blocks = np.array_split(np.arange(t), s)
    combos = list(itertools.combinations(range(s), s // 2))
    if len(combos) > max_splits:
        rng = np.random.default_rng(seed)
        combos = [combos[i] for i in rng.choice(len(combos), max_splits, replace=False)]
    logits, degr = [], []
    for c in combos:
        is_idx = np.concatenate([blocks[i] for i in c])
        oos_idx = np.concatenate([blocks[i] for i in range(s) if i not in c])
        sr_is, sr_oos = _sharpe(m[is_idx]), _sharpe(m[oos_idx])
        best = int(np.argmax(sr_is))
        rank = (sr_oos < sr_oos[best]).sum() + 0.5 * ((sr_oos == sr_oos[best]).sum() - 1) + 1   # 1..n
        w = rank / (n + 1)
        logits.append(math.log(w / (1 - w)))
        degr.append((sr_is[best], sr_oos[best]))
    lg = np.array(logits)
    d = np.array(degr)
    slope = float(np.polyfit(d[:, 0], d[:, 1], 1)[0]) if len(d) > 2 and d[:, 0].std() > 0 else None
    return {"pbo": float((lg <= 0).mean()), "splits": len(combos), "blocks": s, "configs": n, "periods": t,
            "median_logit": float(np.median(lg)), "oos_sharpe_of_is_best_mean": float(d[:, 1].mean()),
            "is_oos_slope": slope, "prob_oos_loss_of_is_best": float((d[:, 1] < 0).mean())}


def stationary_bootstrap_indices(t: int, reps: int, mean_block: float, rng: np.random.Generator) -> np.ndarray:
    p = 1.0 / mean_block
    idx = np.empty((reps, t), dtype=np.int64)
    idx[:, 0] = rng.integers(0, t, reps)
    new = rng.random((reps, t)) < p
    jumps = rng.integers(0, t, (reps, t))
    for k in range(1, t):
        idx[:, k] = np.where(new[:, k], jumps[:, k], (idx[:, k - 1] + 1) % t)
    return idx


def _boot_means(m: np.ndarray, reps: int, mean_block: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = m.shape[0]
    out = np.empty((reps, m.shape[1]))
    chunk = 200
    for start in range(0, reps, chunk):
        k = min(chunk, reps - start)
        idx = stationary_bootstrap_indices(t, k, mean_block, rng)
        out[start:start + k] = m[idx].mean(axis=1)
    return out


def reality_check_spa(matrix: np.ndarray, reps: int = 2000, mean_block: Optional[float] = None, seed: int = 11) -> Dict:
    m = _clean(matrix)
    t, n = m.shape
    mb = mean_block or max(2.0, round(t ** (1 / 3), 1))
    mu = m.mean(axis=0)
    bm = _boot_means(m, reps, mb, seed)
    # White RC: max over k of sqrt(T) * mean, centred at the sample means
    rc_stat = math.sqrt(t) * mu.max()
    rc_null = math.sqrt(t) * (bm - mu).max(axis=1)
    # Hansen SPA (consistent): studentised; a configuration whose mean is clearly negative keeps that mean in the null
    # (g = mean if sqrt(T) mean / omega <= -sqrt(2 log log T), else 0), so poor models do not inflate the p-value
    omega = np.sqrt(t) * (bm - mu).std(axis=0, ddof=1)
    omega = np.where(omega > 0, omega, np.inf)
    spa_stat = max(0.0, float((math.sqrt(t) * mu / omega).max()))
    thresh = -np.sqrt(2 * math.log(math.log(t))) * omega / math.sqrt(t) if t > 15 else -np.inf * np.ones(n)
    mu_c = np.where(mu <= thresh, mu, 0.0)
    z = math.sqrt(t) * (bm - mu + mu_c) / omega
    spa_null = np.maximum(0.0, z.max(axis=1))
    return {"configs": n, "periods": t, "mean_block": mb, "reps": reps,
            "best_mean": float(mu.max()), "best_index": int(mu.argmax()),
            "reality_check_p": float((rc_null >= rc_stat).mean()), "spa_p": float((spa_null >= spa_stat).mean())}


def stepm(matrix: np.ndarray, alpha: float = 0.05, reps: int = 2000, mean_block: Optional[float] = None, seed: int = 13) -> Dict:
    m = _clean(matrix)
    t, n = m.shape
    mb = mean_block or max(2.0, round(t ** (1 / 3), 1))
    mu = m.mean(axis=0)
    bm = _boot_means(m, reps, mb, seed)
    sd = np.sqrt(t) * (bm - mu).std(axis=0, ddof=1)
    sd = np.where(sd > 0, sd, np.inf)
    stat = math.sqrt(t) * mu / sd
    active = list(range(n))
    rejected: List[int] = []
    while active:
        null = (math.sqrt(t) * (bm[:, active] - mu[active]) / sd[active]).max(axis=1)
        crit = float(np.quantile(null, 1 - alpha))
        new = [k for k in active if stat[k] > crit]
        if not new:
            break
        rejected += new
        active = [k for k in active if k not in new]
    return {"configs": n, "alpha": alpha, "rejected_positive_mean": sorted(rejected)}
