"""Acceptance tests for clustered power (step 4) and forecast calibration (step 5), validation phase 2026-11-18.
Each check is reproducible from a published formula, a saved verified result, or the engine's own simulation."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest
from scipy.special import expit, logit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from src.research.event_study import calibration as C, inference, power as P  # noqa: E402


# ------------------------------------------------------------------ power
def test_p1_textbook_sample_size():
    # Fleiss (no continuity correction): p 0.5 vs 0.6, alpha 0.05 two-sided, power 0.8 -> 387.3 -> 388 per group
    assert P.required_n_per_group(.5, .6) == 388
    assert abs(P.power_two_proportions(.5, .6, 388, 388) - .80) < .005
    assert P.required_n_per_group(.5, .6, deff=2.0) == 775


@pytest.mark.parametrize("session_level, measured", [(False, .955), (True, .74)])
def test_p2_analytic_power_matches_engine_simulation(session_level, measured):
    """Engine acceptance-test-1 design: 2,000 events, 400 sessions, latent ICC 0.3, 0.50 -> 0.58. The engine measured
    detection 0.955 (event-level condition, 1,000 seeds) and 0.74 (session-level). Fresh simulation here as well."""
    from test_event_study_engine import _cmp, clustered
    iccs, rej = [], 0
    for k in range(200):
        s, c, y = clustered(10_000 + k, .08, .3, session_level=session_level)
        iccs.append(inference.icc_binary(y, s))
        rej += _cmp(s, c, y, k)["bootstrap_sign_p"] < .05
    deff = P.design_effect("session" if session_level else "event", 5, float(np.mean(iccs)))
    analytic = P.power_two_proportions(.5, .58, 1000, 1000, deff=deff)
    assert abs(analytic - measured) < .05
    assert abs(analytic - rej / 200) < .07


def test_p3_monotone_and_reduces_to_iid():
    assert P.design_effect("session", 1, .4) == 1.0
    a = [P.plan(.5, .56, events=2000, sessions=400, share_with_condition=.5, icc=i, allocation="session")["power"] for i in (0, .1, .3)]
    assert a[0] > a[1] > a[2]
    f = [P.plan(.5, .56, events=2000, sessions=400, share_with_condition=.5, icc=.1, allocation="event", family_size=k)["power"] for k in (1, 10)]
    assert f[0] > f[1]


def test_p4_minimum_detectable_difference_inverts_power():
    d = P.minimum_detectable_difference(.5, 600, 600, deff=1.5)
    assert abs(P.power_two_proportions(.5, .5 + d, 600, 600, deff=1.5) - .8) < 1e-4


# ------------------------------------------------------------------ calibration
F1 = ROOT / "reports/futures/claude_research/gold_f1_v1"


@pytest.mark.skipif(not (F1 / "validation_predictions.json").exists(), reason="saved F1 evidence not on this machine")
def test_c1_reproduces_gold_f1_saved_direction_metrics_exactly():
    pred = json.loads((F1 / "validation_predictions.json").read_text())
    saved = json.loads((F1 / "validation_results.json").read_text())["direction"]
    y = np.array([r["y_dir"] for r in pred["rows"]], float)
    pr = {k: np.array(v) for k, v in pred["predictions"].items()}
    for k in ("p_model", "p_B1", "p_B2", "p_B3"):
        assert C.brier(pr[k], y) == pytest.approx(saved["brier"][k], abs=1e-15)
    assert C.brier_skill(pr["p_model"], y, pr["p_B2"]) == pytest.approx(saved["brier_skill_vs_B2"], abs=1e-15)
    assert C.log_loss(pr["p_model"], y) == pytest.approx(saved["log_loss_model"], abs=1e-15)
    rel = C.reliability(pr["p_model"], y)
    assert [(r["bin"], r["n"]) for r in rel] == [(r["bin"], r["n"]) for r in saved["reliability"]]
    for a, b in zip(rel, saved["reliability"]):
        assert a["mean_p"] == pytest.approx(b["mean_p"], abs=1e-15) and a["up_rate"] == pytest.approx(b["up_rate"], abs=1e-15)
    assert C.calibration_slope(pr["p_model"], y) == pytest.approx(saved["calibration_slope"], abs=1e-6)
    for b in ("B1", "B2", "B3"):
        dm = C.dm_one_sided((pr[f"p_{b}"] - y) ** 2, (pr["p_model"] - y) ** 2)
        assert dm["p_one_sided"] == pytest.approx(saved["dm"][b]["p_one_sided"], abs=1e-12)


def test_c2_murphy_identity():
    r = np.random.default_rng(1)
    p = r.choice([.1, .3, .55, .8], 3000)
    y = (r.random(3000) < p).astype(float)
    m = C.murphy(p, y)
    assert abs(m["within_bin"]) < 1e-12 and abs(m["identity_error"]) < 1e-12
    q = r.random(3000)
    assert abs(C.murphy(q, (r.random(3000) < q).astype(float))["identity_error"]) < 1e-12


def test_c3_spiegelhalter_size_and_power_and_slope():
    rej_cal = rej_over = 0
    slopes = []
    for k in range(400):
        r = np.random.default_rng(k)
        p = expit(r.normal(0, .8, 500))
        y = (r.random(500) < p).astype(float)
        rej_cal += C.spiegelhalter(p, y)["p_two_sided"] < .05
        over = expit(2.0 * logit(p))                 # overconfident: same ranking, twice the spread
        rej_over += C.spiegelhalter(over, y)["p_two_sided"] < .05
        if k < 100:
            slopes.append(C.calibration_slope(over, y))
    assert .02 <= rej_cal / 400 <= .08
    assert rej_over / 400 >= .8
    assert abs(np.mean(slopes) - .5) < .07           # slope of an overconfident x2 forecast is about 1/2


def test_c4_base_rate_forecast_has_no_skill_and_cluster_ci():
    r = np.random.default_rng(5)
    y = (r.random(4000) < .56).astype(float)
    base = np.full(4000, y.mean())
    assert abs(C.brier_skill(base, y, np.full(4000, .5)) - (1 - y.var() / np.mean((.5 - y) ** 2))) < 1e-12
    rep = C.evaluate(base + r.normal(0, .001, 4000), y, {"climatology": base}, clusters=np.repeat(np.arange(400), 10))
    lo, hi = rep["references"]["climatology"]["brier_skill_cluster_ci95"]
    assert lo <= 0 <= hi + 1e-6
