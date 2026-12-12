"""The pre-specified FOMCC dependence check, exercised on synthetic bars only (no market data)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pandas as pd

from src.paper_execution import topstep_rules as tr
from src.research import mnq_fomcc as F
from tests.test_mnq_fomcc import DAYS, _synthetic_minutes

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/research/mnq_fomcc_dependence_check.py"


def _load():
    spec = importlib.util.spec_from_file_location("dep_check", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_rebuild_economics_benchmark_and_clusters_on_a_synthetic_run(tmp_path):
    spec, spec_sha = F.load_spec(F.SPEC)
    sessions = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2021-01-19", "2021-03-12")]
    F.run_stage(tmp_path, market="MNQ", data=_synthetic_minutes(sessions), spec=spec, spec_sha=spec_sha,
                calendar=tr.Calendar("synthetic"), evaluation=sessions, feed={"kind": "synthetic"}, days=DAYS)
    mod = _load()
    assert mod.main(["--run-dir", str(tmp_path), "--out", str(tmp_path / "out")]) == 0
    d = json.loads((tmp_path / "out" / "DEPENDENCE_CHECK.json").read_text())
    assert d["frozen_verdict"] is None and "does not change the frozen verdict" in d["kind"]
    assert all(v == [] for v in d["rebuild_mismatches"].values())
    e = d["economics"]
    assert e["ALL"]["trades"] == e["PRIMARY"]["trades"] + e["CONTROL"]["trades"] and e["STRESS"]["trades"] == e["PRIMARY"]["trades"]
    assert d["slippage_check"]["mean_extra_ticks_stress_vs_primary"] == d["slippage_check"]["expected"] == 2
    assert e["PRIMARY"]["mean_net_usd"] > 0 > e["CONTROL"]["mean_net_usd"]          # synthetic: even sessions rise
    assert d["contrast"]["even_minus_odd_mean_net_usd"] > 0 and d["contrast"]["cycles"] >= 2
    u = d["uncertainty"]["PRIMARY"]["mean_net_r"]
    assert {"iid_p5", "cycle_cluster_p5", "week_cluster_p5", "cr1_cycle", "cr1_week"} <= set(u)
    assert d["supplementary_label"] in ("DEPENDENCE_ROBUST", "NOT_ROBUST_TO_CYCLE_DEPENDENCE")


def test_cycle_assignment_is_the_inter_meeting_period():
    mod = _load()
    assert mod.cycle_of("2021-01-27", DAYS) == "2021-01-27"      # statement day opens its own period
    assert mod.cycle_of("2021-01-26", DAYS) < "2021-01-27"        # the day before belongs to the previous period
    assert mod.week_of("2021-01-27") == "2021-W04"
