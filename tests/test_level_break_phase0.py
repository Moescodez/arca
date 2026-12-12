"""ARCA-LEVEL-BREAK-FORECAST-v1 Phase 0 on synthetic touches only (no market data)."""
import random

from src.research import level_break_phase0 as P


def _ev(b, drt, rt, cab, d="201601", m=600, cd6=-0.1):
    return {"b": b, "drt": drt, "cd6": cd6, "rt": rt, "cab": cab, "lv": "SSL", "sy": False, "s20": "1",
            "e200": "1", "rv15": "0", "m": m, "d": d + "15"}


def _world(flow_matters: bool, n=3000, seed=1):
    rng = random.Random(seed)
    evs = []
    for i in range(n):
        rt = rng.gauss(0, 1)
        drt = rng.uniform(-1, 1)
        cab = rng.random() < 0.5
        logit = -0.8 * rt + (-1.5 * drt if flow_matters else 0.0)
        p = 1 / (1 + pow(2.718281828, -logit))
        b = "B" if rng.random() < p else "R"
        month = f"{2015 + (i % 48) // 12}{(i % 12) + 1:02d}"
        evs.append(_ev(b, drt, rt, cab, d=month, m=570 + rng.randrange(390)))
    return evs


def test_universe_and_cuts_use_resolved_touches_with_flow():
    evs = [_ev("B", -0.9, 0.1, True), _ev("N", -0.9, 0.1, True), _ev("R", None, 0.1, True), _ev("R", 0.2, -0.3, False)]
    u = P.universe(evs)
    assert [e["b"] for e in u] == ["B", "R"]
    assert P.rt_cuts(u) == [-0.3, 0.1]


def test_flow_signal_is_detected_when_present():
    r = P.analyse(_world(True, n=4000))
    assert r["D2"]["delta_mean"] > 0 and r["D2"]["delta_ci95"][0] > 0
    assert r["D1"]["H1"]["mh_or"] > 1 and r["p_holm"]["D1_H1"] < 0.05
    assert r["proceed_to_phase1"]


def test_pure_price_effect_does_not_pass():
    r = P.analyse(_world(False, n=4000, seed=2))
    assert not r["d2_pass"]
    assert not r["proceed_to_phase1"]


def test_h4_compares_only_touches_that_closed_above_the_level():
    evs = _world(False, n=600, seed=3)
    strata = P.d1(P.universe(evs))["H4"]["strata"]
    above = sum(1 for e in P.universe(evs) if e["cab"])
    assert sum(an + bn for _, an, _, bn in strata) == above


def test_mh_odds_ratio_direction():
    assert P.mh_odds_ratio([(80, 100, 50, 100)]) > 1
    assert P.mh_odds_ratio([(30, 100, 50, 100)]) < 1


def test_flow_that_only_tracks_the_bar_move_does_not_proceed():
    """The confound Phase 0 exists to catch: flow correlates with the touch bar's move, outcome depends on the move only."""
    rng = random.Random(4)
    evs = []
    for i in range(4000):
        rt = rng.gauss(0, 1)
        drt = max(-1.0, min(1.0, 0.6 * rt + rng.gauss(0, 0.3)))
        p = 1 / (1 + pow(2.718281828, 1.2 * rt))
        month = f"{2015 + (i % 48) // 12}{(i % 12) + 1:02d}"
        evs.append(_ev("B" if rng.random() < p else "R", drt, rt, rng.random() < 0.5, d=month))
    r = P.analyse(evs)
    assert not r["d2_pass"] and not r["proceed_to_phase1"]
