"""ARCA-PDOC-BRT-SCREEN-v1 core on synthetic bars only: causal levels, no look-ahead in events, independent check."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/research/pdoc_breakout_retest_screen.py"


def _mod():
    spec = importlib.util.spec_from_file_location("pdoc", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _frame(n=40, seed=3):
    rng, rows = np.random.default_rng(seed), []
    px = 10000.0
    for day in pd.bdate_range("2021-03-01", periods=n):
        start = pd.Timestamp(f"{day.date()} 09:30", tz="America/New_York")
        for i in range(390):
            o, px = px, px + rng.normal(0, 4)
            rows.append({"window_start": (start + pd.Timedelta(minutes=i)).tz_convert("UTC").isoformat(), "open": o,
                         "high": max(o, px) + 1, "low": min(o, px) - 1, "close": px, "session_end_date": str(day.date()),
                         "selected_contract": "NQM1"})
    return pd.DataFrame(rows)


def test_levels_are_causal_and_events_do_not_look_ahead():
    m = _mod()
    frame = _frame()
    sessions = m.build_sessions(frame)
    lv = m.levels(sessions)
    s = sessions[30]
    assert lv[s.name]["PO"] == sessions[29].open and lv[s.name]["PC"] == sessions[29].close
    seen = 0
    for s in sessions[16:]:
        for name in ("PO", "PC"):
            full, _ = m.detect(s, name, lv[s.name][name], lv[s.name]["ATR"])
            for e in full:                                   # truncate the session at the entry: same event, same price
                g = frame[frame["session_end_date"] == s.name]
                ws = pd.to_datetime(g["window_start"], utc=True).dt.tz_convert("America/New_York")
                cut = g[(ws.dt.hour * 60 + ws.dt.minute + 1) <= e["end"]]
                part = m.build_sessions(cut)[0]
                again, _ = m.detect(part, name, lv[s.name][name], lv[s.name]["ATR"])
                assert any(x["entry"] == e["entry"] and x["end"] == e["end"] and x["px"] == e["px"] for x in again)
                seen += 1
    assert seen > 10


def test_analysis_runs_and_reproduces_independently():
    m = _mod()
    frame = _frame()
    sessions = m.build_sessions(frame)
    m.REPS_B, m.REPS_CTRL, m.BOOT = 50, 2, 200
    res = m.analyse(sessions, m.levels(sessions), {s.name for s in sessions[16:]})
    assert m.verify(frame, res["entries"], res["cells"]) == []
    assert set(res["labels"]) == set(m.ENTRIES) and res["holm_m"] <= 12
