"""Runtime pins for exact C1 reproduction and deterministic forward journals.

The C1 adapter computes ATR14 with `math.fma` (Python >= 3.13), which is correctly rounded on every IEEE platform, so
the adapter itself is portable: `tests/test_c1_strategy.py` checks it against an exact rational reference. What is
environment-specific is the *saved* development features: pandas 3.0.3's compiled `ewm` on arm64 fused the multiply-add,
and those are the bits the adapter matches. pandas and numpy also normalise forward bars. A forward run records this
runtime in its RUN_STARTED event, so a changed runtime makes the daily rebuild diverge and refuse rather than drift.
"""
from __future__ import annotations

import math
import platform

import numpy as np
import pandas as pd

PINNED = {"python": "3.14.4", "pandas": "3.0.3", "numpy": "2.4.6", "machine": "arm64", "system": "Darwin"}


def runtime() -> dict:
    return {"python": platform.python_version(), "pandas": pd.__version__, "numpy": np.__version__,
            "machine": platform.machine(), "system": platform.system()}


def problems(strict: bool = True) -> list[str]:
    """Differences from the pinned runtime. `math.fma` is required in any case."""
    out = [] if hasattr(math, "fma") else ["math.fma missing: Python >= 3.13 is required for the C1 ATR"]
    if strict:
        now = runtime()
        out += [f"{k}: pinned {v}, running {now[k]}" for k, v in PINNED.items() if now[k] != v]
    return out
