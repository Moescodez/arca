#!/usr/bin/env python3
"""VOLMAN-INDEX-v2.1 (ES) registration helper. No price data is read by this script.

    .venv/bin/python scripts/research/volman_v2_study.py --plan
    .venv/bin/python scripts/research/volman_v2_study.py --register --dry-run            # both trials, on a registry COPY
    .venv/bin/python scripts/research/volman_v2_study.py --register --approved --trial A # real, after owner approval
    .venv/bin/python scripts/research/volman_v2_study.py --register --approved --trial B --mode E1

The pinned files (spec, addendum, access exception, Pine core and generated scripts, twin, builder) are hashed into one spec
digest, so any change after approval produces a different event. A real registration refuses unless
docs/research/vol_managed/GATES_v2_1.json records census PASS and self-test PASS (owner-transcribed) and, for trial B with
mode E1, the owner's E1 approval text.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as registry  # noqa: E402

TIMESTAMP = "2026-11-19"
VM = ROOT / "docs/research/vol_managed"
GATES = VM / "GATES_v2_1.json"
PINNED = [
    "docs/research/vol_managed/SPEC_v2_TV.json",
    "docs/research/vol_managed/SPEC_v2_1_ADDENDUM.json",
    "docs/research/vol_managed/E1_ACCESS_EXCEPTION_v1.md",
    "tradingview/pine/src/volman_core_v1.pine",
    "tradingview/pine/arca_volman_study_v1.pine",
    "tradingview/pine/arca_volman_selftest_v1.pine",
    "tradingview/pine/arca_volman_census_v1.pine",
    "tradingview/pine/arca_volman_selftest_run_v1.pine",
    "tradingview/pine/arca_volman_census_w1_run_v1.pine",
    "tradingview/pine/arca_volman_census_w2_run_v1.pine",
    "src/research/volman_tv_hooks.py",
    "src/research/volman_tv.py",
    "scripts/tradingview/build_volman.py",
]
TRIALS = {
    "A": dict(strategy_id="VOLMAN_ES_W1_V2_1", partition="ES1! daily first bar..2022-10-31 (development, reused; 2021-22 possibly exposed)",
              hypothesis="Managed ES (w = min(2, sigma_star/sigma_hat_20)) net Sharpe exceeds constant 1x exposure (HAC one-sided), "
                         "SPEC_v2_TV decision rule; 2020-01..2022-10 reported inside, not independent.",
              role="CONFIRMATORY (evaluation A)"),
    "B": dict(strategy_id="VOLMAN_ES_W2_V2_1_{mode}", partition="ES1! daily 2024-11-01..2025-12-31 (development, heavily reused)",
              hypothesis="Exploratory recent-regime evaluation of the unchanged rule (E1) or the declared variant v2-GAP (E2) against "
                         "constant and matched exposure; no confirmatory claim.",
              role="EXPLORATORY (evaluation B)"),
}


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def pins() -> dict[str, str]:
    return {f: sha(ROOT / f) for f in PINNED}


def spec_sha() -> str:
    return hashlib.sha256(json.dumps(pins(), sort_keys=True).encode()).hexdigest()


def gates() -> dict:
    return json.loads(GATES.read_text()) if GATES.exists() else {}


def kwargs(trial: str, mode: str) -> dict:
    t = TRIALS[trial]
    sid = t["strategy_id"].format(mode=mode)
    return dict(hypothesis=t["hypothesis"], strategy_id=sid, spec_sha256=spec_sha(), instrument="ES (CME_MINI:ES1!, MES economics)",
                timeframe="1D", partition=t["partition"], status="PREREGISTERED", timestamp=TIMESTAMP,
                parameters={"role": t["role"], "estimator_mode": "W1" if trial == "A" else mode, "pinned_files": pins(),
                            "evidence_grade": "TradingView-native, owner-transcribed", "family": "LONG_TERM_ALLOCATION",
                            "broker_execution_enabled": False},
                source="scripts/research/volman_v2_study.py")


def dry_run(mode: str) -> dict:
    tmp = Path(tempfile.mkdtemp()) / "experiment_registry.jsonl"
    shutil.copy2(registry.PATH, tmp)
    before = sha(registry.PATH)
    old = registry.PATH
    registry.PATH = tmp
    try:
        for trial in ("A", "B"):
            registry.register_experiment(**kwargs(trial, mode))
        rows = registry.read_registry()
    finally:
        registry.PATH = old
    events = [r for r in rows[-2:]]
    return {"dry_run": True, "PROVISIONAL": "re-issued if any pinned file changes (e.g. after the self-test)",
            "real_registry_unchanged": sha(registry.PATH) == before, "spec_sha256": spec_sha(),
            "events": [{k: e[k] for k in ("event_id", "experiment_id", "strategy_id", "spec_sha256", "dataset_partition", "historical_status")}
                       for e in events]}


def record_gates() -> dict:
    """Copy the workflow results (reports/research/volman_v2/) into GATES_v2_1.json. Never sets an approval."""
    out = ROOT / "reports/research/volman_v2"
    load = lambda n: json.loads((out / n).read_text()) if (out / n).exists() else {}
    st, c1, c2 = load("SELFTEST_v1.json"), load("CENSUS_W1_v1.json"), load("CENSUS_W2_v1.json")
    g = gates()
    g["selftest"] = "PASS 3/3" if st.get("verdict") == "PARITY_PASS" else f"NOT PASSED ({st.get('verdict', 'missing')})"
    ok = c1.get("verdict") == "CENSUS_FEASIBLE" and c2.get("verdict") == "CENSUS_FEASIBLE"
    g["census"] = "PASS" if ok else f"NOT PASSED (W1 {c1.get('verdict', 'missing')}, W2 {c2.get('verdict', 'missing')})"
    g["evidence"] = {n: hashlib.sha256((out / n).read_bytes()).hexdigest() for n in ("SELFTEST_v1.json", "CENSUS_W1_v1.json", "CENSUS_W2_v1.json")
                     if (out / n).exists()}
    g["census_summary"] = {k: {f: d.get(f) for f in ("first_bar", "covered_through", "bars", "evaluated_years_after_warmup", "years", "rolls",
                                                     "rolls_outside_quarter_months", "bar_open_hhmm_start_end", "mes_first_bar")}
                           for k, d in (("W1", c1), ("W2", c2)) if d}
    GATES.write_text(json.dumps(g, indent=2) + "\n")
    return g


def check() -> int:
    """0 if both trials are registered with the CURRENT pinned files; else 1. Used by the study-session launcher."""
    rows = registry.read_registry()
    want = {kwargs("A", "E1")["strategy_id"], kwargs("B", "E1")["strategy_id"]}
    regs = {r["strategy_id"]: r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") in want}
    ok = len(regs) == 2 and all(r["spec_sha256"] == spec_sha() for r in regs.values())
    print("REGISTERED with current pinned files" if ok else f"NOT READY: {len(regs)}/2 registered; current spec {spec_sha()[:12]}")
    return 0 if ok else 1


def register(trial: str, mode: str) -> dict:
    g = gates()
    if g.get("census") != "PASS" or g.get("selftest") != "PASS 3/3":
        raise SystemExit("refused: census PASS and self-test PASS 3/3 must be recorded in GATES_v2_1.json first")
    if trial == "B" and mode == "E1" and not g.get("e1_approval"):
        raise SystemExit("refused: the owner's E1 access approval is not recorded")
    if trial == "B" and mode not in ("E1", "E2"):
        raise SystemExit("refused: trial B needs --mode E1 or E2")
    k = kwargs(trial, mode)
    if any(r.get("strategy_id") == k["strategy_id"] and r.get("event_type") == "experiment_registration" for r in registry.read_registry()):
        raise SystemExit(f"refused: {k['strategy_id']} already registered")
    registry.register_experiment(**k)
    out = {"registered": k["strategy_id"], "spec_sha256": k["spec_sha256"]}
    if trial == "B" and mode == "E1":
        doc = VM / "E1_ACCESS_EXCEPTION_v1.md"
        ev = {"event_type": "research_decision", "decision_id": "VOLMAN-E1-ACCESS-EXCEPTION-v1", "instrument": "ES (CME_MINI:ES1! daily)",
              "protected_dates": "2022-11-01..2024-10-31", "fields": "back-adjusted and raw last-trade daily closes only",
              "use": "volatility estimator only (sigma_star, sigma_hat_20); no position, P&L, metric or display for these dates",
              "exposure_label": "ESTIMATOR_ONLY_AGGREGATE", "affected_reservations": ["TF-MNQ-HTF-RECLAIM-INDEPENDENT-01", "TF-MNQ-C1-INDEPENDENT-01/-A1"],
              "owner_approval": g["e1_approval"], "document": str(doc.relative_to(ROOT)), "document_sha256": sha(doc),
              "for_strategy_id": k["strategy_id"], "spec_sha256": k["spec_sha256"], "recorded_at": TIMESTAMP, "broker_execution_enabled": False}
        ev["event_id"] = hashlib.sha256(json.dumps(["volman-e1-access", k["spec_sha256"]]).encode()).hexdigest()
        out["e1_access_recorded"] = registry.append_event(ev)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--record-gates", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--approved", action="store_true")
    ap.add_argument("--trial", choices=["A", "B"])
    ap.add_argument("--mode", default="E1", choices=["E1", "E2"])
    a = ap.parse_args()
    if a.check:
        return check()
    if a.record_gates:
        print(json.dumps(record_gates(), indent=1))
    elif a.plan:
        print(json.dumps({"spec_sha256": spec_sha(), "pins": pins(), "gates": gates()}, indent=1))
    elif a.register and a.dry_run:
        print(json.dumps(dry_run(a.mode), indent=1))
    elif a.register and a.approved and a.trial:
        print(json.dumps(register(a.trial, a.mode), indent=1))
    else:
        ap.error("use --plan, --register --dry-run, or --register --approved --trial A|B")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
