"""Clustered statistical power for study planning (validation step 4, owner approved 2026-11-18).

Analytic normal-approximation power for a difference in proportions or means between events with and without a condition,
with the design effect that matches how the condition is assigned:

- allocation="event": the condition varies within sessions (e.g. a bar-level filter). Session effects largely cancel in the
  difference; the engine's session-cluster bootstrap (stage234 `cluster_difference`) then has a standard error close to
  the i.i.d. one, so the design effect is 1 (measured: bootstrap SE 0.022 vs i.i.d. 0.0223 at the test-1 design).
- allocation="session": the condition is constant within a session (e.g. a daily regime). Design effect 1 + (m - 1) x ICC
  (Kish), m = mean events per session, ICC on the outcome scale (`inference.icc_binary`).

Verified against the engine's own simulated power at the acceptance-test-1 design (tests/test_power_and_calibration.py).
Power statements must use effective samples (design §5); this module is the planning side of that rule.
"""
from __future__ import annotations

import math

from scipy.stats import norm


def design_effect(allocation: str, mean_cluster_size: float, icc: float) -> float:
    if allocation == "event":
        return 1.0
    if allocation == "session":
        return 1.0 + (max(mean_cluster_size, 1.0) - 1.0) * max(icc, 0.0)
    raise ValueError("allocation must be 'event' or 'session'")


def power_two_proportions(p0: float, p1: float, n0: float, n1: float, *, alpha: float = .05, deff: float = 1.0) -> float:
    """Two-sided power for H0: p1 = p0 (pooled variance under H0, unpooled under H1), inflated by the design effect."""
    if min(n0, n1) <= 0:
        return 0.0
    pbar = (n0 * p0 + n1 * p1) / (n0 + n1)
    se0 = math.sqrt(deff * pbar * (1 - pbar) * (1 / n0 + 1 / n1))
    se1 = math.sqrt(deff * (p0 * (1 - p0) / n0 + p1 * (1 - p1) / n1))
    z = norm.ppf(1 - alpha / 2)
    d = abs(p1 - p0)
    return float(norm.cdf((d - z * se0) / se1) + norm.cdf((-d - z * se0) / se1))


def power_two_means(delta: float, sd: float, n0: float, n1: float, *, alpha: float = .05, deff: float = 1.0) -> float:
    if min(n0, n1) <= 0 or sd <= 0:
        return 0.0
    se = sd * math.sqrt(deff * (1 / n0 + 1 / n1))
    z = norm.ppf(1 - alpha / 2)
    return float(norm.cdf(abs(delta) / se - z) + norm.cdf(-abs(delta) / se - z))


def required_n_per_group(p0: float, p1: float, *, power: float = .8, alpha: float = .05, deff: float = 1.0) -> int:
    """Equal groups (Fleiss formula without continuity correction), times the design effect, rounded up."""
    za, zb = norm.ppf(1 - alpha / 2), norm.ppf(power)
    pbar = (p0 + p1) / 2
    n = (za * math.sqrt(2 * pbar * (1 - pbar)) + zb * math.sqrt(p0 * (1 - p0) + p1 * (1 - p1))) ** 2 / (p1 - p0) ** 2
    return int(math.ceil(n * deff - 1e-9))


def minimum_detectable_difference(p0: float, n0: float, n1: float, *, power: float = .8, alpha: float = .05, deff: float = 1.0) -> float:
    """Smallest p1 - p0 > 0 with the given power (bisection on `power_two_proportions`)."""
    lo, hi = 0.0, 1 - p0 - 1e-9
    if power_two_proportions(p0, p0 + hi, n0, n1, alpha=alpha, deff=deff) < power:
        return float("nan")
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if power_two_proportions(p0, p0 + mid, n0, n1, alpha=alpha, deff=deff) < power else (lo, mid)
    return hi


def plan(p0: float, p1: float, *, events: int, sessions: int, share_with_condition: float, icc: float, allocation: str,
         alpha: float = .05, family_size: int = 1) -> dict:
    """One planning row: power at Bonferroni alpha / family_size (conservative for Holm), with the effective sample."""
    m = events / max(sessions, 1)
    deff = design_effect(allocation, m, icc)
    n1, n0 = events * share_with_condition, events * (1 - share_with_condition)
    a = alpha / max(family_size, 1)
    return {"events": events, "sessions": sessions, "mean_events_per_session": round(m, 3), "allocation": allocation, "icc": icc,
            "design_effect": round(deff, 4), "effective_events": round(events / deff, 1), "alpha_per_test": a,
            "power": round(power_two_proportions(p0, p1, n0, n1, alpha=a, deff=deff), 4),
            "minimum_detectable_difference_80": round(minimum_detectable_difference(p0, n0, n1, alpha=a, deff=deff), 4)}
