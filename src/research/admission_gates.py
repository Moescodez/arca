"""Arca research admission gates v2 (owner, 2026-11-13): discovery, qualification, independent validation.

Policy: configs/research_admission_gates_v2.json, explained in docs/research/RESEARCH_ADMISSION_GATES_v2.md.
v2 supersedes v1 (configs/research_admission_gates_v1.json, kept unchanged). Discovery has no numeric barrier:
`signal_screen` only checks a screen's method and reports which horizons meet the reference bar. `qualification`
is the economic pass mark before promotion; it fails closed, and only preregistered, owner-approved exceptions apply.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

POLICY = Path(__file__).resolve().parents[2] / "configs" / "research_admission_gates_v2.json"


@lru_cache(maxsize=1)
def load_policy(path: str = str(POLICY)) -> dict[str, Any]:
    return json.loads(Path(path).read_text())


def required_replications(family_size: int, policy: dict[str, Any] | None = None) -> int:
    s = (policy or load_policy())["discovery"]["signal_screen"]
    return max(s["replications_floor"], s["replications_per_family_member"] * family_size)


def signal_screen(screen: dict[str, Any], policy: dict[str, Any] | None = None) -> dict[str, Any]:
    """Discovery diagnostic, not a gate. `screen` = {"null_causal": bool, "replications": int, "holm_family_size": m,
    "horizons": {name: {"mean_r", "A_p_holm", "B_p_holm"}}}. m is the whole family the p-values were corrected in."""
    p = policy or load_policy()
    s = p["discovery"]["signal_screen"]
    horizons = screen.get("horizons") or {}
    m = screen.get("holm_family_size")
    problems = []
    if screen.get("null_causal") is not True:
        problems.append("the random-entry null is not causal: random entries must come at or after the signal")
    if not horizons:
        problems.append("no horizons")
    if not isinstance(m, int) or m < 2 * len(horizons):
        problems.append(f"holm_family_size must state the whole family (at least {2 * len(horizons)}), got {m!r}")
    elif (screen.get("replications") or 0) < required_replications(m, p):
        problems.append(f"{screen.get('replications')} replications; a family of {m} needs {required_replications(m, p)}")
    meeting = [k for k, h in horizons.items()
               if all(h.get(x) is not None for x in ("mean_r", "A_p_holm", "B_p_holm"))
               and h["mean_r"] >= s["reference_bar_r"] and h["A_p_holm"] < .05 and h["B_p_holm"] < .05]
    return {"kind": "discovery diagnostic (not a gate)", "method_valid": not problems, "problems": problems,
            "horizons_meeting_reference_bar": meeting if not problems else []}


def qualification(primary: dict[str, Any], *, stress_net_r: float | None = None, account_limit_usd: float | None = None,
                  capacity: dict[str, float] | None = None, exceptions: dict[str, dict[str, Any]] | None = None,
                  policy: dict[str, Any] | None = None) -> dict[str, Any]:
    """Economic pass mark on a PRIMARY arm's metrics (the fields `scripts/research/edge_anatomy.py` computes).
    capacity = {"stress_net_r", "volume_share"}. exceptions = {gate_key: {"value", "rationale", "preregistered": True,
    "owner_approved": True}}; any exception missing those is ignored and reported."""
    g = dict((policy or load_policy())["qualification"]["gates"])
    applied, ignored = {}, {}
    for key, ex in (exceptions or {}).items():
        if key in g and ex.get("preregistered") is True and ex.get("owner_approved") is True and ex.get("rationale"):
            applied[key] = {"default": g[key], "value": ex["value"], "rationale": ex["rationale"]}
            g[key] = ex["value"]
        else:
            ignored[key] = "not a gate, or not preregistered, owner-approved and justified"
    gates: dict[str, dict[str, Any]] = {}

    def gate(name: str, value: Any, test) -> None:
        gates[name] = {"value": value, "passed": False if value is None else bool(test(value))}

    gate("net_r", primary.get("mean_net_r"), lambda v: v >= g["net_r_min"])
    gate("stress_3_tick_net_r", stress_net_r, lambda v: v >= g["stress_3_tick_net_r_min"])
    gate("gross_r", primary.get("mean_gross_r"), lambda v: v >= g["gross_r_min"])
    gate("mean_over_sd", primary.get("mean_over_sd"), lambda v: v >= g["mean_over_sd_min"])
    years = [y for y in (primary.get("by_year") or {}).values() if y.get("trades", 0) >= g["year_min_trades"]]
    gate("positive_year_share", (sum(y["net_usd"] > 0 for y in years) / len(years)) if years else None,
         lambda v: v >= g["positive_year_share_min"])
    net = primary.get("net_usd")
    gate("drawdown_over_annual_net", primary.get("drawdown_over_annual_net") if (net or 0) > 0 else None,
         lambda v: v <= g["drawdown_over_annual_net_max"])
    gate("drawdown_inside_account_limit",
         None if account_limit_usd is None or primary.get("max_drawdown_usd") is None else primary["max_drawdown_usd"],
         lambda v: v < account_limit_usd)
    gate("best_5pct_share_of_net", primary.get("best_5pct_share_of_net") if (net or 0) > 0 else None,
         lambda v: v <= g["best_5pct_share_of_net_max"])
    gate("trades_a_year", primary.get("trades_a_year"), lambda v: v >= g["trades_a_year_min"])
    cap = capacity or {}
    gate("capacity_stress_net_r", cap.get("stress_net_r"), lambda v: v >= g["capacity_stress_net_r_min"])
    gate("capacity_volume_share", cap.get("volume_share"), lambda v: v <= g["capacity_volume_share_max"])
    failed = [k for k, v in gates.items() if not v["passed"]]
    return {"kind": "qualification (before promotion; independent validation still required)", "passed": not failed,
            "failed": failed, "gates": gates, "exceptions_applied": applied, "exceptions_ignored": ignored}
