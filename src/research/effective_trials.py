"""B2: effective number of independent trials, from the B1 store, feeding the deflated Sharpe ratio (read-only).

Trials share instruments, dates and rules, so their returns are correlated, and the raw trial count overstates how many
independent chances to get lucky there were. Two estimators are reported, from a correlation matrix of daily R:

1. **Eigenvalue participation ratio:** N_eff = (sum of eigenvalues)^2 / (sum of squared eigenvalues). It equals N when
   the trials are uncorrelated and 1 when they are identical.
2. **Hierarchical clusters:** average linkage on the distance sqrt((1 - rho) / 2), cut at rho = 0.5. This follows the
   clustering idea of López de Prado (2018, 2019), simplified: the cut is fixed instead of chosen by silhouette.

Pairs with fewer than `min_overlap` common active days get rho = 0. Trials on different dates are different samples,
and that choice is flagged in the output. Negative eigenvalues from this pairwise matrix are clipped to 0.
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence

import numpy as np


def correlation(matrix: np.ndarray, min_overlap: int = 60) -> Dict:
    n = matrix.shape[1]
    rho = np.eye(n)
    low = 0
    for i in range(n):
        for j in range(i + 1, n):
            ok = ~np.isnan(matrix[:, i]) & ~np.isnan(matrix[:, j])
            if ok.sum() < min_overlap:
                low += 1
                continue
            a, b = matrix[ok, i], matrix[ok, j]
            if a.std() == 0 or b.std() == 0:
                continue
            rho[i, j] = rho[j, i] = float(np.corrcoef(a, b)[0, 1])
    return {"rho": rho, "pairs_below_overlap": low, "pairs": n * (n - 1) // 2}


def participation_ratio(rho: np.ndarray) -> float:
    w = np.clip(np.linalg.eigvalsh(rho), 0, None)
    return float(w.sum() ** 2 / (w ** 2).sum()) if (w ** 2).sum() > 0 else float("nan")


def cluster_count(rho: np.ndarray, rho_cut: float = 0.5) -> int:
    from scipy.cluster.hierarchy import fcluster, linkage
    from scipy.spatial.distance import squareform
    n = rho.shape[0]
    if n < 2:
        return n
    d = np.sqrt(np.clip((1 - rho) / 2, 0, 1))
    np.fill_diagonal(d, 0)
    z = linkage(squareform(d, checks=False), method="average")
    return int(fcluster(z, t=math.sqrt((1 - rho_cut) / 2), criterion="distance").max())


def effective_n(matrix: np.ndarray, min_overlap: int = 60) -> Dict:
    c = correlation(matrix, min_overlap)
    n = matrix.shape[1]
    return {"n_trials": n, "eigen_participation": participation_ratio(c["rho"]), "clusters_rho_0_5": cluster_count(c["rho"]),
            "pairs_below_overlap_treated_independent": c["pairs_below_overlap"], "pairs": c["pairs"],
            "min_overlap_days": min_overlap}


def scaled_programme_n(programme_trials: int, stored_n: int, stored_eff: float) -> Optional[float]:
    """An estimate only: applies the stored subset's N_eff / N ratio to the programme count."""
    if not stored_n:
        return None
    return programme_trials * stored_eff / stored_n
