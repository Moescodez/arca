"""Causal direction-only baselines for saved trade records (validation step 6, owner approved 2026-11-18).

The question a direction-only baseline answers: how much of a trial's mean R would plain exposure in the same direction
have earned, without the entry and exit rules? The earlier figure in `alpha_attribution` (fed by
`scripts/research/attribution_report.py`) used direction x hold days x THE SAME YEAR's mean daily change. That year
average includes days after the entry, so it is not causal, and it is an average, not the path actually traded.

Two replacements, both using only information available at the trade's decision time for the direction:
- `causal_drift_r`: expected drift from strictly earlier calendar years (expanding mean of daily log returns from the
  study's own yearly records), x entry price x hold days, in R. Needs no new data.
- `path_direction_r`: the market's ACTUAL path over the trade's holding period: direction x (close h trading days after
  the decision day - close on the decision day) / the trade's risk. Needs the same back-adjusted daily closes the study
  used (an owner-run TradingView export). Never drops a trade: a missing close returns None and is counted as missing.

Separate comparisons, not an additive decomposition (as in `alpha_attribution`).
"""
from __future__ import annotations

import bisect
import math


def risk(t: dict) -> float:
    return abs(t["entry"] - t["stop"])


def yearly_log_drift(years: list[dict]) -> dict[str, float]:
    """{year: mean daily log return} from records {y, o, c, b} (year open, close, bars)."""
    return {r["y"]: math.log(r["c"] / r["o"]) / max(r["b"], 1) for r in years if r.get("o") and r.get("c")}


def causal_drift_r(t: dict, drift: dict[str, float], min_years: int = 1, last_years: int | None = None) -> float | None:
    """Mean of strictly earlier years' daily log drift (all of them, or the last `last_years`), applied to the entry price
    over the hold, in R."""
    y = t["en"][:4]
    prior = [v for k, v in sorted(drift.items()) if k < y]
    if last_years:
        prior = prior[-last_years:]
    if len(prior) < min_years or risk(t) <= 0:
        return None
    mu = sum(prior) / len(prior)
    return t["d"] * t["entry"] * (math.exp(mu * t["n"]) - 1) / risk(t)


def lookahead_year_drift_r(t: dict, years: list[dict]) -> float | None:
    """The original (non-causal) figure, reproduced for comparison: direction x hold x same-year mean point change / risk."""
    pts = {r["y"]: (r["c"] - r["o"]) / max(r["b"], 1) for r in years}
    y = t["en"][:4]
    return t["d"] * t["n"] * pts[y] / risk(t) if y in pts and risk(t) > 0 else None


def path_direction_r(t: dict, dates: list[str], closes: list[float], hold: int | None = None) -> float | None:
    """Actual-path direction-only R: from the close of the decision day (`sig`, when the direction is known) to the close
    `hold` trading days later (default: the trade's own held days `n`). `dates` sorted YYYYMMDD strings."""
    h = t["n"] if hold is None else hold
    i = bisect.bisect_left(dates, t["sig"])
    if i >= len(dates) or dates[i] != t["sig"] or i + h >= len(dates) or risk(t) <= 0:
        return None
    return t["d"] * (closes[i + h] - closes[i]) / risk(t)


def summarise(trades: list[dict], values: list[float | None]) -> dict:
    v = [x for x in values if x is not None]
    R = [t["R"] for t, x in zip(trades, values) if x is not None]
    n = len(v)
    mean = sum(v) / n if n else None
    return {"n": n, "missing": len(values) - n, "mean_r": mean,
            "trial_mean_r_same_trades": sum(R) / n if n else None,
            "increment_over_direction_only": (sum(R) - sum(v)) / n if n else None}
