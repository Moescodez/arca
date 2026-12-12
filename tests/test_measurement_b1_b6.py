"""B1-B6 measurement tooling: synthetic data only. Nothing here reads market data or writes the registry."""
import hashlib
import json
import math
import random
from pathlib import Path

import numpy as np
import pytest

from src.research import e_process as E
from src.research import effective_trials as N
from src.research import family_tests as F
from src.research import prop_pass_sim as P
from src.research import trial_returns as T

ROOT = Path(__file__).resolve().parents[1]


# ---------------- B1 ----------------

def test_ledger_detection_json_and_csv(tmp_path):
    obj = {"meta": {"x": 1}, "arms": {"a": {"trades": [{"session": "2025-01-02", "net_r": 1.0},
                                                       {"session": "2025-01-02", "net_r": -1.0},
                                                       {"session": "2025-01-03", "net_r": 0.5}]}},
           "sessions": [{"session": "2025-01-02", "net_pnl": 3}]}
    found = dict(T.find_ledgers(obj))
    assert list(found) == [".arms.a.trades"] and found[".arms.a.trades"][0] == ("2025-01-02", -1.0)
    (tmp_path / "r").mkdir()
    (tmp_path / "r" / "x.json").write_text(json.dumps(obj))
    (tmp_path / "r" / "copy.json").write_text(json.dumps(obj))                         # duplicate ledger
    (tmp_path / "r" / "t.csv").write_text("session,net_r,other\n2025-01-02,0.25,a\n2025-01-06,-1,b\n")
    (tmp_path / "r" / "money.json").write_text(json.dumps({"trades": [{"session": "2025-01-02", "net_pnl": 5}]}))
    store = tmp_path / "store"
    s = T.backfill(tmp_path / "r", store)
    assert s == {"sources": 3, "unique_series": 2, "files_with_r_key_skipped": 0, "families": 1}
    sha = T.add_trial("NEW-1", "fam", [("2025-02-03", 0.4)], "unit", store)
    assert T.load_series(sha, store) == [("2025-02-03", 0.4)]
    with pytest.raises(ValueError):
        T.add_trial("BAD", "fam", [("not a date", 1.0)], "unit", store)


def test_daily_matrix_is_nan_outside_each_trials_span(tmp_path):
    a = T.add_trial("a", "f", [("2025-01-02", 1.0), ("2025-01-06", 2.0)], "u", tmp_path)
    b = T.add_trial("b", "f", [("2025-01-03", -1.0)], "u", tmp_path)
    dates, m = T.daily_matrix([a, b], tmp_path)
    assert dates == ["2025-01-02", "2025-01-03", "2025-01-06"]
    assert m[1, 0] == 0.0 and np.isnan(m[0, 1]) and np.isnan(m[2, 1]) and m[1, 1] == -1.0


def test_backfill_skips_prospective_paths():
    assert any(x.startswith("reports/futures/prospective") for x in T.EXCLUDE_PARTS)


# ---------------- B2 ----------------

def test_effective_n_bounds():
    rng = np.random.default_rng(1)
    base = rng.normal(size=(300, 1))
    same = np.repeat(base, 6, axis=1) + rng.normal(scale=1e-6, size=(300, 6))
    indep = rng.normal(size=(300, 6))
    assert N.effective_n(same)["eigen_participation"] == pytest.approx(1.0, abs=0.01)
    assert N.effective_n(same)["clusters_rho_0_5"] == 1
    e = N.effective_n(indep)
    assert e["eigen_participation"] > 5.0 and e["clusters_rho_0_5"] == 6
    two = np.hstack([np.repeat(base, 3, axis=1), np.repeat(rng.normal(size=(300, 1)), 3, axis=1)])
    two += rng.normal(scale=0.05, size=two.shape)
    assert N.effective_n(two)["clusters_rho_0_5"] == 2
    gap = np.full((300, 2), np.nan)
    gap[:100, 0] = rng.normal(size=100)
    gap[200:, 1] = rng.normal(size=100)
    assert N.effective_n(gap)["pairs_below_overlap_treated_independent"] == 1


# ---------------- B3 ----------------

def test_pbo_noise_vs_real_edge():
    rng = np.random.default_rng(2)
    noise = rng.normal(size=(480, 10))
    assert 0.3 < F.cscv_pbo(noise, s=12)["pbo"] < 0.7
    edge = noise.copy()
    edge[:, 3] += 0.5
    r = F.cscv_pbo(edge, s=12)
    assert r["pbo"] < 0.05 and r["oos_sharpe_of_is_best_mean"] > 0.3


