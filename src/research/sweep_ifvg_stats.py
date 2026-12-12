"""Frozen statistics for MNQ-SWEEP-IFVG-v1 (docs/research/sweep_ifvg/SPEC_v1.json, sections hypotheses/statistics/verdict_rule).

Pure functions over engine trade ledgers: nothing here reads data or changes a decision. Synthetic tests in
tests/test_sweep_ifvg_stats.py.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

import numpy as np
import pandas as pd

from src.research.event_study.inference import cluster_mean_ci, sign_flip_p

ALPHA = 0.05
MIN_B_TRADES = 60
BOOT = 10_000
SEED = 2341
MLL = 2000.0
FRESH_END = "2011-11-18"


def rows(trades: list[dict]) -> pd.DataFrame:
    if not trades:
        return pd.DataFrame(columns=["session", "net_r", "net_pnl", "quantity", "fees", "initial_risk_usd"])
    df = pd.DataFrame(trades)
    df["entry_ts"] = pd.to_datetime(df.entry_time.map(lambda s: pd.Timestamp(s).tz_convert("America/New_York")))
    df["exit_ts"] = pd.to_datetime(df.exit_time.map(lambda s: pd.Timestamp(s).tz_convert("America/New_York")))
    df["year"] = df.session.str[:4]
    df["hour"] = df.entry_ts.dt.hour
    df["hold_min"] = (df.exit_ts - df.entry_ts).dt.total_seconds() / 60 + 1
    df["stop_points"] = df.entry - df.initial_stop
    df["target_hit"] = df.exit_reason.str.startswith("TARGET")
    return df


def max_drawdown(pnl: pd.Series) -> float:
    eq = pnl.cumsum()
    return float((eq.cummax().clip(lower=0) - eq).max()) if len(eq) else 0.0


def summary(df: pd.DataFrame) -> dict[str, Any]:
    n = len(df)
    if n == 0:
        return {"trades": 0}
    r, p = df.net_r.astype(float), df.net_pnl.astype(float)
    win, loss = df[p > 0], df[p <= 0]
    gross_loss = -p[p < 0].sum()
    streak = worst = 0
    for x in p:
        streak = streak + 1 if x < 0 else 0
        worst = max(worst, streak)
    return {"trades": n, "sessions_with_trades": int(df.session.nunique()), "win_rate": float((p > 0).mean()),
            "avg_winner_r": float(win.net_r.mean()) if len(win) else None, "avg_loser_r": float(loss.net_r.mean()) if len(loss) else None,
            "mean_net_r": float(r.mean()), "sd_net_r": float(r.std(ddof=1)) if n > 1 else None,
            "mean_over_sd": float(r.mean() / r.std(ddof=1)) if n > 1 and r.std(ddof=1) > 0 else None,
            "net_pnl": float(p.sum()), "gross_pnl": float(df.gross_pnl.sum()), "fees": float(df.fees.sum()),
            "profit_factor": float(p[p > 0].sum() / gross_loss) if gross_loss > 0 else None,
            "max_drawdown_usd": max_drawdown(p), "worst_losing_streak": worst,
            "mean_r_cluster_ci95": cluster_mean_ci(r.to_numpy(), df.session.to_numpy(), draws=2000, seed=SEED),
            "target_hit_rate": float(df.target_hit.mean()), "exit_reasons": dict(Counter(df.exit_reason)),
            "fill_kinds": dict(Counter(df.get("fill_kind", pd.Series(dtype=str)))),
            "hold_minutes_mean": float(df.hold_min.mean()), "hold_minutes_median": float(df.hold_min.median()),
            "stop_points_quantiles": {q: float(df.stop_points.quantile(q)) for q in (.1, .25, .5, .75, .9)},
            "contracts_quantiles": {q: float(df.quantity.quantile(q)) for q in (.1, .25, .5, .75, .9)},
            "contracts_max": int(df.quantity.max()), "ambiguous_stop_target": int(df.ambiguous_stop_target.sum()),
            "by_year": {y: {"trades": len(g), "mean_net_r": float(g.net_r.mean()), "net_pnl": float(g.net_pnl.sum())} for y, g in df.groupby("year")},
            "by_entry_hour": {int(h): {"trades": len(g), "mean_net_r": float(g.net_r.mean())} for h, g in df.groupby("hour")}}


def fee_sensitivity(df: pd.DataFrame, factor: float = 2.0) -> dict:
    if df.empty:
        return {"trades": 0}
    extra = (factor - 1) * df.fees
    r = (df.net_pnl - extra) / df.initial_risk_usd
    return {"fee_factor": factor, "mean_net_r": float(r.mean()), "net_pnl": float((df.net_pnl - extra).sum())}


def gross_cushion_r(df: pd.DataFrame) -> float | None:
    return float((df.gross_pnl / df.initial_risk_usd).mean()) if len(df) else None


def mll_fit(sessions: list[dict], mll: float = MLL) -> dict:
    """Frozen Topstep 50K research value: EOD trailing MLL $2,000 from session closes. Count breaches; restart after each."""
    breaches, eq, peak, days, start = [], 0.0, 0.0, 0, None
    for s in sessions:
        start = start or s["session"]
        eq += s["net_pnl"]
        days += 1
        if eq <= peak - mll + 1e-9:
            breaches.append({"session": s["session"], "days_from_start": days, "from": start})
            eq = peak = 0.0
            days, start = 0, None
        peak = max(peak, eq)
    return {"mll_usd": mll, "breaches": len(breaches), "breach_list": breaches[:20], "sessions": len(sessions)}


def control_p(arm_mean: float, rep_means: list[float]) -> float:
    reps = [m for m in rep_means if m is not None and not math.isnan(m)]
    return (1 + sum(m >= arm_mean - 1e-12 for m in reps)) / (1 + len(reps)) if reps else math.nan


def diff_bootstrap_p(b: pd.DataFrame, a: pd.DataFrame, draws: int = BOOT, seed: int = SEED) -> dict:
    """One-sided p for mean R(B) - mean R(A) > 0: resample sessions (shared clusters) with replacement."""
    if b.empty or a.empty:
        return {"difference": None, "p": math.nan, "ci95": [None, None]}
    sessions = sorted(set(b.session) | set(a.session))
    pos = {s: k for k, s in enumerate(sessions)}
    def sums(df):
        s, c = np.zeros(len(sessions)), np.zeros(len(sessions))
        for sess, g in df.groupby("session"):
            s[pos[sess]] += g.net_r.sum()
            c[pos[sess]] += len(g)
        return s, c
    bs, bc = sums(b)
    as_, ac = sums(a)
    idx = np.random.default_rng(seed).integers(0, len(sessions), size=(draws, len(sessions)))
    with np.errstate(invalid="ignore", divide="ignore"):
        d = bs[idx].sum(1) / bc[idx].sum(1) - as_[idx].sum(1) / ac[idx].sum(1)
    d = d[np.isfinite(d)]
    obs = float(b.net_r.mean() - a.net_r.mean())
    return {"difference": obs, "p": float((np.count_nonzero(d <= 0) + 1) / (len(d) + 1)),
            "ci95": [float(np.quantile(d, .025)), float(np.quantile(d, .975))]}


def holm(ps: dict[str, float], alpha: float = ALPHA) -> dict[str, dict]:
    items = sorted(((k, p) for k, p in ps.items()), key=lambda kv: (math.isnan(kv[1]), kv[1]))
    out, prev, m = {}, 0.0, len(items)
    for rank, (k, p) in enumerate(items):
        adj = 1.0 if math.isnan(p) else min(1.0, max(prev, p * (m - rank)))
        prev = adj
        out[k] = {"p": p, "holm_p": adj, "pass": adj < alpha}
    return out


def tests(b: pd.DataFrame, a: pd.DataFrame, cb_means: list[float], ca_means: list[float]) -> dict:
    p1 = sign_flip_p(b.net_r.to_numpy(float), b.session.to_numpy(), draws=BOOT, seed=7) if len(b) else math.nan
    p2 = control_p(float(b.net_r.mean()), cb_means) if len(b) else math.nan
    h3 = diff_bootstrap_p(b, a)
    p4 = control_p(float(a.net_r.mean()), ca_means) if len(a) else math.nan
    adj = holm({"H1": p1, "H2": p2, "H3": h3["p"], "H4": p4})
    return {"H1": {**adj["H1"], "mean_net_r": float(b.net_r.mean()) if len(b) else None},
            "H2": {**adj["H2"], "control_mean_of_means": float(np.mean(cb_means)) if cb_means else None, "replicates": len(cb_means)},
            "H3": {**adj["H3"], **{k: h3[k] for k in ("difference", "ci95")}},
            "H4": {**adj["H4"], "control_mean_of_means": float(np.mean(ca_means)) if ca_means else None, "replicates": len(ca_means)}}


def verdict(*, invalid: list[str], b_trades: int, t: dict, b_stress: dict, b_replication: dict) -> dict:
    """The frozen verdict rule. Returns the verdict and every reason it rests on."""
    if invalid:
        return {"verdict": "INVALID_TEST", "reasons": invalid}
    if b_trades < MIN_B_TRADES:
        return {"verdict": "INSUFFICIENT_EVIDENCE", "reasons": [f"Arm B discovery trades {b_trades} < {MIN_B_TRADES}"]}
    reasons, ok = [], True
    for h in ("H1", "H2", "H3"):
        if not t[h]["pass"]:
            ok = False
            reasons.append(f"{h} fails Holm (p {t[h]['p']:.4f}, Holm {t[h]['holm_p']:.4f})")
    if not b_stress.get("trades"):
        ok = False
        reasons.append("Arm B stress run has zero fills: UNTESTED")
    elif not b_stress["mean_net_r"] > 0:
        ok = False
        reasons.append(f"Arm B stress mean net R {b_stress['mean_net_r']:+.4f} <= 0")
    if not b_replication.get("trades") or not (b_replication.get("mean_net_r") or 0) > 0:
        ok = False
        reasons.append(f"Arm B replication-window mean net R not > 0 ({b_replication.get('mean_net_r')})")
    return {"verdict": "SUPPORTED_CANDIDATE" if ok else "NO_SUPPORTED_EDGE", "reasons": reasons or ["all frozen conditions met"]}


def qualification(df: pd.DataFrame, stress: pd.DataFrame, years: float) -> dict:
    """Admission gates v2 qualification figures for Arm B; reported, not gating at discovery."""
    if df.empty:
        return {}
    yearly = df.groupby("year").filter(lambda g: len(g) >= 20).groupby("year").net_pnl.sum()
    top = df.net_pnl.sort_values(ascending=False)
    k = max(1, int(math.ceil(.05 * len(df))))
    net = df.net_pnl.sum()
    return {"expectancy_ge_0.10R": float(df.net_r.mean()), "stress_ge_0.05R": float(stress.net_r.mean()) if len(stress) else None,
            "gross_cushion_ge_0.15R": gross_cushion_r(df), "mean_over_sd_ge_0.10": float(df.net_r.mean() / df.net_r.std(ddof=1)) if len(df) > 1 else None,
            "positive_year_share_ge_0.75": float((yearly > 0).mean()) if len(yearly) else None,
            "best_5pct_share_of_net_le_0.5": float(top.iloc[:k].sum() / net) if net > 0 else None,
            "trades_per_year_ge_25": len(df) / years if years > 0 else None}


def setup_frequency(log: list[dict], evaluation_sessions: list[str]) -> dict:
    status = Counter(r["status"] for r in log)
    per = Counter(r["session"] for r in log if r["status"] == "SIGNAL")
    levels = Counter(r["level_name"] for r in log if r["status"] == "SIGNAL")
    targets = Counter((r.get("target_name") or "").split("@")[0] for r in log if r["status"] == "SIGNAL")
    n = len(evaluation_sessions)
    return {"candidates_by_status": dict(status), "signals": status.get("SIGNAL", 0), "evaluation_sessions": n,
            "signals_per_session": status.get("SIGNAL", 0) / n if n else None, "sessions_with_signal": len(per),
            "by_level": dict(levels), "by_target": dict(targets)}


def stop_and_size_census(log: list[dict], risk_usd=200.0, point=2.0, tick=.25, fee=1.22, reserve=3, max_qty=50) -> dict:
    """Outcome-blind: stop distances and $200 contract counts of the signals (no fills, no exits)."""
    sig = [r for r in log if r["status"] == "SIGNAL"]
    if not sig:
        return {"signals": 0}
    risk = np.array([r["risk_points"] for r in sig])
    per = (risk + reserve * tick) * point + fee
    qty = np.minimum(max_qty, np.floor(risk_usd / per))
    rr = np.array([r["planned_r"] for r in sig])
    return {"signals": len(sig), "stop_points_quantiles": {q: float(np.quantile(risk, q)) for q in (.1, .25, .5, .75, .9)},
            "contracts_at_200_quantiles": {q: float(np.quantile(qty, q)) for q in (.1, .25, .5, .75, .9)},
            "too_wide_for_200": int((qty < 1).sum()), "at_max_qty": int((qty >= max_qty).sum()),
            "planned_r_quantiles": {q: float(np.quantile(rr, q)) for q in (.1, .5, .9)}}


def power_one_sided(n: int, effect_r: float, sd_r: float = 1.2, alpha: float = ALPHA) -> float:
    """Normal-approximation power of a one-sided mean-R test (planning only; SD 1.2R assumed for 1R-2R bracket trades)."""
    from math import erf, sqrt
    if n <= 1:
        return 0.0
    z = effect_r / (sd_r / sqrt(n)) - 1.6448536269514722
    return 0.5 * (1 + erf(z / sqrt(2)))
