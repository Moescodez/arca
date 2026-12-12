"""Gates v3: v2 unchanged underneath; G1-G8 fail closed."""
from src.research import admission_gates as v2
from src.research import admission_gates_v3 as v3
from tests.test_admission_gates import CAP, STRONG


def test_v3_policy_extends_v2_without_changing_it():
    p = v3.load_policy()
    assert p["id"] == "ARCA-RESEARCH-ADMISSION-GATES-v3" and "v2" in p["extends"]
    assert v2.load_policy()["id"] == "ARCA-RESEARCH-ADMISSION-GATES-v2"
    q = p["qualification_additions"]
    assert (q["G4_dsr_min"], q["G5_programme_t_min"], q["G6_spa_p_max"], q["G6_pbo_max"]) == (0.95, 3.0, 0.05, 0.20)


def test_pre_registration_gates():
    ok = {"precedent_check_recorded": True, "r_unit": "atr_floor", "atr_floor_multiple": 0.25, "synthetic_r_sd": 1.4,
          "power_from_structure": True}
    assert v3.pre_registration(ok)["passed"]
    assert not v3.pre_registration({**ok, "synthetic_r_sd": 17.0})["passed"]          # NOISEBAND-like R unit
    assert not v3.pre_registration({**ok, "atr_floor_multiple": 0.1})["passed"]
    assert not v3.pre_registration({**ok, "precedent_check_recorded": None})["passed"]  # missing input fails
    assert v3.pre_registration({**ok, "r_unit": "bps", "synthetic_r_sd": None})["passed"]


def test_qualification_needs_v2_and_v3():
    kw = dict(stress_net_r=.08, account_limit_usd=2000.0, capacity=CAP)
    fam = {"configs": 15, "spa_p": 0.01, "stepm_selected": True, "pbo": 0.1}
    good = v3.qualification(STRONG, dsr_family_effective=0.97, dsr_programme_effective=0.96, programme_t=3.4, family=fam, **kw)
    assert good["v2"]["passed"] and good["passed"]
    c1_like = v3.qualification(STRONG, dsr_family_effective=0.54, dsr_programme_effective=0.09, programme_t=1.6,
                               family={"configs": 15, "spa_p": 0.27, "stepm_selected": False, "pbo": 0.16}, **kw)
    assert not c1_like["passed"] and not c1_like["v3_gates"]["G6_family_selection"]["passed"]
    assert not v3.qualification(STRONG, dsr_family_effective=None, dsr_programme_effective=0.99, programme_t=4.0,
                                family=fam, **kw)["passed"]
    assert not v3.qualification(STRONG, dsr_family_effective=0.99, dsr_programme_effective=0.99, programme_t=4.0,
                                family=None, **kw)["passed"]                                  # family must be declared


def test_forward_and_funded_claims():
    assert not v3.forward_protocol({"e_process_edge": True})["G7_e_process_declared"]["passed"]
    assert v3.forward_protocol({"e_process_edge": True, "e_process_futility": True, "loss_bound_R": 2,
                                "gain_bound_R": 3})["G7_e_process_declared"]["passed"]
    assert not v3.funded_claim(0.69, 0.28, out_of_sample=False)["G8"]["passed"]              # in-sample C1 ledger
    assert v3.funded_claim(0.50, 0.30, out_of_sample=True)["G8"]["passed"]
    assert not v3.funded_claim(0.28, 0.22, out_of_sample=True)["G8"]["passed"]
