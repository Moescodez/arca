"""Uncertainty under clustering and overlap (design §5). Reuses verified functions; adds effective sample size."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from src.research.advanced_price_action.stage234_common import cluster_difference, wilson  # noqa: F401  (reused, verified)

MIN_CLUSTERS = 30


def icc_binary(values: np.ndarray, clusters: np.ndarray) -> float:
    """One-way ANOVA intra-cluster correlation; 0 if not estimable."""
    df = pd.DataFrame({"y": values.astype(float), "c": clusters})
    g = df.groupby("c").y
    k, n = g.ngroups, len(df)
    if k < 2 or n <= k:
        return 0.0
    sizes = g.size().to_numpy()
    n0 = (n - (sizes ** 2).sum() / n) / (k - 1)
    msb = (g.size() * (g.mean() - df.y.mean()) ** 2).sum() / (k - 1)
    msw = ((df.y - g.transform("mean")) ** 2).sum() / (n - k)
    denom = msb + (n0 - 1) * msw
    return float(max(0.0, (msb - msw) / denom)) if denom > 0 else 0.0


def effective_sample_size(values: np.ndarray, clusters: np.ndarray) -> dict:
    """Kish design effect 1 + (m - 1) x ICC with m the mean cluster size."""
    n = len(values)
    k = len(set(clusters))
    if n == 0:
        return {"n": 0, "clusters": 0, "icc": None, "design_effect": None, "ess": 0.0}
    rho = icc_binary(np.asarray(values), np.asarray(clusters))
    m = n / max(k, 1)
    deff = 1 + (m - 1) * rho
    return {"n": n, "clusters": k, "icc": round(rho, 4), "design_effect": round(deff, 4), "ess": round(n / deff, 2)}


def overlap_ess(event_times: pd.Series, horizon: pd.Timedelta) -> int:
    """Number of non-overlapping outcome windows: greedily count an event only once the previously counted event's
    window has ended. For events every bar with an h-bar horizon this is about n / h, the analytic ESS of overlapping
    h-bar sums of independent increments."""
    count, window_end = 0, None
    for x in sorted(pd.to_datetime(event_times, utc=True)):
        if window_end is None or x >= window_end:
            count += 1
            window_end = x + horizon
    return count


def cluster_mean_ci(values: np.ndarray, clusters: np.ndarray, draws: int = 2000, seed: int = 2341) -> list:
    """Percentile 95% interval of a mean, resampling whole clusters (sessions)."""
    df = pd.DataFrame({"v": np.asarray(values, float), "c": clusters})
    g = df.groupby("c").v
    sums, counts = g.sum().to_numpy(), g.size().to_numpy()
    if len(sums) < 2:
        return [None, None]
    idx = np.random.default_rng(seed).integers(0, len(sums), size=(draws, len(sums)))
    means = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    return [round(float(np.quantile(means, .025)), 8), round(float(np.quantile(means, .975)), 8)]


def ar1_ess(n: int, phi: float) -> float:
    """Analytic effective sample size of the mean of an AR(1) series."""
    return n * (1 - phi) / (1 + phi)


def compare(group: pd.DataFrame, baseline: pd.DataFrame, metric: str, seed: int = 2341) -> dict:
    """Event-vs-baseline difference with a session-cluster bootstrap (stage234 cluster_difference, verified)."""
    if group.empty or baseline.empty:
        return {"difference": None, "cluster_bootstrap_ci95": [None, None], "bootstrap_sign_p": None, "insufficient": True}
    clusters = len(set(group.session) | set(baseline.session))
    out = cluster_difference(group, baseline, metric, seed=seed)
    out["clusters"] = clusters
    out["insufficient"] = clusters < MIN_CLUSTERS
    return out


def sign_flip_p(values: np.ndarray, clusters: np.ndarray, draws: int = 10_000, seed: int = 7) -> float:
    """One-sided p for mean > 0, flipping signs by whole cluster (respects within-cluster dependence)."""
    df = pd.DataFrame({"v": values, "c": clusters})
    sums = df.groupby("c").v.sum().to_numpy()
    n = len(values)
    if n == 0:
        return math.nan
    rng = np.random.default_rng(seed)
    null = (rng.choice([-1, 1], size=(draws, len(sums))) * sums).sum(axis=1) / n
    return float((np.count_nonzero(null >= values.mean()) + 1) / (draws + 1))
