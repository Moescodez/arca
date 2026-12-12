"""GOLD-IMOM-SPEC-v1 statistics: the fixed tests, gates and verdicts. Pure functions on per-session numbers."""

from __future__ import annotations

import math

import numpy as np

from src.backtest.gold import f1s_analysis as fa, imom_spec as spec


def norm_sf(z: float) -> float:
    return 0.5 * math.erfc(z / math.sqrt(2))


def newey_west_slope(y, x, lags=spec.NEWEY_WEST_LAGS) -> dict:
    """OLS y = a + b x with Newey-West (Bartlett) standard errors; one-sided p for b > 0 (normal approximation)."""
    y, x = np.asarray(y, float), np.asarray(x, float)
    n = len(y)
    if n < 10 or np.var(x) == 0:
        return {"n": n, "b": float("nan"), "se": float("nan"), "t": float("nan"), "p_one_sided": float("nan"), "r2": float("nan")}
    X = np.column_stack([np.ones(n), x])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    u = y - X @ beta
    xu = X * u[:, None]
    S = xu.T @ xu
    for L in range(1, lags + 1):
        w = 1 - L / (lags + 1)
        G = xu[L:].T @ xu[:-L]
        S += w * (G + G.T)
    inv = np.linalg.inv(X.T @ X)
    V = inv @ S @ inv
    se = float(math.sqrt(V[1, 1]))
    t = float(beta[1] / se) if se > 0 else float("nan")
    r2 = float(1 - (u @ u) / ((y - y.mean()) @ (y - y.mean())))
    return {"n": n, "b": float(beta[1]), "a": float(beta[0]), "se": se, "t": t, "p_one_sided": norm_sf(t), "r2": r2}


def newey_west_mean(y, lags=spec.NEWEY_WEST_LAGS) -> dict:
    y = np.asarray(y, float)
    n = len(y)
    if n < 10:
        return {"n": n, "t": float("nan"), "p_one_sided": float("nan")}
    u = y - y.mean()
    s = u @ u / n
    for L in range(1, lags + 1):
        s += 2 * (1 - L / (lags + 1)) * (u[L:] @ u[:-L]) / n
    t = float(y.mean() / math.sqrt(s / n)) if s > 0 else float("nan")
    return {"n": n, "t": t, "p_one_sided": norm_sf(t)}


def lag1_autocorrelation(y) -> float:
    y = np.asarray(y, float)
    if len(y) < 3:
        return float("nan")
    u = y - y.mean()
    return float((u[1:] @ u[:-1]) / (u @ u)) if (u @ u) > 0 else float("nan")


def holm(pvalues: dict) -> dict:
    items = sorted((p, k) for k, p in pvalues.items() if p == p)
    m, out, running = len(items), {}, 0.0
    for i, (p, k) in enumerate(items):
        running = max(running, min(1.0, (m - i) * p))
        out[k] = running
    return out


def primary(stress_net) -> dict:
    x = np.asarray(stress_net, float)
    n = len(x)
    if n == 0:
        return {"n": 0}
    sd = float(x.std(ddof=1)) if n > 1 else float("nan")
    return {"n": n, "mean_usd": float(x.mean()), "sd_usd": sd, "t": float(x.mean() / (sd / math.sqrt(n))) if n > 1 and sd > 0 else float("nan"),
            "p_one_sided": fa.sign_flip_p(x, seed=spec.SEED, draws=spec.SIGN_FLIP_DRAWS),
            "ci95": fa.bootstrap_ci(x, seed=spec.SEED, draws=spec.BOOTSTRAP_DRAWS)}


def describe(values, sessions) -> dict:
    """values: per-session net dollars per contract, in session order."""
    x = np.asarray(values, float)
    if len(x) == 0:
        return {"n": 0}
    wins, losses = x[x > 0], x[x < 0]
    years = {}
    for s, v in zip(sessions, x):
        years.setdefault(s[:4], []).append(v)
    return {"n": int(len(x)), "net_usd": float(x.sum()), "mean_usd": float(x.mean()), "win_rate": float((x > 0).mean()),
            "profit_factor": float(wins.sum() / -losses.sum()) if len(losses) and losses.sum() < 0 else None,
            "max_drawdown_usd": fa.max_drawdown(x), "quantiles_usd": {q: float(np.percentile(x, q)) for q in (1, 5, 25, 50, 75, 95, 99)},
            "by_year": {y: {"n": len(v), "net_usd": float(sum(v)), "mean_usd": float(np.mean(v))} for y, v in sorted(years.items())}}


