"""ARCA-NQ-REGIME-CONTINUATION-v1 core, on synthetic bars only (no market data)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/research/nq_regime_continuation.py"


def _mod():
    spec = importlib.util.spec_from_file_location("nqr", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _frame(n_sessions=300, seed=1):
    """Regular-hours minute bars in 30-session blocks: wide-range blocks keep going after 10:00, narrow blocks revert."""
    rng = np.random.default_rng(seed)
    rows, days = [], pd.bdate_range("2020-01-02", periods=n_sessions)
    for k, day in enumerate(days):
        wide = (k // 30) % 2 == 1
        start = pd.Timestamp(f"{day.date()} 09:30", tz="America/New_York")
        px, first = 10000.0, None
        for i in range(390):
            if i < 30:
                step = rng.normal(0, 3 if wide else 1)
                first = step if first is None else first + step
            else:
                step = (.25 if wide else -.08) * np.sign(first) + rng.normal(0, 3 if wide else 1)
            o, px = px, px + step
            rows.append({"window_start": (start + pd.Timedelta(minutes=i)).tz_convert("UTC").isoformat(), "open": o,
                         "high": max(o, px) + .25, "low": min(o, px) - .25, "close": px, "session_end_date": str(day.date())})
    return pd.DataFrame(rows)


def test_regimes_are_causal_and_cells_reproduce_independently():
    m = _mod()
    frame = _frame()
    t = m.assign_regimes(m.session_table(frame, early_close=set()))
    t2 = m.assign_regimes(m.session_table(frame[frame["session_end_date"] <= t.index[150]], early_close=set()))
    assert np.allclose(t["forecast"].iloc[:151].to_numpy(), t2["forecast"].to_numpy(), equal_nan=True)   # no look-ahead
    assert np.allclose(t["percentile"].iloc[:151].to_numpy(), t2["percentile"].to_numpy(), equal_nan=True)
    assert t["regime"].iloc[:82].isna().all() and t["regime"].iloc[82:].notna().all()                     # 22 + 60 history
    res = m.analyse(t)
    assert m.verify_cells(frame, set(), t, res["cells"]) == []
    assert res["cells"]["VOLATILE/10:00/close"]["mean_r"] > 0 > res["cells"]["QUIET/10:00/close"]["mean_r"]
    assert res["tests"]["H_DIFF/10:00/close"]["p"] < .05 and len(res["tests"]) == 18


def test_drift_alone_does_not_pass_the_permutation_null():
    m = _mod()
    rng = np.random.default_rng(0)
    move = rng.normal(.3, 1, 400)                            # upward drift, independent of direction
    s = np.where(rng.random(400) < .7, 1.0, -1.0)            # most morning moves are up
    obs = (s * move).mean()
    null = m.permutation_means(s, move, np.random.default_rng(1))
    assert obs > 0 and abs(null.mean() - obs) < .05          # drift shows in the null, so it cannot pass
