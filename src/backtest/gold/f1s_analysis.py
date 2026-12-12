"""GOLD-F1S-EXITS: signal geometry for k, the two arms, and the frozen statistics. Pure functions where possible.

Everything here follows docs/xauusd/F1S_EXITS_PREREGISTRATION_DRAFT.md and src/backtest/gold/f1s_spec.py.
"""

from __future__ import annotations

import math
from collections import Counter

import numpy as np

from src.backtest.gold import f1s_exits as fx, replay_gold as rg, session_hypotheses as hy

SEED = 20261104
PERMUTATIONS = 100_000
BOOTSTRAPS = 10_000


# --- k: signal geometry only (no orders, fills or exits are simulated) ----------------------------------------------
def signal_geometry(data: rg.GoldMinuteData, hid: str, evaluation: list[str]) -> list[dict]:
    """Every signal the frozen hypothesis emits on the clock, with its planned entry and planned stop. The strategy is
    driven minute by minute exactly as the engine drives it, but nothing is executed, so no outcome exists."""
    cls = rg.make_strategy(hid, "causal", None)
    strat = cls({"id": f"GEOMETRY-{hid}"}, evaluation)
    out = []
    for i in range(data.n):
        sig = strat.on_minute(data.bar(i), lambda *a, **k: None)
        if sig is not None:
            out.append({"session": sig["session"], "direction": sig["direction"], "signal_time": sig["signal_time"],
                        "limit": sig["limit"], "stop": sig["stop"], "distance": sig["direction"] * (sig["limit"] - sig["stop"])})
    return out


def k_from(geometry: list[dict], provider) -> tuple[float, list[dict]]:
    """Median of planned stop distance / forecast range over signals with a forecast, to 3 significant figures."""
    rows = [{**g, "f_hat": provider.forecasts[g["session"]]["expected_range"]} for g in geometry if g["session"] in provider.forecasts]
    ratios = [r["distance"] / r["f_hat"] for r in rows]
    med = float(np.median(ratios))
    return float(f"{med:.3g}"), rows


# --- the two arms ----------------------------------------------------------------------------------------------------
def run_arm(data, evaluation, arm: str, provider, k: float, account_mode: str):
    if arm == "O":
        return rg.GoldReplayEngine(data, "G3", evaluation, "causal", account_mode=account_mode).run(), None
    rules = fx.ForecastScaledExits(hy.G3, provider, k)
    eng = rg.GoldReplayEngine(data, "G3", evaluation, "causal", account_mode=account_mode, rules=rules, strategy_id=rules.ID).run()
    return eng, rules


# --- statistics ------------------------------------------------------------------------------------------------------
def sign_flip_p(diffs, seed=SEED, draws=PERMUTATIONS) -> float:
    """One-sided (mean > 0) sign-flip permutation p. Exact enumeration up to 20 values, else Monte Carlo with (b+1)/(B+1)."""
    x = np.asarray(diffs, dtype=float)
    n = len(x)
    if n == 0:
        return float("nan")
    obs = x.mean()
    if n <= 20:
        signs = np.array([[1 if (i >> j) & 1 else -1 for j in range(n)] for i in range(2 ** n)])
        return float(np.mean((signs * x).mean(axis=1) >= obs - 1e-12))
    rng = np.random.default_rng(seed)
    signs = rng.choice([-1.0, 1.0], size=(draws, n))
    return float(((signs * x).mean(axis=1) >= obs - 1e-12).sum() + 1) / (draws + 1)


def bootstrap_ci(diffs, seed=SEED, draws=BOOTSTRAPS) -> list[float]:
    x = np.asarray(diffs, dtype=float)
    if len(x) == 0:
        return [float("nan"), float("nan")]
    rng = np.random.default_rng(seed)
    means = x[rng.integers(0, len(x), size=(draws, len(x)))].mean(axis=1)
    return [float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))]


def max_drawdown(series) -> float:
    cum, peak, dd = 0.0, 0.0, 0.0
    for v in series:
        cum += v
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    return float(dd)