def stage_r_verdict(n: int, b: float, p: float) -> str:
    if n < spec.MIN_SESSIONS["R_replication"]:
        return "INSUFFICIENT_SAMPLE"
    if not b > 0:
        return "NOT_REPLICATED"
    return "REPLICATED" if p < 0.05 else "CONSISTENT_NOT_SIGNIFICANT"


def concentration_gate(stress_by_session: dict) -> dict:
    years = {}
    for s, v in stress_by_session.items():
        years.setdefault(s[:4], []).append(v)
    total = sum(stress_by_session.values())
    share = {y: (sum(v) / total if total > 0 else None) for y, v in years.items()}
    positive_years = [y for y in ("2021", "2022", "2023", "2024") if y in years and np.mean(years[y]) > 0]
    ok = total > 0 and all(s is not None and s <= 0.5 for s in share.values()) and len(positive_years) >= 3
    return {"total_stress_usd": float(total), "share_by_year": share, "positive_years": positive_years, "passes": bool(ok)}


def direction_gate(raw_moves: dict, directions: dict) -> dict:
    """raw_moves: session -> (exit_raw - entry_raw) price change; strategy gross = d * move. Paired against always long / short."""
    ss = sorted(raw_moves)
    strat = np.array([directions[s] * raw_moves[s] for s in ss])
    mv = np.array([raw_moves[s] for s in ss])
    vs_long, vs_short = strat - mv, strat + mv
    out = {"n": len(ss), "mean_vs_long_points": float(vs_long.mean()) if len(ss) else None, "mean_vs_short_points": float(vs_short.mean()) if len(ss) else None,
           "p_vs_long": fa.sign_flip_p(vs_long, seed=spec.SEED, draws=spec.SIGN_FLIP_DRAWS) if len(ss) else None,
           "p_vs_short": fa.sign_flip_p(vs_short, seed=spec.SEED, draws=spec.SIGN_FLIP_DRAWS) if len(ss) else None,
           "long_share": float(np.mean([directions[s] == 1 for s in ss])) if len(ss) else None}
    out["passes"] = bool(len(ss) and vs_long.mean() > 0 and vs_short.mean() > 0)
    return out


def stage_p_verdict(*, executed: int, eligible: int, prim: dict, base_mean: float, proxy_stress_mean: float, concentration: dict,
                    direction: dict, frozen_breached: bool, assumption: dict, eta_p: float) -> dict:
    executability = executed / eligible if eligible else 0.0
    gates = {"primary_p_below_0.05": bool(prim.get("p_one_sided", 1.0) < 0.05 and prim.get("mean_usd", -1) > 0),
             "base_mean_positive": bool(base_mean > 0), "proxy_stress_mean_positive": bool(proxy_stress_mean > 0),
             "not_concentrated": bool(concentration["passes"]), "beats_always_long_and_short": bool(direction["passes"]),
             "frozen_account_not_breached": not frozen_breached}
    if not assumption["within_bounds"]:
        gates["newey_west_p_below_0.05"] = bool(assumption.get("newey_west_p", 1.0) < 0.05)
    if executability < spec.MIN_EXECUTABILITY:
        verdict = "INSUFFICIENT_EXECUTION"
    elif executed < spec.MIN_SESSIONS["P_post_publication_executed"]:
        verdict = "INSUFFICIENT_SAMPLE"
    elif all(gates.values()):
        verdict = "EDGE_CONFIRMED_HISTORICAL"
    elif eta_p < 0.05:
        verdict = "GROSS_EFFECT_NOT_ECONOMIC"
    else:
        verdict = "NO_EDGE"
    strong = verdict == "EDGE_CONFIRMED_HISTORICAL" and prim.get("t", 0) >= 3.0
    return {"verdict": verdict, "strong": strong, "gates": gates, "executability": executability, "executed": executed, "eligible": eligible}
