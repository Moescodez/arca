"""F1 synthetic tests: causality guard, target definitions, DM/Holm arithmetic. No real data."""

import numpy as np
import pandas as pd

from src.backtest.gold import f1_eval, f1_features as ff, session_engine as se

ET = "America/New_York"
DAYS = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2025-02-03", periods=26)]


def market(edit=None, seed=1):
    rng = np.random.default_rng(seed)
    rows = []
    for s in DAYS:
        a, b = se.at(s, "18:00", ET, -1), se.at(s, "17:00", ET)
        p = 3000.0
        for ts in range(a, b, se.MIN):
            p = round(p + rng.choice([-0.2, -0.1, 0.1, 0.2]), 1)
            rows.append({"ts_ns": ts, "session": s, "contract": "MGCJ5", "open": p, "high": p + 0.2, "low": p - 0.2, "close": p, "volume": 100.0})
    f = pd.DataFrame(rows)
    if edit:
        edit(f)
    return se.Market(f, pd.DataFrame({"session": DAYS}))


def test_features_ignore_everything_from_the_decision_time_on():
    s = DAYS[-1]
    base, _ = ff.dataset(market(), DAYS, set(DAYS), set())
    T = se.at(s, "08:20", ET)

    def scramble(f):
        sel = (f.session == s) & (f.ts_ns >= T)
        f.loc[sel, ["open", "high", "low", "close"]] = f.loc[sel, ["open", "high", "low", "close"]].values * 1.05
    moved, _ = ff.dataset(market(scramble), DAYS, set(DAYS), set())
    a, b = base[-1], moved[-1]
    assert a["session"] == b["session"] == s
    for k in ff.DIRECTION_FEATURES + ff.MAGNITUDE_FEATURES:
        assert a[k] == b[k], k
    assert a["y_mag"] != b["y_mag"] and a["max_input_ts_ns"] < T


def test_targets_use_horizon_only_and_announcement_flag():
    s = DAYS[-1]
    rows, _ = ff.dataset(market(), DAYS, set(DAYS), {s})
    assert rows[-1]["ann"] == 1 and rows[-2]["ann"] == 0
    m = market()
    p0, rng, close = ff.horizon_stats(m, s)
    assert abs(rows[-1]["y_mag"] - np.log(rng / p0)) < 1e-12 and rows[-1]["y_dir"] == int(close > p0)


def test_history_requirement_and_skips():
    rows, skipped = ff.dataset(market(), DAYS, set(DAYS), set())
    assert len(rows) == len(DAYS) - 20 and all(v in {"HISTORY_UNAVAILABLE"} for v in skipped.values())


def test_dm_and_holm():
    rng = np.random.default_rng(0)
    base = rng.normal(2.0, 1.0, 400) ** 2
    better = base * 0.5
    r = f1_eval.dm_one_sided(base, better)
    assert r["p_one_sided"] < 1e-6 and r["mean_loss_diff"] > 0
    assert f1_eval.dm_one_sided(base, base)["p_one_sided"] == 0.5
    h = f1_eval.holm({"a": 0.01, "b": 0.04, "c": 0.03})
    assert abs(h["a"] - 0.03) < 1e-12 and abs(h["c"] - 0.06) < 1e-12 and abs(h["b"] - 0.06) < 1e-12
