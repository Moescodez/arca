#!/usr/bin/env python3
"""MNQ-SWEEP-IFVG-v2-TV (owner 2026-11-18/19, TradingView only). Registration, then ONE analysis of four exports.

    .venv/bin/python scripts/research/sweep_ifvg_v2_study.py --plan
    .venv/bin/python scripts/research/sweep_ifvg_v2_study.py --register --dry-run     # on a temporary registry copy
    .venv/bin/python scripts/research/sweep_ifvg_v2_study.py --register --approved    # only after the owner approves the exact event
    .venv/bin/python scripts/research/sweep_ifvg_v2_study.py --check                  # 0 = registered with the pinned files, not run
    .venv/bin/python scripts/research/sweep_ifvg_v2_study.py --run                    # once, after the four RESEARCH exports exist

Spec docs/research/sweep_ifvg/SPEC_v2_TV.json. Exports come from the registered presets TV-NQ-SX-{DISC,REPL}-{ARMS,CTRL}-5M-v2
(scripts/mac/tradingview_sweep_ifvg_v2_research.sh). Analysis frozen in src/research/sweep_ifvg_tv_stats.py.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as registry  # noqa: E402

SID = "MNQ_SWEEP_IFVG_V2_TV"
OUT = ROOT / "reports/research/sweep_ifvg_v2"
TIMESTAMP = "2026-11-19"          # fixed: the dry run and the real registration get the same experiment id
PINNED = {
    "spec": "docs/research/sweep_ifvg/SPEC_v2_TV.json",
    "pine_core": "tradingview/pine/src/sweep_ifvg_core_v2.pine",
    "pine_discovery_arms": "tradingview/pine/arca_sweep_ifvg_nq5_discovery_arms_run_v2.pine",
    "pine_discovery_controls": "tradingview/pine/arca_sweep_ifvg_nq5_discovery_controls_run_v2.pine",
    "pine_replication_arms": "tradingview/pine/arca_sweep_ifvg_nq5_replication_arms_run_v2.pine",
    "pine_replication_controls": "tradingview/pine/arca_sweep_ifvg_nq5_replication_controls_run_v2.pine",
    "pine_generator": "scripts/tradingview/build_sweep_ifvg.py",
    "python_twin": "src/research/sweep_ifvg_tv.py",
    "export_hooks": "src/research/sweep_ifvg_tv_hooks.py",
    "analysis": "src/research/sweep_ifvg_tv_stats.py",
    "statistics": "src/research/sweep_ifvg_stats.py",
    "tests_twin": "tests/test_sweep_ifvg_tv.py",
    "tests_analysis": "tests/test_sweep_ifvg_tv_stats.py",
    "study_script": "scripts/research/sweep_ifvg_v2_study.py",
}
EXPORTS = {"disc_arms": "TV-NQ-SX-DISC-ARMS-5M-v2", "disc_ctrl": "TV-NQ-SX-DISC-CTRL-5M-v2",
           "repl_arms": "TV-NQ-SX-REPL-ARMS-5M-v2", "repl_ctrl": "TV-NQ-SX-REPL-CTRL-5M-v2"}


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def spec() -> dict:
    census = json.loads((OUT / "CENSUS_v2.json").read_text()) if (OUT / "CENSUS_v2.json").exists() else {}
    selftest = json.loads((OUT / "SELFTEST_v2.json").read_text()) if (OUT / "SELFTEST_v2.json").exists() else {}
    return {"id": "MNQ-SWEEP-IFVG-v2-TV", "files_sha256": {k: sha(ROOT / v) for k, v in PINNED.items()},
            "presets": EXPORTS, "symbol": "CME_MINI:NQ1! 5-minute, extended hours, unadjusted prices; MNQ economics",
            "windows": {"discovery": "2011-11-21..2018-12-31 (TradingView extended-hours depth; partly exposed)",
                        "replication_consumed": "2019-01-02..2022-10-31 (consistency only)"},
            "primary": "Arm B (sweep + bullish IFVG), fixed 1.5R, base cost 1 tick",
            "hypotheses": {"H1": "B mean net R > 0", "H2": "B > pooled matched controls C_B", "H3": "B > A (IFVG increment)",
                           "H4": "A > pooled matched controls C_A"},
            "statistics": "H1 session-cluster sign flip; H2-H4 session-cluster bootstrap of the mean difference (10,000, seed 2341); Holm alpha 0.05",
            "verdict_rule": "INVALID_TEST / INSUFFICIENT_EVIDENCE (< 60 B trades) / SUPPORTED_CANDIDATE (H1-H3 pass Holm, B stress > 0 with fills, "
                            "B replication > 0) / NO_SUPPORTED_EDGE",
            "trials": 8, "exploratory": ["R1", "R2", "LIQ (v1 liquidity target)"], "controls": "benchmark arms, not trials",
            "gates_passed_before_registration": {
                "selftest": {"verdict": selftest.get("verdict"), "records": selftest.get("exact")},
                "census": {"verdict": census.get("verdict"), "arm_b_upper_bound": census.get("reference_signals"),
                           "complete_sessions": census.get("sessions_complete_78"), "sha256": sha(OUT / "CENSUS_v2.json") if census else None}},
            "exposure": ["2011-11..2018-12 5m NQ1! used by wedge and H1-gap validations and LD-TV5 (prior-day and opening-range levels)",
                         "v1 Databento census counts (2010-14) and the v2 TradingView census counts were seen; no outcome of any version was seen",
                         "each test is one of > 812 registered programme trials; programme multiplicity reported beside every p"],
            "limitations": ["TradingView-native results cannot support promotion (look-ahead warning policy)",
                            "5-minute bars: intrabar order unknown; stop assumed first", "NQ prices with MNQ economics",
                            "controls start once 20 earlier Arm B signals exist (about mid-2012 in discovery)"]}


def spec_sha(s: dict | None = None) -> str:
    return hashlib.sha256(json.dumps(s or spec(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def registration_kwargs(s: dict) -> dict:
    return dict(hypothesis="MNQ long after a sell-side liquidity sweep (prior RTH, Asia or London low) and reclaim, confirmed by a bullish "
                           "inversion of a bearish 5-minute FVG (Arm B), exiting at a fixed 1.5R, has positive after-cost expectancy that exceeds "
                           "matched random long entries with the same exits and exceeds sweep-and-reclaim alone (Arm A).",
                strategy_id=SID, spec_sha256=spec_sha(s),
                parameters={"kind": "tradingview_native_recorder_discovery", "owner_directive": "2026-11-18 v2 fixed-R; TradingView only; 2026-11-19 census FEASIBLE",
                            "spec": s, "trials": 8},
                instrument="MNQ (NQ1! prices)", timeframe="5m TradingView extended hours recorder; account replay in ARCA",
                partition="NQ 2011-11-21..2018-12-31 discovery (partly exposed); 2019-01-02..2022-10-31 replication (consumed)",
                status="REGISTERED_BEFORE_RUN", timestamp=TIMESTAMP, source="scripts/research/sweep_ifvg_v2_study.py")


def registrations(rows=None):
    rows = registry.read_registry() if rows is None else rows
    return [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == SID]


def register(dry_run: bool, approved: bool) -> dict:
    s = spec()
    if s["gates_passed_before_registration"]["census"]["verdict"] != "CENSUS_FEASIBLE" or s["gates_passed_before_registration"]["selftest"]["verdict"] != "PARITY_PASS":
        raise SystemExit("refused: self-test PASS and census FEASIBLE are required before registration")
    if dry_run:
        old = registry.PATH
        tmp = Path(tempfile.mkdtemp()) / "experiment_registry.jsonl"
        shutil.copy2(old, tmp)
        before = sha(old)
        registry.PATH = tmp
        try:
            registry.register_experiment(**registration_kwargs(s))
            rows = registry.read_registry()
        finally:
            registry.PATH = old
        ev = registrations(rows)[-1]
        return {"dry_run": True, "real_registry_unchanged": sha(old) == before, "rows_on_copy": len(rows), "event": ev}
    if not approved:
        raise SystemExit("refused: --approved is required (owner approval of the exact dry-run event)")
    if registrations():
        raise SystemExit(f"refused: {SID} already registered")
    registry.register_experiment(**registration_kwargs(s))
    return {"registered": registrations()[-1]}


def outcomes_recorded():
    return [r for r in registry.read_registry() if r.get("event_type") == "experiment_outcome" and r.get("strategy_id") == SID]


def check() -> int:
    regs = registrations()
    if len(regs) != 1 or regs[0]["spec_sha256"] != spec_sha():
        print(f"NOT REGISTERED (or the pinned files changed): {len(regs)} registration(s); current spec {spec_sha()[:12]}")
        return 1
    if outcomes_recorded() or (OUT / "RESULTS_v2.json").exists():
        print("ALREADY RUN: never run again")
        return 2
    print(f"REGISTERED {regs[0]['experiment_id'][:12]}, spec {spec_sha()[:12]}: ready for the one run")
    return 0


def run() -> dict:
    from src.research import sweep_ifvg_tv_hooks as H
    from src.research import sweep_ifvg_tv_stats as T
    if check() != 0:
        raise SystemExit("refused: not registered with the current pinned files, or already run")
    paths = {k: OUT / f"export_{p}.csv" for k, p in EXPORTS.items()}
    missing = [str(p) for p in paths.values() if not p.exists()]
    if missing:
        raise SystemExit("refused, nothing analysed: missing exports " + ", ".join(missing))
    recs, invalid = {}, []
    for k, p in paths.items():
        rows = list(csv.DictReader(io.StringIO(p.read_bytes().decode("utf-8-sig"))))
        parsed = H.parse(rows)
        win, part = ("discovery" if k.startswith("disc") else "replication"), ("ARMS" if k.endswith("arms") else "CONTROLS")
        chk = H.research_export(rows, EXPORTS[k], win, part)
        if chk["verdict"] != "EXPORT_OK":
            invalid.append(f"{EXPORTS[k]}: {chk['verdict']}")
        recs[k] = parsed["records"]
    ss = [r for r in recs["disc_arms"] if r[0] == "SS"]
    share = sum(1 for r in ss if r[2] == "78") / len(ss) if ss else 0
    if share < .80:
        invalid.append(f"discovery complete-session share {share:.1%} < 80%")
    res = T.analyse(recs["disc_arms"], recs["disc_ctrl"], recs["repl_arms"], recs["repl_ctrl"], invalid)
    ledgers = res.pop("ledgers")
    mt = registry.registry_multiple_testing()
    res.update(spec_sha256=spec_sha(), study_id="MNQ-SWEEP-IFVG-v2-TV", invalid_reasons=invalid, discovery_complete_share=share,
               exports_sha256={k: sha(p) for k, p in paths.items()}, completed_at=datetime.now(timezone.utc).isoformat(),
               registry_context={"registered_trials": mt["registered_trials"], "trials_with_p_values": mt["trials_with_p_values"]},
               limitations=spec()["limitations"])
    body = json.dumps(res, indent=1, default=str)
    (OUT / "RESULTS_v2.json").write_text(body)
    h = hashlib.sha256(body.encode()).hexdigest()
    (OUT / "RESULTS_v2.sha256").write_text(h)
    (OUT / "LEDGERS_v2.json").write_text(json.dumps(ledgers, default=str))
    registry.record_spec_experiment_outcome(strategy_id=SID, spec_sha256=spec_sha(),
                                            outcome={"results_sha256": h, "study_verdict": res["verdict"]["verdict"],
                                                     "p_holm": {k: v["holm_p"] for k, v in res["tests"].items()}},
                                            status=res["verdict"]["verdict"], source="scripts/research/sweep_ifvg_v2_study.py",
                                            recorded_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    for f in ("--plan", "--register", "--dry-run", "--approved", "--check", "--run"):
        ap.add_argument(f, action="store_true")
    a = ap.parse_args()
    if a.plan:
        print(json.dumps({"spec_sha256": spec_sha(), **spec()}, indent=1))
    elif a.register:
        print(json.dumps(register(a.dry_run, a.approved), indent=1, default=str))
    elif a.check:
        return check()
    elif a.run:
        r = run()
        print(json.dumps({"verdict": r["verdict"], "tests": r["tests"]}, indent=1, default=str))
    else:
        ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
