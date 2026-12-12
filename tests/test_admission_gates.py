"""Research admission gates v2: discovery has no barrier; qualification fails closed; exceptions must be preregistered."""
from __future__ import annotations

import json

from src.research import admission_gates as ag

STRONG = {"mean_net_r": .14, "mean_gross_r": .19, "mean_over_sd": .12, "net_usd": 9000.0, "max_drawdown_usd": 1500.0,
          "drawdown_over_annual_net": .5, "best_5pct_share_of_net": .3, "trades_a_year": 60,
          "by_year": {"2021": {"trades": 60, "net_usd": 3000}, "2022": {"trades": 58, "net_usd": 2500},
                      "2023": {"trades": 61, "net_usd": -200}, "2024": {"trades": 64, "net_usd": 3700}}}
CAP = {"stress_net_r": .08, "volume_share": .004}


def _screen(**kw):
    base = {"null_causal": True, "replications": 200, "holm_family_size": 4,
            "horizons": {"15m": {"mean_r": .2, "A_p_holm": .01, "B_p_holm": .02}, "60m": {"mean_r": .1, "A_p_holm": .2, "B_p_holm": .3}}}
    return {**base, **kw}


def test_v2_supersedes_v1_and_v1_is_kept():
    p = ag.load_policy()
    assert p["id"] == "ARCA-RESEARCH-ADMISSION-GATES-v2" and "v1" in p["supersedes"]
    v1 = json.loads((ag.POLICY.parent / "research_admission_gates_v1.json").read_text())
    assert v1["id"] == "ARCA-RESEARCH-ADMISSION-GATES-v1"
    g = p["qualification"]["gates"]
    assert (g["net_r_min"], g["gross_r_min"], g["mean_over_sd_min"], g["trades_a_year_min"]) == (.10, .15, .10, 25)


def test_replications_cover_the_whole_holm_family():
    assert ag.required_replications(4) == 200 and ag.required_replications(20) == 1000
    for m in (2, 4, 10, 20, 60):
        assert m / (ag.required_replications(m) + 1) <= .02                       # smallest attainable adjusted p
    assert 4 / (40 + 1) > .05                                                     # the owner's counter-example


def test_signal_screen_is_a_diagnostic_with_a_checked_method():
    r = ag.signal_screen(_screen())
    assert r["method_valid"] and r["horizons_meeting_reference_bar"] == ["15m"] and "not a gate" in r["kind"]
    assert not ag.signal_screen(_screen(null_causal=False))["method_valid"]                   # screen v1's look-ahead
    assert not ag.signal_screen(_screen(holm_family_size=20, replications=200))["method_valid"]  # screen v1's power
    assert not ag.signal_screen(_screen(holm_family_size=None))["method_valid"]
    assert not ag.signal_screen(_screen(holm_family_size=2))["method_valid"]                   # smaller than its own tests


def test_qualification_passes_a_strong_arm_and_fails_closed():
    assert ag.qualification(STRONG, stress_net_r=.07, account_limit_usd=2000, capacity=CAP)["passed"]
    missing = ag.qualification(STRONG, stress_net_r=.07)
    assert set(missing["failed"]) == {"drawdown_inside_account_limit", "capacity_stress_net_r", "capacity_volume_share"}


def test_only_preregistered_owner_approved_exceptions_apply():
    event = {**STRONG, "trades_a_year": 12}
    assert ag.qualification(event, stress_net_r=.07, account_limit_usd=2000, capacity=CAP)["failed"] == ["trades_a_year"]
    ok = {"trades_a_year_min": {"value": 10, "rationale": "monthly event strategy; 12 events a year", "preregistered": True,
                                "owner_approved": True}}
    r = ag.qualification(event, stress_net_r=.07, account_limit_usd=2000, capacity=CAP, exceptions=ok)
    assert r["passed"] and r["exceptions_applied"]["trades_a_year_min"]["default"] == 25
    late = {"trades_a_year_min": {**ok["trades_a_year_min"], "preregistered": False}}
    r = ag.qualification(event, stress_net_r=.07, account_limit_usd=2000, capacity=CAP, exceptions=late)
    assert not r["passed"] and "trades_a_year_min" in r["exceptions_ignored"]


def test_fomcc_odd_weeks_does_not_qualify():
    odd = {"mean_net_r": .0578, "mean_gross_r": .0656, "mean_over_sd": .0453, "net_usd": 3713.26, "max_drawdown_usd": 5208.74,
           "drawdown_over_annual_net": 4.73, "best_5pct_share_of_net": 3.33, "trades_a_year": 131,
           "by_year": {"2019": {"trades": 77, "net_usd": -290.94}, "2020": {"trades": 131, "net_usd": 726.68},
                       "2021": {"trades": 129, "net_usd": 3185.62}, "2022": {"trades": 105, "net_usd": 91.9}}}
    r = ag.qualification(odd, account_limit_usd=2000)
    assert {"net_r", "gross_r", "mean_over_sd", "drawdown_over_annual_net", "best_5pct_share_of_net"} <= set(r["failed"])
