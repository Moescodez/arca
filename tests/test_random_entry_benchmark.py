"""Random entries must match C1's signals on session, count and stop distance, and nothing else."""
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import run_random_entry_benchmark as bench  # noqa: E402

ENGINE = SimpleNamespace(tickround=lambda x, tick, d: round((math.ceil(x / tick - 1e-9) if d > 0 else math.floor(x / tick + 1e-9)) * tick, 10))
BARS = {"_tick": .25,
        "2025-05-01": [{"signal_time": f"2025-05-01T10:{m:02d}:00-04:00", "close": 20000 + m, "atr": 40.0, "contract": "MNQM5", "prior5_volume": 5000.0, "volatility_regime": "NORMAL"} for m in range(0, 60, 5)],
        "2025-05-02": [{"signal_time": f"2025-05-02T10:{m:02d}:00-04:00", "close": 20100 + m, "atr": 40.0, "contract": "MNQM5", "prior5_volume": 5000.0, "volatility_regime": "NORMAL"} for m in range(0, 60, 5)]}
ACTUAL = [{"session": "2025-05-01", "signal_time": "2025-05-01T10:05:00-04:00", "direction": 1, "signal_close": 20005.0, "stop": 19990.25},
          {"session": "2025-05-01", "signal_time": "2025-05-01T10:40:00-04:00", "direction": -1, "signal_close": 20040.0, "stop": 20062.0},
          {"session": "2025-05-02", "signal_time": "2025-05-02T10:20:00-04:00", "direction": -1, "signal_close": 20120.0, "stop": 20131.5}]


def test_matches_session_count_and_stop_distance():
    made = bench.random_signals(ENGINE, ACTUAL, BARS, "N1", np.random.default_rng(1))
    bench.check_signals(made, ACTUAL, BARS)
    distances = sorted(abs(s["signal_close"] - s["stop"]) for s in made)
    assert distances == sorted(abs(a["signal_close"] - a["stop"]) for a in ACTUAL)
    assert all(s["limit"] == ENGINE.tickround(s["signal_close"] + s["direction"] * 10.0, .25, -s["direction"]) for s in made)
    assert made == sorted(made, key=lambda s: (s["session"], s["signal_time"]))


def test_n2_keeps_direction_and_seeds_repeat():
    first = bench.random_signals(ENGINE, ACTUAL, BARS, "N2", np.random.default_rng(7))
    again = bench.random_signals(ENGINE, ACTUAL, BARS, "N2", np.random.default_rng(7))
    assert first == again
    assert sorted(s["direction"] for s in first) == sorted(a["direction"] for a in ACTUAL)


def test_p_value_counts_ties_against_the_signal():
    table = pd.DataFrame([{"null": n, "slip": s, "net": v, "trades": 10} for n in ("N1", "N2") for s in (1, 3) for v in (-100, 0, 50, 100)])
    base = {"slip1": {"net": 50.0}, "slip3": {"net": 50.0}}
    out = bench.evaluate(table, base, "x")
    assert out["nulls"]["N1"]["slip1"]["p_one_sided"] == (1 + 2) / (1 + 4)
    assert out["verdicts"]["N1"]["verdict"] == "NOT_DISTINGUISHABLE_FROM_RANDOM"
