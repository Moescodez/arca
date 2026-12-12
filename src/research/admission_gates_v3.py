"""Research admission gates v3 (adopted 2026-11-25): v2 in full, plus G1–G8. Fails closed: a missing input fails.

Policy: configs/research_admission_gates_v3.json. Doc: docs/research/RESEARCH_ADMISSION_GATES_v3.md.
v2's evaluator (`admission_gates.py`) and policy are unchanged and are called here for the economic gates.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

from src.research import admission_gates as v2

POLICY = Path(__file__).resolve().parents[2] / "configs" / "research_admission_gates_v3.json"


def load_policy(path: Path = POLICY) -> Dict[str, Any]:
    return json.loads(Path(path).read_text())


def _gate(value, test) -> Dict[str, Any]:
    return {"value": value, "passed": False if value is None else bool(test(value))}


def pre_registration(spec_checks: Dict[str, Any], policy: Optional[Dict] = None) -> Dict[str, Any]:
    """spec_checks = {"precedent_check_recorded": bool, "r_unit": "atr_floor"|"fixed_vol"|"bps"|other,
    "atr_floor_multiple": float|None, "synthetic_r_sd": float|None, "power_from_structure": bool}."""
    p = (policy or load_policy())["pre_registration"]
    g2 = p["G2_stable_risk_unit"]
    unit = spec_checks.get("r_unit")
    if unit == "bps":
        g2_ok = {"value": "bps", "passed": True}
    elif unit in ("atr_floor", "fixed_vol"):
        floor_ok = unit == "fixed_vol" or (spec_checks.get("atr_floor_multiple") or 0) >= g2["atr_floor_multiple"]
        sd = spec_checks.get("synthetic_r_sd")
        g2_ok = {"value": {"unit": unit, "synthetic_r_sd": sd}, "passed": bool(floor_ok and sd is not None and sd < g2["synthetic_r_sd_max"])}
    else:
        g2_ok = {"value": unit, "passed": False}
    gates = {"G1_precedent_check": _gate(spec_checks.get("precedent_check_recorded"), lambda v: v is True),
             "G2_stable_risk_unit": g2_ok,
             "G3_power_from_structure": _gate(spec_checks.get("power_from_structure"), lambda v: v is True)}
    return {"stage": "pre_registration", "gates": gates, "passed": all(g["passed"] for g in gates.values())}


def qualification(primary: Dict[str, Any], *, dsr_family_effective: Optional[float], dsr_programme_effective: Optional[float],
                  programme_t: Optional[float], family: Optional[Dict[str, Any]] = None, policy: Optional[Dict] = None,
                  **v2_kwargs) -> Dict[str, Any]:
    """v2 qualification on the primary arm, plus G4–G6. family = {"configs", "spa_p", "stepm_selected", "pbo"} when the
    candidate was chosen from a family on one window (omit only if it was a single preregistered configuration)."""
    q = (policy or load_policy())["qualification_additions"]
    base = v2.qualification(primary, **v2_kwargs)
    gates = {"G4_dsr_family_effective": _gate(dsr_family_effective, lambda v: v >= q["G4_dsr_min"]),
             "G4_dsr_programme_effective": _gate(dsr_programme_effective, lambda v: v >= q["G4_dsr_min"]),
             "G5_programme_t": _gate(programme_t, lambda v: v >= q["G5_programme_t_min"])}
    if family is not None and family.get("configs", 0) >= q["G6_family_min_configs"]:
        sel = (family.get("spa_p") is not None and family["spa_p"] < q["G6_spa_p_max"]) or family.get("stepm_selected") is True
        gates["G6_family_selection"] = {"value": {"spa_p": family.get("spa_p"), "stepm_selected": family.get("stepm_selected")},
                                        "passed": bool(sel)}
        gates["G6_pbo"] = _gate(family.get("pbo"), lambda v: v <= q["G6_pbo_max"])
    elif family is None:
        gates["G6_family_declared"] = {"value": None, "passed": False}
    v3_pass = all(g["passed"] for g in gates.values())
    return {"stage": "qualification", "v2": base, "v3_gates": gates,
            "passed": bool(base.get("passed")) and v3_pass}


def forward_protocol(protocol: Dict[str, Any], policy: Optional[Dict] = None) -> Dict[str, Any]:
    """G7: a forward protocol must declare both e-processes with R bounds."""
    need = ("e_process_edge", "e_process_futility", "loss_bound_R", "gain_bound_R")
    missing = [k for k in need if protocol.get(k) in (None, "", False)]
    return {"stage": "forward", "G7_e_process_declared": {"missing": missing, "passed": not missing}}


def funded_claim(p_pass: Optional[float], p_baseline: Optional[float], out_of_sample: bool, policy: Optional[Dict] = None) -> Dict[str, Any]:
    m = (policy or load_policy())["funded_claims"]["G8_pass_minus_zero_edge_baseline_min"]
    diff = None if p_pass is None or p_baseline is None else p_pass - p_baseline
    return {"stage": "funded_claim", "G8": {"value": diff, "out_of_sample": out_of_sample,
                                           "passed": bool(out_of_sample and diff is not None and diff >= m)}}
