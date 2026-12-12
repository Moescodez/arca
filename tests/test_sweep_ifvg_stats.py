"""Synthetic tests for the frozen MNQ-SWEEP-IFVG-v1 statistics. No market data."""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.research import sweep_ifvg_stats as S


def fake(n, mean, seed, prefix="2010-07-"):
    rng = np.random.default_rng(seed)
    r = rng.normal(mean, 1.0, n)
    return pd.DataFrame({"session": [f"{prefix}{k % 28 + 1:02d}" if k < 28 else f"2011-{k // 28:02d}-{k % 28 + 1:02d}" for k in range(n)],
                         "net_r": r, "net_pnl": r * 190, "gross_pnl": r * 190 + 20, "fees": 20.0, "initial_risk_usd": 190.0, "quantity": 16})


def test_holm_orders_and_adjusts():
    out = S.holm({"H1": .01, "H2": .04, "H3": .02, "H4": .5})
    assert out["H1"]["holm_p"] == .04 and out["H3"]["holm_p"] == .06 and out["H2"]["holm_p"] == .08 and out["H4"]["holm_p"] == .5
    assert out["H1"]["pass"] and not out["H3"]["pass"]


def test_control_p_counts_replicates_at_or_above():
    assert S.control_p(0.2, [0.1] * 199 + [0.3]) == 2 / 201


def test_planted_effect_is_detected_and_null_is_not():
    b, a = fake(400, .35, 1), fake(400, 0.0, 2)
    t = S.tests(b, a, cb_means=list(np.random.default_rng(3).normal(0, .05, 200)), ca_means=list(np.random.default_rng(4).normal(0, .05, 200)))
    assert t["H1"]["pass"] and t["H2"]["pass"] and t["H3"]["pass"]
    n = fake(400, 0.0, 5)
    t0 = S.tests(n, a, cb_means=list(np.random.default_rng(6).normal(0, .05, 200)), ca_means=[0.0] * 200)
    assert not t0["H1"]["pass"] or not t0["H3"]["pass"]


def test_verdict_rule_branches():
    t = {h: {"pass": True, "p": .001, "holm_p": .004} for h in ("H1", "H2", "H3", "H4")}
    ok = S.verdict(invalid=[], b_trades=100, t=t, b_stress={"trades": 90, "mean_net_r": .05}, b_replication={"trades": 40, "mean_net_r": .1})
    assert ok["verdict"] == "SUPPORTED_CANDIDATE"
    assert S.verdict(invalid=["x"], b_trades=100, t=t, b_stress={}, b_replication={})["verdict"] == "INVALID_TEST"
    assert S.verdict(invalid=[], b_trades=59, t=t, b_stress={}, b_replication={})["verdict"] == "INSUFFICIENT_EVIDENCE"
    zero = S.verdict(invalid=[], b_trades=100, t=t, b_stress={"trades": 0}, b_replication={"trades": 40, "mean_net_r": .1})
    assert zero["verdict"] == "NO_SUPPORTED_EDGE" and "UNTESTED" in zero["reasons"][0]


def test_mll_fit_counts_and_restarts():
    sess = [{"session": f"d{k}", "net_pnl": v} for k, v in enumerate([500, -1000, -1000, -600, 100, -2100])]
    out = S.mll_fit(sess)
    assert out["breaches"] == 2


def test_power_monotone():
    assert S.power_one_sided(100, .1) < S.power_one_sided(1000, .1) < S.power_one_sided(1000, .2)
