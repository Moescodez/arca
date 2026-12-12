"""Opt-in weighted scenario arithmetic v2; no existing caller is changed."""
import math
from collections.abc import Mapping


def weighted_scenario_return(weights: Mapping[str, float], shocks_pct: Mapping[str, float]) -> float:
    """Return portfolio percentage-point impact, with uninvested cash flat.

    Long-only, unlevered model. Each symbol has an explicit shock; a market
    shock repeats the same return for all symbols. Not a covariance/VaR model.
    """
    if not weights or set(weights) != set(shocks_pct):
        raise ValueError('weights and shocks must have the same nonempty symbols')
    for symbol, weight in weights.items():
        shock = shocks_pct[symbol]
        if (isinstance(weight, bool) or not isinstance(weight, (int, float))
                or not math.isfinite(weight) or weight < 0):
            raise ValueError('weights must be finite and nonnegative')
        if (isinstance(shock, bool) or not isinstance(shock, (int, float))
                or not math.isfinite(shock) or shock < -100):
            raise ValueError('shocks must be finite returns >= -100 percent')
    if math.fsum(weights.values()) > 1 + 1e-12:
        raise ValueError('leveraged weights unsupported')
    result = math.fsum(weights[s] * shocks_pct[s] for s in weights)
    if not math.isfinite(result):
        raise ValueError('nonfinite portfolio return')
    return result
