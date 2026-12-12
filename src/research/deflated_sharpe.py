"""Deflated Sharpe Ratio reporting (owner request 2026-11-24). Read-only statistics; no registry writes, no runs.

Bailey and Lopez de Prado (2014), "The Deflated Sharpe Ratio": the probability that a strategy's true Sharpe ratio
exceeds the best Sharpe one would expect from N independent trials of pure noise, allowing for non-normal returns.

All Sharpe ratios here are PER OBSERVATION (per trade or per period), never annualised, so n and SR use the same unit.

    psr(sr, n, skew, kurt, sr_ref)       Probabilistic Sharpe Ratio: P(true SR > sr_ref)
    expected_max_sr(n_trials, sr_var)    expected maximum SR across n_trials noise strategies
    dsr(returns, n_trials, sr_var=None)  PSR against that expected maximum
    min_track_record_length(...)         observations needed for PSR to reach 1 - alpha

Limitations (also in docs/research/DEFLATED_SHARPE_METHOD.md):
- N is the number of INDEPENDENT trials. Arca's trials are correlated, so the effective N is smaller than the count;
  report DSR at both the family count and the programme count (an upper bound) and say which is used.
- DSR only corrects for trials that were recorded. Unrecorded variants make it optimistic.
- sr_var (the dispersion of Sharpe ratios across the trials) is rarely known. Without it, the null sampling variance
  1/(n-1) is used, which is a stated assumption, not a measurement.
- It is a significance statement about past data, not a forecast, and it does not test execution realism.
"""
from __future__ import annotations

import math
from statistics import NormalDist
from typing import Any, Dict, Iterable, List, Optional

EULER_GAMMA = 0.5772156649015329
_N = NormalDist()


def moments(returns: Iterable[float]) -> Dict[str, float]:
    x = [float(r) for r in returns]
    n = len(x)
    if n < 3:
        raise ValueError("at least 3 observations are needed")
    mean = sum(x) / n
    var = sum((r - mean) ** 2 for r in x) / (n - 1)
    if var <= 0:
        raise ValueError("returns have zero variance")
    sd = math.sqrt(var)
    m2 = sum((r - mean) ** 2 for r in x) / n
    skew = (sum((r - mean) ** 3 for r in x) / n) / m2 ** 1.5
    kurt = (sum((r - mean) ** 4 for r in x) / n) / m2 ** 2          # non-excess kurtosis (normal = 3)
    return {"n": n, "mean": mean, "sd": sd, "sr": mean / sd, "skew": skew, "kurt": kurt}


def _sr_sd(sr: float, n: int, skew: float, kurt: float) -> float:
    inner = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    if inner <= 0:
        raise ValueError("non-normality adjustment is not positive for these moments")
    return math.sqrt(inner / (n - 1))


def psr(sr: float, n: int, skew: float = 0.0, kurt: float = 3.0, sr_ref: float = 0.0) -> float:
    return _N.cdf((sr - sr_ref) / _sr_sd(sr, n, skew, kurt))


def expected_max_sr(n_trials: int, sr_var: float) -> float:
    if n_trials < 1 or sr_var < 0:
        raise ValueError("n_trials >= 1 and sr_var >= 0 are required")
    if n_trials == 1:
        return 0.0
    return math.sqrt(sr_var) * ((1 - EULER_GAMMA) * _N.inv_cdf(1 - 1 / n_trials)
                                + EULER_GAMMA * _N.inv_cdf(1 - 1 / (n_trials * math.e)))


def min_track_record_length(sr: float, skew: float = 0.0, kurt: float = 3.0, sr_ref: float = 0.0, alpha: float = 0.05) -> Optional[float]:
    if sr <= sr_ref:
        return None
    inner = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    return 1 + inner * (_N.inv_cdf(1 - alpha) / (sr - sr_ref)) ** 2


def dsr(returns: Iterable[float], n_trials: int, sr_var: Optional[float] = None, *, trial_basis: str = "stated") -> Dict[str, Any]:
    m = moments(returns)
    assumed = sr_var is None
    var = 1 / (m["n"] - 1) if assumed else float(sr_var)
    sr_star = expected_max_sr(n_trials, var)
    return {"observations": m["n"], "sharpe_per_observation": round(m["sr"], 6), "skew": round(m["skew"], 4),
            "kurtosis": round(m["kurt"], 4), "n_trials": n_trials, "trial_basis": trial_basis,
            "sr_variance_across_trials": var, "sr_variance_assumed_null": assumed,
            "expected_max_sr_from_noise": round(sr_star, 6),
            "psr_vs_zero": round(psr(m["sr"], m["n"], m["skew"], m["kurt"], 0.0), 6),
            "deflated_sharpe_ratio": round(psr(m["sr"], m["n"], m["skew"], m["kurt"], sr_star), 6),
            "min_track_record_vs_noise_max": min_track_record_length(m["sr"], m["skew"], m["kurt"], sr_star),
            "reading": "DSR is the probability that the true Sharpe exceeds the best expected from noise across n_trials. "
                       "Values below 0.95 do not establish an edge. It is not a forecast.",
            "limitations": ["trials are correlated, so effective N is smaller than the count",
                            "only recorded trials are corrected for",
                            "sr_variance is an assumption when not measured" if assumed else "sr_variance supplied by the caller",
                            "past data only; execution realism is not tested"]}


def report_at_counts(returns: List[float], counts: Dict[str, int], sr_var: Optional[float] = None) -> Dict[str, Any]:
    """DSR at several trial counts (for example family and programme), so the choice of N is visible."""
    return {basis: dsr(returns, n, sr_var, trial_basis=basis) for basis, n in counts.items()}