def stress_r(t, stress_per_contract: float) -> float:
    return (t["net_pnl"] - stress_per_contract * t["quantity"]) / t["initial_risk_usd"]


def paired(o_trades, v_trades, forecast_sessions: set, stress_per_contract: float) -> dict:
    """Pair by session (G3 trades at most once a session). Primary set: sessions with a forecast where both arms filled."""
    o = {t["session"]: t for t in o_trades}
    v = {t["session"]: t for t in v_trades}
    both = sorted(s for s in o.keys() & v.keys() if s in forecast_sessions)
    d_base = [v[s]["net_r"] - o[s]["net_r"] for s in both]
    d_stress = [stress_r(v[s], stress_per_contract) - stress_r(o[s], stress_per_contract) for s in both]
    o_r, v_r = [o[s]["net_r"] for s in both], [v[s]["net_r"] for s in both]
    v_stress = [stress_r(v[s], stress_per_contract) for s in both]
    o_stress = [stress_r(o[s], stress_per_contract) for s in both]

    def summary(rs):
        rs = np.asarray(rs, dtype=float)
        wins, losses = rs[rs > 0], rs[rs <= 0]
        return {"n": int(len(rs)), "mean_r": float(rs.mean()) if len(rs) else None, "win_rate": float((rs > 0).mean()) if len(rs) else None,
                "profit_factor_r": float(wins.sum() / -losses.sum()) if losses.sum() < 0 else None,
                "sharpe_per_trade": float(rs.mean() / rs.std(ddof=1)) if len(rs) > 1 and rs.std(ddof=1) > 0 else None,
                "max_drawdown_r": max_drawdown(rs)}

    return {"sessions": both, "n_paired": len(both),
            "primary": {"mean_diff_r": float(np.mean(d_base)) if both else None, "p_one_sided": sign_flip_p(d_base), "ci95": bootstrap_ci(d_base)},
            "stress": {"mean_diff_r": float(np.mean(d_stress)) if both else None, "p_one_sided": sign_flip_p(d_stress), "ci95": bootstrap_ci(d_stress)},
            "secondary_v_stress_vs_zero": {"mean_r": float(np.mean(v_stress)) if both else None, "p_one_sided": sign_flip_p(v_stress)},
            "arm_O": {"base": summary(o_r), "stress": summary(o_stress)}, "arm_V": {"base": summary(v_r), "stress": summary(v_stress)},
            "unpaired": {"only_O": sorted(s for s in o.keys() - v.keys() if s in forecast_sessions),
                         "only_V": sorted(s for s in v.keys() - o.keys() if s in forecast_sessions)},
            "exit_reasons": {"O": dict(Counter(o[s]["exit_reason"] for s in both)), "V": dict(Counter(v[s]["exit_reason"] for s in both))}}


def stage_d_gate(p: dict) -> str:
    ok = (p["n_paired"] > 0 and p["primary"]["mean_diff_r"] > 0 and p["stress"]["mean_diff_r"] > 0
          and p["arm_V"]["base"]["max_drawdown_r"] <= p["arm_O"]["base"]["max_drawdown_r"])
    return "PROCEED_TO_CONFIRMATION" if ok else "CLOSED_NO_IMPROVEMENT"


def stage_c_verdict(p: dict, v_frozen_survived: bool, n_required: int = 80) -> str:
    if p["n_paired"] < n_required:
        return "INCONCLUSIVE_SAMPLE"
    improved = p["primary"]["p_one_sided"] < 0.05 and p["arm_V"]["base"]["max_drawdown_r"] <= p["arm_O"]["base"]["max_drawdown_r"]
    if not improved:
        return "NOT_CONFIRMED"
    if p["secondary_v_stress_vs_zero"]["p_one_sided"] < 0.05 and v_frozen_survived:
        return "EDGE_CONFIRMED"
    return "IMPROVEMENT_CONFIRMED"


def finite(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))
