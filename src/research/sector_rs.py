"""ARCA-SECTOR-RS-v1 core (pure functions; frozen rules in docs/research/sector_relative_strength/SPEC_v1.json).

Cross-sectional sector relative strength at constant full exposure: top-3 sectors by trailing 126/21 return relative to
SPY versus an equal-weight sector basket, random sector selection and absolute momentum. Underlying ETF returns only.
"""
from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

import numpy as np
import pandas as pd

FORM, SKIP, TOPK = 126, 21, 3


def week_end_days(dates: pd.DatetimeIndex) -> List[pd.Timestamp]:
    iso = dates.isocalendar()
    keys = list(zip(iso.year, iso.week))
    return [d for i, d in enumerate(dates) if i + 1 == len(dates) or keys[i + 1] != keys[i]]


def schedule(dates: pd.DatetimeIndex, start: str, end: str, weeks: int) -> List[Tuple[int, int, int]]:
    """(signal index j, entry index j+1, exit index) for non-overlapping periods; exit = next rebalance's j'+1."""
    pos = {d: i for i, d in enumerate(dates)}
    start_ts, end_ts = pd.Timestamp(start), pd.Timestamp(end)
    eligible = [pos[d] for d in week_end_days(dates) if d >= start_ts and pos[d] >= FORM + SKIP]
    reb = eligible[::weeks]
    out = []
    for a, b in zip(reb, reb[1:]):
        if b + 1 < len(dates) and dates[b + 1] <= end_ts:
            out.append((a, a + 1, b + 1))
    return out


def relative_strength(prices: pd.DataFrame, sectors: Sequence[str], j: int) -> np.ndarray:
    """Uses closes up to index j - SKIP only (causal)."""
    own = prices[list(sectors)].iloc[j - SKIP].to_numpy() / prices[list(sectors)].iloc[j - SKIP - FORM].to_numpy() - 1
    spy = prices["SPY"].iloc[j - SKIP] / prices["SPY"].iloc[j - SKIP - FORM] - 1
    return own - spy, own


def top_k(rs: np.ndarray, k: int = TOPK) -> np.ndarray:
    order = sorted(range(len(rs)), key=lambda i: (-rs[i], i))  # ties broken by universe order
    w = np.zeros(len(rs))
    w[order[:k]] = 1.0 / k
    return w


def cash_return(irx: pd.Series, a: int, b: int) -> float:
    """Accrue ^IRX (percent, discount yield) as 1/252 per trading day from close a to close b."""
    daily = irx.iloc[a:b].to_numpy() / 100 / 252
    return float(np.prod(1 + daily) - 1)


def run_portfolios(weights: np.ndarray, returns: np.ndarray, cost: float, etf_mask: np.ndarray) -> np.ndarray:
    """Net per-period returns for D portfolios. weights, returns: (P, D, A) and (P, A). Turnover on drifted weights."""
    periods, draws, assets = weights.shape
    drifted = np.zeros((draws, assets))  # start in cash
    net = np.empty((periods, draws))
    for p in range(periods):
        w = weights[p]
        turnover = (np.abs(w - drifted) * etf_mask).sum(axis=1)
        gross = w @ returns[p]
        net[p] = gross - cost * turnover
        drifted = w * (1 + returns[p]) / (1 + gross)[:, None]
    return net


def stationary_bootstrap_ci(x: np.ndarray, mean_block: float, n: int, seed: int) -> Dict[str, List[float]]:
    rng = np.random.default_rng(seed)
    length = len(x)
    means = np.empty(n)
    for b in range(n):
        idx = np.empty(length, dtype=int)
        idx[0] = rng.integers(length)
        new_block = rng.random(length) < 1 / mean_block
        starts = rng.integers(length, size=length)
        for t in range(1, length):
            idx[t] = starts[t] if new_block[t] else (idx[t - 1] + 1) % length
        means[b] = x[idx].mean()
    return {"ci90": [float(np.quantile(means, .05)), float(np.quantile(means, .95))],
            "ci95": [float(np.quantile(means, .025)), float(np.quantile(means, .975))]}


def holm(pvalues: Dict[str, float]) -> Dict[str, float]:
    ordered = sorted(pvalues.items(), key=lambda kv: kv[1])
    out, running, m = {}, 0.0, len(ordered)
    for i, (k, p) in enumerate(ordered):
        running = max(running, min(1.0, (m - i) * p))
        out[k] = running
    return out
