"""The pre-registered forward evaluation: labels at every threshold, determinism, and that P&L alone never passes."""
from datetime import date

import numpy as np

from src.paper_execution import forward_stats as fs


def trades(n, mean_r, sd=1.4, seed=1, sessions=None):
    rng = np.random.default_rng(seed)
    sessions = sessions or [f"s{i:04d}" for i in range(n)]
    return [{"session": sessions[i % len(sessions)], "net_r": float(r), "net_cents": int(r * 10_000)}
            for i, r in enumerate(rng.normal(mean_r, sd, n))]


def run(primary, control, stress, halted=None, sessions=None, today=date(2026, 12, 1)):
    sessions = sessions or sorted({t["session"] for t in primary} | {t["session"] for t in control})
    return fs.evaluate(primary=primary, control=control, stress=stress, secondaries={"R3-S1": primary[: len(primary) // 2]},
                       sessions=sessions, primary_halted=halted, first_session="2026-11-02", today=today)


def test_sample_thresholds_and_account_failure():
    assert run(trades(60, 0.3), trades(60, 0.0, seed=2), trades(60, 0.2))["label"].startswith("INSUFFICIENT_SAMPLE")
    assert run(trades(150, 0.3), trades(150, 0.0, seed=2), trades(150, 0.2))["label"].startswith("INTERIM")
    assert run(trades(300, 0.3), trades(300, 0.0, seed=2), trades(300, 0.2), halted="MLL")["label"] == "ACCOUNT_FAILED"


def test_support_needs_the_bound_the_control_and_the_stress_arm():
    strong = trades(400, 0.4, seed=5)
    assert run(strong, trades(400, -0.1, seed=6), trades(400, 0.3, seed=7))["label"] == "SUPPORTED"
    # Positive cumulative P&L is not enough: a control that does as well, or a losing stress arm, refuses support.
    assert run(strong, strong, trades(400, 0.3, seed=7))["label"] == "NOT_SUPPORTED"
    assert run(strong, trades(400, -0.1, seed=6), trades(400, -0.3, seed=8))["label"] == "NOT_SUPPORTED"
    weak = trades(400, 0.02, seed=9)                                   # a small edge: the lower bound is below 0
    assert run(weak, trades(400, -0.1, seed=6), trades(400, 0.3, seed=7))["label"] == "NOT_SUPPORTED"


def test_futility_flag_is_non_binding_and_reported():
    result = run(trades(120, -0.5, seed=3), trades(120, 0.0, seed=4), trades(120, -0.5, seed=3))
    assert result["label"] == "INTERIM+FUTILITY_FLAG" and [f["look"] for f in result["futility_looks"]] == [50, 100]


def test_duration_cap_and_determinism():
    late = run(trades(80, 0.3), trades(80, 0.0, seed=2), trades(80, 0.2), today=date(2028, 12, 1))
    assert late["label"] == "DURATION_EXHAUSTED"
    a = run(trades(300, 0.2), trades(300, 0.0, seed=2), trades(300, 0.1))
    b = run(trades(300, 0.2), trades(300, 0.0, seed=2), trades(300, 0.1))
    assert a == b


def test_holm_is_monotone_and_bounded():
    adjusted = fs.holm({"a": 0.01, "b": 0.04, "c": 0.03, "d": None})
    assert adjusted == {"a": 0.03, "c": 0.06, "b": 0.06}


def test_registered_verdicts():
    strong = trades(400, 0.4, seed=5)
    assert run(strong, trades(400, -0.1, seed=6), trades(400, 0.3, seed=7))["verdict"] == "SUPPORTED_EDGE"
    assert run(strong, strong, trades(400, 0.3, seed=7))["verdict"] == "NO_SUPPORTED_EDGE"
    assert run(trades(300, 0.3), trades(300, 0.0, seed=2), trades(300, 0.2), halted="MLL")["verdict"] == "NO_SUPPORTED_EDGE"
    for n in (60, 150):
        assert run(trades(n, 0.3), trades(n, 0.0, seed=2), trades(n, 0.2))["verdict"] == "INSUFFICIENT_EVIDENCE"