def test_spa_and_stepm():
    rng = np.random.default_rng(3)
    noise = rng.normal(size=(400, 8))
    r0 = F.reality_check_spa(noise, reps=500)
    assert r0["spa_p"] > 0.05 and r0["reality_check_p"] > 0.05
    edge = noise.copy()
    edge[:, 5] += 0.4
    r1 = F.reality_check_spa(edge, reps=500)
    assert r1["spa_p"] < 0.01 and r1["best_index"] == 5
    assert F.stepm(edge, reps=500)["rejected_positive_mean"] == [5]
    assert F.stepm(noise, reps=500)["rejected_positive_mean"] == []


# ---------------- B5 ----------------

def test_e_process_controls_false_alarms_and_detects_edges():
    rng = random.Random(4)
    alarms = 0
    for _ in range(200):
        xs = [2.0 if rng.random() < 1 / 3 else -1.0 for _ in range(300)]   # 2:1 payoff, 1/3 hit rate: mean 0
        alarms += E.mean_e_process(xs)["rejected"]
    assert alarms / 200 <= 0.08                                            # Ville: <= 0.05 in expectation
    good = [2.0 if rng.random() < 0.45 else -1.0 for _ in range(400)]       # +0.35R
    assert E.mean_e_process(good)["rejected"]
    bad = [2.0 if rng.random() < 0.25 else -1.0 for _ in range(400)]        # -0.25R
    assert E.futility_e_process(bad)["futile"] and not E.mean_e_process(bad)["rejected"]
    m = E.monitor(bad)
    assert m["status"] == "BELOW_ECONOMIC_BAR" and m["label"].startswith("SHADOW")
    assert E.monitor([])["status"] == "NOTHING_TO_MONITOR"
    assert E.mean_e_process([-5.0, 1.0])["bound_violations_clipped"] == 1


def test_bernoulli_e_process():
    rng = random.Random(5)
    assert E.bernoulli_e_process([rng.random() < 0.7 for _ in range(300)], 0.5)["rejected"]
    assert not E.bernoulli_e_process([rng.random() < 0.5 for _ in range(300)], 0.5)["rejected"]


# ---------------- B6 ----------------

RULES = P.load_rules()


def test_prop_rules_hand_paths():
    days = [[1.0], [1.0], [1.0]]
    assert P.simulate_once(days, [0, 1, 2], 1000, RULES) == {"outcome": "PASS", "days": 3, "balance": 53000}
    loss = [[-1.0]]
    assert P.simulate_once(loss, [0, 0, 0], 1000, RULES)["outcome"] == "FAIL"
    assert P.simulate_once(loss, [0, 0, 0], 1000, RULES)["days"] == 2
    # daily loss limit stops the day after -1,000; the second -1R that day is not taken
    dll = [[-1.0, -1.0], [3.0], [1.0]]
    r = P.simulate_once(dll, [0, 1, 2, 1], 1000, RULES)
    assert r["outcome"] == "PASS" and r["balance"] == 50000 - 1000 + 3000 + 1000 + 3000
    # consistency: one +3,000 day raises the target to 3,000 / 0.55
    big = [[3.0], [0.1]]
    assert P.simulate_once(big, [0] + [1] * 5, 1000, RULES)["outcome"] == "NO_DECISION"
    # MLL locks at the starting balance once the end-of-day balance reaches start + 2,000
    lock = [[2.0], [-0.5], [-1.6]]
    assert P.simulate_once(lock, [0, 1, 2], 1000, RULES)["outcome"] == "FAIL"


def test_zero_edge_baseline_is_demeaned_and_reported():
    rng = random.Random(6)
    series = [(f"2025-{1 + i // 20:02d}-{1 + i % 20:02d}", 2.0 if rng.random() < 0.4 else -1.0) for i in range(240)]
    out = P.with_baseline(series, risks=(500,), sims=400)
    s, b = out["by_risk"]["500"]["strategy"], out["by_risk"]["500"]["zero_edge_baseline"]
    assert b["demeaned"] and abs(b["mean_R"]) < 1e-9 and s["mean_R"] > 0
    assert s["p_pass"] > b["p_pass"] > 0.05 and out["rules_status"].startswith("Research values")


def test_static_drawdown_floor_never_moves():
    rules = {**RULES, "mll_static": True, "max_loss_limit": 2000}
    up_then_down = [[1.5], [-1.0], [-1.0], [-1.0]]        # +1,500 then -3,000: trailing would fail, static survives
    r = P.simulate_once(up_then_down, [0, 1, 2, 3], 1000, rules)
    assert r["outcome"] == "NO_DECISION" and r["balance"] == 48500
    assert P.simulate_once(up_then_down, [0, 1, 2, 3], 1000, RULES)["outcome"] == "FAIL"
