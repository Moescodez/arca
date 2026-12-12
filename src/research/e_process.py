"""B5: anytime-valid shadow monitor (e-processes) for forward evaluations. NON-DECISIONAL: it never changes a frozen
protocol, verdict or registry row. Using it to decide anything would need an approved v3 protocol.

**Evidence for an edge.**
- H0: E[R] <= m0, default 0.
- Wealth W_t = product of (1 + lam_t (x_t - m0) / (L + m0)).
- Every trade must satisfy x_t >= -L. L is the protocol's loss bound in R, default 2: a 1R stop plus gap and slippage
  headroom. Under H0, W is a non-negative supermartingale, so P(sup W >= 1/alpha) <= alpha (Ville's inequality).
- Reject at W >= 20 (alpha 0.05).

**Futility.**
- H0': E[R] >= m1, default +0.10R, the qualification bar.
- W'_t = product of (1 + lam_t (m1 - x_t) / (U - m1)), which needs x_t <= U. U is the protocol's maximum gain in R.
- W' >= 20 means the strategy is credibly below the economic bar.

**Bets.**
- lam_t is predictable, set by aGRAPA from past trades only and clipped to [0, max_bet].
- A trade outside [-L, U] breaks the validity condition. It is clipped, counted and reported, never hidden.

`bernoulli_e_process` covers forecast-style evaluations such as hit or miss against a base rate p0.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence


def _agrapa(past: Sequence[float], scale: float, max_bet: float) -> float:
    if len(past) < 2:
        return 0.0
    n = len(past)
    mu = sum(past) / n
    var = sum((x - mu) ** 2 for x in past) / (n - 1)
    lam = (mu / (var + mu * mu)) * scale if (var + mu * mu) > 0 else 0.0
    return min(max(lam, 0.0), max_bet)


def mean_e_process(xs: Sequence[float], m0: float = 0.0, lower: float = 2.0, max_bet: float = 0.5,
                   threshold: float = 20.0) -> Dict:
    """Evidence that E[x] > m0, for x >= -lower."""
    c = lower + m0
    if c <= 0:
        raise ValueError("lower + m0 must be positive")
    w, path, past, clipped, crossed = 1.0, [], [], 0, None
    for t, x in enumerate(xs, 1):
        if x < -lower:
            clipped += 1
            x = -lower
        y = (x - m0) / c                       # y >= -1
        lam = _agrapa(past, 1.0, max_bet)
        w *= 1 + lam * y
        past.append(y)
        path.append(w)
        if crossed is None and w >= threshold:
            crossed = t
    return {"H0": f"E[R] <= {m0}", "trades": len(path), "W": w, "max_W": max(path) if path else 1.0,
            "rejected": crossed is not None, "crossed_at_trade": crossed, "threshold": threshold,
            "bound_violations_clipped": clipped, "lower_bound_R": lower, "path": path}


def futility_e_process(xs: Sequence[float], m1: float = 0.10, upper: float = 3.0, max_bet: float = 0.5,
                       threshold: float = 20.0) -> Dict:
    """Evidence that E[x] < m1, for x <= upper."""
    c = upper - m1
    if c <= 0:
        raise ValueError("upper must exceed m1")
    w, path, past, clipped, crossed = 1.0, [], [], 0, None
    for t, x in enumerate(xs, 1):
        if x > upper:
            clipped += 1
            x = upper
        y = (m1 - x) / c                       # y >= -1
        lam = _agrapa(past, 1.0, max_bet)
        w *= 1 + lam * y
        past.append(y)
        path.append(w)
        if crossed is None and w >= threshold:
            crossed = t
    return {"H0": f"E[R] >= {m1}", "trades": len(path), "W": w, "max_W": max(path) if path else 1.0,
            "futile": crossed is not None, "crossed_at_trade": crossed, "threshold": threshold,
            "bound_violations_clipped": clipped, "upper_bound_R": upper, "path": path}


def bernoulli_e_process(hits: Sequence[int], p0: float, max_bet: float = 0.5, threshold: float = 20.0) -> Dict:
    """Evidence that the hit rate exceeds p0."""
    w, past, crossed = 1.0, [], None
    for t, h in enumerate(hits, 1):
        y = (int(bool(h)) - p0) / (1 - p0)       # >= -p0/(1-p0); scale so a miss is -p0/(1-p0) > -1 for p0 < 0.5
        lam = _agrapa(past, 1.0, max_bet)
        lam = min(lam, (1 - p0) / p0 * 0.999) if p0 > 0 else lam
        w *= 1 + lam * y
        past.append(y)
        if crossed is None and w >= threshold:
            crossed = t
    return {"H0": f"P(hit) <= {p0}", "trials": len(hits), "W": w, "rejected": crossed is not None, "crossed_at": crossed}


def monitor(xs: Sequence[float], m0: float = 0.0, m1: float = 0.10, lower: float = 2.0, upper: float = 3.0) -> Dict:
    if not xs:
        return {"status": "NOTHING_TO_MONITOR", "trades": 0, "label": "SHADOW, NON-DECISIONAL"}
    e = mean_e_process(xs, m0, lower)
    f = futility_e_process(xs, m1, upper)
    status = "EVIDENCE_OF_EDGE" if e["rejected"] else ("BELOW_ECONOMIC_BAR" if f["futile"] else "UNDECIDED")
    for d in (e, f):
        d.pop("path")
    return {"status": status, "label": "SHADOW, NON-DECISIONAL", "trades": len(xs), "edge": e, "futility": f}
