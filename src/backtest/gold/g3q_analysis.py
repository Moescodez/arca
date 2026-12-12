"""GOLD-G3-QUIET-SPEC-v1 statistics and verdict: pure functions, unit tested, fixed before the run."""

from __future__ import annotations

import numpy as np

from src.backtest.gold import f1s_analysis as fa

SEED = 20261105
PRIMARY_DRAWS = 100_000
BENCH_DRAWS = 10_000
BOOT_DRAWS = 10_000
MIN_TRADES = 300


def random_day_p(quiet_r, all_r, seed=SEED, draws=BENCH_DRAWS) -> float:
    """One-sided: share of random same-size subsets of all trades whose mean is at least the quiet mean ((b+1)/(B+1))."""
    q, a = np.asarray(quiet_r, float), np.asarray(all_r, float)
    if len(q) == 0 or len(a) < len(q):
        return float("nan")
    rng = np.random.default_rng(seed)
    means = np.array([a[rng.choice(len(a), size=len(q), replace=False)].mean() for _ in range(draws)])
    return float(((means >= q.mean() - 1e-12).sum() + 1) / (draws + 1))


def separation_p(quiet_r, other_r, seed=SEED, draws=BENCH_DRAWS) -> float:
    """One-sided permutation of the quiet label: share of shuffles whose quiet-minus-other difference is at least the observed."""
    q, o = np.asarray(quiet_r, float), np.asarray(other_r, float)
    if len(q) == 0 or len(o) == 0:
        return float("nan")
    pooled, n = np.concatenate([q, o]), len(q)
    obs = q.mean() - o.mean()
    rng = np.random.default_rng(seed)
    hits = 0
    for _ in range(draws):
        p = rng.permutation(pooled)
        hits += (p[:n].mean() - p[n:].mean()) >= obs - 1e-12
    return float((hits + 1) / (draws + 1))


def primary(quiet_stress_r) -> dict:
    x = np.asarray(quiet_stress_r, float)
    return {"n": int(len(x)), "mean_r": float(x.mean()) if len(x) else None, "sd_r": float(x.std(ddof=1)) if len(x) > 1 else None,
            "p_one_sided": fa.sign_flip_p(x, seed=SEED, draws=PRIMARY_DRAWS), "ci95": fa.bootstrap_ci(x, seed=SEED, draws=BOOT_DRAWS)}


def verdict(n: int, p_primary: float, p_random: float, base_mean: float, frozen_survived: bool) -> str:
    if n < MIN_TRADES:
        return "INCONCLUSIVE_SAMPLE"
    core = p_primary < 0.05 and p_random < 0.05 and base_mean > 0
    if core and frozen_survived:
        return "EDGE_CONFIRMED"
    if core:
        return "EDGE_SUPPORTED_ACCOUNT_RISK"
    return "NOT_CONFIRMED"


def describe(trades: list[dict], stress_per_contract: float) -> dict:
    """Phase 4 measures for a set of ledger trades."""
    if not trades:
        return {"n": 0}
    r = np.array([t["net_r"] for t in trades])
    rs = np.array([fa.stress_r(t, stress_per_contract) for t in trades])
    net = np.array([t["net_pnl"] for t in trades])
    wins, losses = net[net > 0], net[net <= 0]
    mins = np.array([(np.datetime64(t["exit_time"][:19]) - np.datetime64(t["entry_time"][:19])).astype("timedelta64[m]").astype(int) for t in trades])
    mfe = np.array([t.get("replay_mfe_points", np.nan) for t in trades], float)
    pts = np.array([t["direction"] * (t["exit"] - t["entry"]) for t in trades])
    capture = pts[(mfe > 0) & (pts > 0)] / mfe[(mfe > 0) & (pts > 0)]
    by_year: dict[str, list] = {}
    for t, x in zip(trades, rs):
        by_year.setdefault(t["session"][:4], []).append(float(x))
    return {"n": int(len(r)), "net_usd": float(net.sum()), "expectancy_usd": float(net.mean()), "mean_r_base": float(r.mean()), "mean_r_stress": float(rs.mean()),
            "win_rate": float((net > 0).mean()), "avg_win_usd": float(wins.mean()) if len(wins) else None, "avg_loss_usd": float(losses.mean()) if len(losses) else None,
            "profit_factor": float(wins.sum() / -losses.sum()) if losses.sum() < 0 else None,
            "r_quantiles_stress": {q: float(np.percentile(rs, q)) for q in (1, 5, 25, 50, 75, 95, 99)},
            "max_drawdown_r_stress": fa.max_drawdown(rs), "max_drawdown_usd": fa.max_drawdown(net),
            "median_minutes_held": float(np.median(mins)), "mean_minutes_held": float(mins.mean()),
            "median_profit_capture_winners": float(np.median(capture)) if len(capture) else None,
            "exit_reasons": {k: int(v) for k, v in zip(*np.unique([t["exit_reason"] for t in trades], return_counts=True))},
            "by_year_stress": {y: {"n": len(v), "mean_r": float(np.mean(v))} for y, v in sorted(by_year.items())}}
