"""ARCA-EXPLOSIVE-MOVE-SCREEN-v1 core on synthetic bars only: no look-ahead in features, planted signal recovered."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/research/explosive_move_screen.py"


def _mod():
    spec = importlib.util.spec_from_file_location("ems", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _frame(n=170, seed=7, plant=True):
    """Regular-hours bars. Planted: a 5-minute volume spike at a random time precedes a large move over the next 30 minutes."""
    rng, rows, px = np.random.default_rng(seed), [], 10000.0
    for day in pd.bdate_range("2020-01-02", periods=n):
        start = pd.Timestamp(f"{day.date()} 09:30", tz="America/New_York")
        spike = int(rng.integers(66, 300)) // 5 * 5 if plant else -1        # minute offset of a spike bucket
        drift = rng.choice([-1, 1]) * 1.2
        for i in range(390):
            in_spike = spike <= i < spike + 5
            after = spike + 5 <= i < spike + 35
            step = rng.normal(drift if after else 0, 1.0)
            o, px = px, px + step
            rows.append({"window_start": (start + pd.Timedelta(minutes=i)).tz_convert("UTC"), "open": o, "high": max(o, px) + .25,
                         "low": min(o, px) - .25, "close": px, "volume": float(rng.integers(80, 120) * (8 if in_spike else 1)),
                         "session_end_date": str(day.date()), "selected_contract": "NQH0"})
    return pd.DataFrame(rows)


def test_features_do_not_look_ahead():
    m = _mod()
    f = _frame(n=75, plant=False)
    sess = m.sessions_from_frame(f)
    rows, _ = m.build_rows(sess, {s["name"] for s in sess}, (630, 900))
    day, t = rows["session"].iloc[-1], 700
    base = rows[(rows["session"] == day) & (rows["t"] == t)].iloc[0]
    f2 = f.copy()
    et = pd.to_datetime(f2["window_start"], utc=True).dt.tz_convert("America/New_York")
    later = (f2["session_end_date"] == day) & ((et.dt.hour * 60 + et.dt.minute) >= t)
    f2.loc[later, ["open", "high", "low", "close"]] += 500.0                  # change the future only
    f2.loc[later, "volume"] *= 3
    rows2, _ = m.build_rows(m.sessions_from_frame(f2), {s["name"] for s in sess}, (630, 900))
    again = rows2[(rows2["session"] == day) & (rows2["t"] == t)].iloc[0]
    feats = ["F1_RV_RATIO", "F2_RANGE60", "F4_RVOL", "F5_VOL_TREND", "F6_MOM30", "F7_EMA_SLOPE", "F8_RSI12", "F9_VWAP_DIST", "F10_LEVEL_DIST", "F11_RANGE_POS"]
    assert np.allclose(base[feats].to_numpy(float), again[feats].to_numpy(float))
    assert base["r30"] != again["r30"]


def test_planted_volume_signal_is_recovered_and_verified():
    m = _mod()
    f = _frame()
    sess = m.sessions_from_frame(f)
    rows, _ = m.build_rows(sess, {s["name"] for s in sess}, (630, 900))
    m.BOOT = 300
    tests, desc = m.analyse_market("SYN", rows, np.random.default_rng(1))
    assert tests["SYN/MAG/F4_RVOL"]["stat_dll"] > 0 and tests["SYN/MAG/F4_RVOL"]["p"] < .05
    assert tests["SYN/MAG/F4_RVOL"]["auc_test"] > .52                       # one planted spike per 55 decisions
    assert m.verify({"SYN": f}, {"SYN": rows}, np.random.default_rng(2)) == []
