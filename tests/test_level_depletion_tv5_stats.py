"""LEVEL-DEPLETION-TV5-v1 discovery statistics on synthetic exports with planted effects (no market data)."""
import numpy as np
import pytest

from src.research import level_depletion_tv5_stats as S


def synth(effect_h1=0.0, effect_h2=0.0, n_sessions=1400, seed=1, placebo_effect=None, amb=.05):
    rng = np.random.default_rng(seed)
    ev, pl, out, n = [], [], [], 0
    sessions = []
    years = [str(y) for y in range(2012, 2019)]
    for i in range(n_sessions):
        sess = f"{years[i % 7]}{(i // 7) % 12 + 1:02d}{(i // 84) % 28 + 1:02d}"
        sessions.append(sess)
        for j in range(3):
            for kind in ("LD", "LP"):
                n += 1
                k = int(rng.choice([1, 1, 1, 2, 3, 4]))
                st = int(rng.integers(0, 3))
                eff = effect_h1 * (k >= 3) - effect_h1 * 0 + effect_h2 * (st == 2)
                if kind == "LP":
                    eff = (placebo_effect if placebo_effect is not None else 0.0) * (k >= 3)
                p = .45 + eff
                u = rng.random()
                lab = "SAME_BAR_AMBIGUOUS" if u < amb else ("BREAK" if rng.random() < p else "HOLD")
                e = {"session": sess, "minute": 600 + 30 * j + 5, "level": ("PORH" if kind == "LP" else "ORH") if j % 2 else ("PPDL" if kind == "LP" else "PDL"),
                     "side": 1, "price": 1.0, "k": k, "atr": float(rng.uniform(1, 5)), "confluent": False, "speed": None,
                     "speed_tercile": st, "rvol": None, "rvol_tercile": int(rng.integers(0, 3)), "roll": 0, "seq": n,
                     "since_active": float(rng.integers(0, 300)), "since_prev": None if k == 1 else float(rng.integers(5, 120)),
                     "prev_range_atr": float(rng.uniform(2, 8)), "two_day": bool(rng.random() < .2), "dist_open_atr": float(rng.normal(0, 2))}
                (ev if kind == "LD" else pl).append(e)
                out.append({"q": n, "label": lab})
    rec = {"events": ev, "placebo_events": pl, "outcomes": out}
    return S.prepare(rec, set(sessions))


def test_planted_h1_effect_is_supported_and_null_tests_are_not():
    r = S.analyse(synth(effect_h1=.15, placebo_effect=.05), boot=300)
    assert r["tests"]["H1"]["verdict"] == "SUPPORTED", r["tests"]["H1"]["gates"]
    assert r["tests"]["H2"]["verdict"] == "NOT SUPPORTED" and r["tests"]["H3"]["verdict"] == "NOT SUPPORTED"
    assert r["study_verdict"] == "SUPPORTED: H1"
    h1 = r["tests"]["H1"]
    assert .10 < h1["primary"]["rd"] < .20 and h1["logit_cluster"]["coef"] > 0 and h1["random_intercept_level"]["coef"] > 0


def test_planted_decrease_is_contradicted():
    r = S.analyse(synth(effect_h1=-.15), boot=300)
    assert r["tests"]["H1"]["verdict"] == "CONTRADICTED"


def test_placebo_with_opposite_sign_blocks_support():
    r = S.analyse(synth(effect_h1=.15, placebo_effect=-.10), boot=300)
    assert r["tests"]["H1"]["verdict"] == "NOT SUPPORTED" and not r["tests"]["H1"]["gates"]["placebo_same_sign"]


def test_null_gives_no_conditional_effect():
    r = S.analyse(synth(seed=7), boot=300)
    assert r["study_verdict"] == "NO_CONDITIONAL_EFFECT"


def test_ambiguity_bounds_can_flip_a_borderline_result():
    prep = synth(effect_h1=.15, placebo_effect=.05, amb=.0)
    treated = [e for e in prep["real"] if e["k"] >= 3]
    for e in treated[::2]:                       # half the treated touches become ambiguous
        e["label"] = "SAME_BAR_AMBIGUOUS"
    r = S.analyse(prep, boot=300)
    assert r["tests"]["H1"]["gates"]["not_ambiguity_sensitive"] is False and r["tests"]["H1"]["verdict"] == "NOT SUPPORTED"


def test_causal_vol_tercile_and_labels():
    prep = synth(n_sessions=200)
    first = prep["real"][:200]
    assert all(e["vol_tercile"] == "warm" for e in first[:150]) and prep["labels_missing"] == 0
    assert {e["family"] for e in prep["real"]} == {"PD", "OR"}


def test_holm():
    h = S.holm({"a": .01, "b": .04, "c": .03})
    assert h == {"a": .03, "c": .06, "b": .06}
