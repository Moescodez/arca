"""Pre-registered evaluation of the six MNQ-C1 forward trials (`FORWARD_PROTOCOL_C1.md` section 5). Deterministic.

Fixed before any forward evaluation session exists, and pinned by hash in FORWARD_CONFIG.json (via `forward.SOURCES`):

- **Unit:** a closed trade of an evaluation session. Net R = net P&L / initial risk, where initial risk is
  (|fill - stop| + slippage ticks) x tick value x quantity + round-trip fees: the frozen engine's `net_r`.
- **Primary (H1):** the primary arm's (2R, 1 tick) mean net R per trade > 0. One-sided 95% lower bound from a
  session-clustered bootstrap (sessions resampled with replacement, their trades pooled), B = 20,000, seed 20261110.
- **Control (H2):** the primary arm beats the random control on mean net P&L per evaluation session (no-trade sessions
  count as 0), same sessions paired, one-sided 95% lower bound of the difference > 0.
- **Costs (H3):** the 3-tick stress arm's total net P&L > 0.
- **Support** requires H1, H2 and H3 together (intersection-union: no alpha inflation), at least 250 primary trades,
  and no account failure (an MLL halt) on the primary arm. Secondary R:R arms are reported with Holm-adjusted
  bootstrap p-values and carry no promotion weight.
- **Labels:** INSUFFICIENT_SAMPLE (< 100 trades), INTERIM (100-249; no claim either way), FUTILITY_FLAG (at the 50
  and 100 trade looks: mean net R <= -0.10, or the primary no better than the control; non-binding), ACCOUNT_FAILED,
  SUPPORTED, NOT_SUPPORTED (250+ trades and any condition unmet), DURATION_EXHAUSTED (24 months without 250 trades).
Cumulative P&L alone never makes a label: SUPPORTED needs the bounds, the control and the stress condition.
"""
from __future__ import annotations

import math
from datetime import date

import numpy as np

SEED = 20261110
BOOTSTRAP = 20_000
ALPHA = 0.05
MIN_JUDGEMENT_TRADES = 100
SUPPORT_TRADES = 250
FUTILITY_LOOKS = (50, 100)
FUTILITY_MEAN_R = -0.10
MAX_MONTHS = 24
# The three registered verdicts. Every other label (INSUFFICIENT_SAMPLE, INTERIM, DURATION_EXHAUSTED, with or
# without a futility flag) is INSUFFICIENT_EVIDENCE: no claim either way.
VERDICTS = {"SUPPORTED": "SUPPORTED_EDGE", "NOT_SUPPORTED": "NO_SUPPORTED_EDGE", "ACCOUNT_FAILED": "NO_SUPPORTED_EDGE"}


def trade_rows(report: dict, arm: str, slip_ticks: int, tick_value_cents: int, sessions: list[str]) -> list[dict]:
    """Closed trades of evaluation sessions with the frozen net R. `sessions` maps entry times to session dates."""
    out = []
    for t in report["arms"][arm]["trades"]:
        if t["exit_kind"] == "OPEN":
            continue
        day = t["session"]
        if day not in sessions:
            continue
        risk = (abs(t["entry_fill"] - t["stop"]) + slip_ticks) * tick_value_cents * t["quantity"] + t["fees_cents"]
        out.append({"session": day, "net_cents": t["net_cents"], "net_r": t["net_cents"] / risk})
    return out


def _cluster_bootstrap(values_by_session: list[list[float]], rng) -> np.ndarray:
    """Pooled mean of the trades in n sessions drawn with replacement, B times (vectorised, same draws as a loop)."""
    n = len(values_by_session)
    sums = np.array([sum(g) for g in values_by_session], dtype=float)
    counts = np.array([len(g) for g in values_by_session], dtype=float)
    picks = rng.integers(0, n, (BOOTSTRAP, n))
    return sums[picks].sum(axis=1) / counts[picks].sum(axis=1)


def _mean_pooled(groups: list[list[float]]) -> float:
    flat = [x for g in groups for x in g]
    return float(np.mean(flat)) if flat else float("nan")


def mean_r_test(trades: list[dict], sessions: list[str], seed: int = SEED) -> dict:
    groups = [[t["net_r"] for t in trades if t["session"] == s] for s in sessions]
    groups = [g for g in groups if g]                     # clusters are sessions that traded
    if len(groups) < 2:
        return {"trades": len(trades), "mean_net_r": None, "lower_95": None, "p_one_sided": None}
    draws = _cluster_bootstrap(groups, np.random.default_rng(seed))
    mean = _mean_pooled(groups)
    return {"trades": len(trades), "mean_net_r": mean, "lower_95": float(np.quantile(draws, ALPHA)),
            "p_one_sided": float((1 + np.sum(draws <= 0)) / (1 + len(draws)))}


def control_test(primary: list[dict], control: list[dict], sessions: list[str], seed: int = SEED) -> dict:
    """Paired session difference in net P&L per evaluation session (no-trade sessions are 0 on either side)."""
    diff = [sum(t["net_cents"] for t in primary if t["session"] == s) -
            sum(t["net_cents"] for t in control if t["session"] == s) for s in sessions]
    if len(diff) < 2:
        return {"sessions": len(diff), "mean_diff_cents": None, "lower_95": None}
    rng = np.random.default_rng(seed + 1)
    arr = np.array(diff, dtype=float)
    draws = arr[rng.integers(0, len(arr), (BOOTSTRAP, len(arr)))].mean(axis=1)
    return {"sessions": len(diff), "mean_diff_cents": float(arr.mean()), "lower_95": float(np.quantile(draws, ALPHA)),
            "p_one_sided": float((1 + np.sum(draws <= 0)) / (1 + len(draws)))}


def holm(pvalues: dict) -> dict:
    items = sorted((p, k) for k, p in pvalues.items() if p is not None)
    out, running, m = {}, 0.0, len(items)
    for i, (p, k) in enumerate(items):
        running = max(running, min(1.0, (m - i) * p))
        out[k] = running
    return out


def evaluate(*, primary: list[dict], control: list[dict], stress: list[dict], secondaries: dict,
             sessions: list[str], primary_halted: str | None, first_session: str | None, today: date) -> dict:
    """The label and every statistic. `sessions` are the evaluation sessions processed so far."""
    n = len(primary)
    h1 = mean_r_test(primary, sessions)
    h2 = control_test(primary, control, sessions)
    h3 = {"trades": len(stress), "net_cents": sum(t["net_cents"] for t in stress)}
    sec = {k: mean_r_test(v, sessions) for k, v in secondaries.items()}
    holm_p = holm({k: v["p_one_sided"] for k, v in {"R2": h1, **sec}.items()})
    months = None
    if first_session:
        d0 = date.fromisoformat(first_session)
        months = (today.year - d0.year) * 12 + today.month - d0.month
    futility = []
    for look in FUTILITY_LOOKS:
        if n >= look:
            head = primary[:look]
            mean_head = float(np.mean([t["net_r"] for t in head]))
            sess_head = sorted({t["session"] for t in head})
            ctrl_head = [t for t in control if t["session"] <= sess_head[-1]]
            diff = (sum(t["net_cents"] for t in head) - sum(t["net_cents"] for t in ctrl_head))
            futility.append({"look": look, "mean_net_r": mean_head, "primary_minus_control_cents": diff,
                             "flag": mean_head <= FUTILITY_MEAN_R or diff <= 0})
    if primary_halted:
        label = "ACCOUNT_FAILED"
    elif n < MIN_JUDGEMENT_TRADES:
        label = "DURATION_EXHAUSTED" if months is not None and months >= MAX_MONTHS else "INSUFFICIENT_SAMPLE"
    elif n < SUPPORT_TRADES:
        label = "DURATION_EXHAUSTED" if months is not None and months >= MAX_MONTHS else "INTERIM"
    else:
        ok = (h1["lower_95"] is not None and h1["lower_95"] > 0 and h2["lower_95"] is not None and h2["lower_95"] > 0
              and h3["net_cents"] > 0)
        label = "SUPPORTED" if ok else "NOT_SUPPORTED"
    if label in ("INSUFFICIENT_SAMPLE", "INTERIM") and any(f["flag"] for f in futility):
        label += "+FUTILITY_FLAG"
    return {"verdict": VERDICTS.get(label, "INSUFFICIENT_EVIDENCE"), "label": label, "primary_trades": n, "evaluation_sessions": len(sessions), "months_elapsed": months,
            "H1_mean_net_r": h1, "H2_vs_control": h2, "H3_stress": h3, "secondary": sec, "holm_adjusted_p": holm_p,
            "futility_looks": futility,
            "rules": {"seed": SEED, "bootstrap": BOOTSTRAP, "alpha_one_sided": ALPHA,
                      "min_judgement_trades": MIN_JUDGEMENT_TRADES, "support_trades": SUPPORT_TRADES,
                      "futility_mean_r": FUTILITY_MEAN_R, "max_months": MAX_MONTHS},
            "note": "Forward paper on simulated fills. SUPPORTED is evidence for positive expectancy under this "
                    "protocol, not proof; C1 was selected from 40 development configurations."}


def finite(x) -> bool:
    return x is not None and isinstance(x, float) and math.isfinite(x)
