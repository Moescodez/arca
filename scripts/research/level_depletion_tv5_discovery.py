#!/usr/bin/env python3
"""LEVEL-DEPLETION-TV5-v1 DISCOVERY (protocol owner-approved 2026-11-18). Registration, then one analysis of one export.

    .venv/bin/python scripts/research/level_depletion_tv5_discovery.py --plan
    .venv/bin/python scripts/research/level_depletion_tv5_discovery.py --register --dry-run     # on a temporary registry copy
    .venv/bin/python scripts/research/level_depletion_tv5_discovery.py --register --approved    # only after the owner approves the event
    .venv/bin/python scripts/research/level_depletion_tv5_discovery.py --check                   # exit 0 only when registered, not yet analysed
    .venv/bin/python scripts/research/level_depletion_tv5_discovery.py --discover EXPORT.csv     # once

Protocol: docs/research/level_depletion/tv5/LEVEL_DEPLETION_TV5_v1_PROTOCOL.md. Statistics frozen in
src/research/level_depletion_tv5_stats.py. Data: TradingView CME_MINI:NQ1! 5-minute RTH, 2011-11-21..2018-12-31, recorder v2
in RESEARCH mode (preset TV-NQ-LD-DISCOVERY-5M-v1, attended). Three trials (H1-H3), counted. No execution, no P&L.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/tradingview"))
from src.research import experiment_registry as registry  # noqa: E402

SID = "LEVEL_DEPLETION_TV5_V1_DISCOVERY"
OUT = ROOT / "reports/research/level_depletion_tv5_v1"
PINNED = {
    "protocol": "docs/research/level_depletion/tv5/LEVEL_DEPLETION_TV5_v1_PROTOCOL.md",
    "pine_discovery_run": "tradingview/pine/arca_level_depletion_recorder_nq5_discovery_run_v2.pine",
    "pine_core_v2": "tradingview/pine/src/level_depletion_core_v2.pine",
    "python_tracker": "src/research/level_depletion.py",
    "parser": "scripts/tradingview/level_depletion_parity.py",
    "statistics": "src/research/level_depletion_tv5_stats.py",
}
WINDOW = ("20111121", "20181231")
EXPECTED_BARS = 78
TIMESTAMP = "2026-11-18"          # fixed experiment timestamp: the dry run and the real registration get the same id


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def spec() -> dict:
    from src.research import level_depletion_tv5_stats as S
    return {"id": "LEVEL-DEPLETION-TV5-v1-DISCOVERY", "files_sha256": {k: sha(ROOT / v) for k, v in PINNED.items()},
            "preset": "TV-NQ-LD-DISCOVERY-5M-v1", "symbol": "CME_MINI:NQ1! 5-minute RTH, unadjusted prices", "window": WINDOW,
            "hypotheses": {"H1": "touch k >= 3 vs k = 1", "H2": "approach speed top vs bottom causal tercile",
                           "H3": "approach relative volume top vs bottom causal tercile"},
            "outcome": "BREAK vs HOLD at +/-0.5 ATR within 30 minutes (6 five-minute bars); NEITHER/CENSORED unresolved",
            "statistic": "CMH risk difference; strata family x 30-min clock bin x causal volatility tercile; session-cluster bootstrap",
            "bootstrap": S.BOOT, "seed": S.SEED, "alpha_holm": S.ALPHA, "effect_pp": S.EFFECT * 100, "years": S.YEARS,
            "min_years_same_sign": S.MIN_YEARS_SAME_SIGN, "ambiguity_variants": list(S.VARIANTS),
            "supported_requires": ["Holm p < 0.05", "RD >= +7.5 pp and CI lower > 0", "B1 placebo same sign", ">= 5 of 7 years same sign",
                                   "not FRAGILE (random intercept per level; |dist open| tercile split)", "not AMBIGUITY_SENSITIVE"],
            "contradicted": "Holm p < 0.05 and RD < 0 (reported with equal prominence)",
            "units": "primary (non-confluent) touches in complete sessions (78 bars); placebo = LP records",
            "frailty_implementation": "ML random intercept per level, 20-node Gauss-Hermite (numpy/scipy); statsmodels not installed",
            "replication_power_fixed_before_outcomes": {"H1": "UNDERPOWERED (0.665)", "H2": "POWERED (0.812)", "H3": "UNDERPOWERED (0.774)"},
            "stage0_census": "TV-NQ-LD-CENSUS-5M-v2 run 854e0600: FEASIBLE (H1 0.823, H2 0.909, H3 0.888)",
            "exposure": ["2011-11..2018-12 5m used by the wedge and H1 overnight-gap validations (unrelated; levels never examined)",
                         "5m TradingView variant chosen after the 1-minute census NO-GO and after TV-5m touch counts were seen; outcomes never seen",
                         "each test is one of > 812 registered programme trials; registry multiplicity reported beside every p"],
            "trials": 3, "tv5_budget_max": 11, "q5": "separate, information only (not part of this registration)"}


def spec_sha(s: dict | None = None) -> str:
    return hashlib.sha256(json.dumps(s or spec(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def registration_kwargs(s: dict) -> dict:
    return dict(hypothesis="LEVEL-DEPLETION TV5-v1 discovery: H1 touch ordinal, H2 approach speed, H3 approach relative volume "
                           "shift P(BREAK vs HOLD at 0.5 ATR within 30 min) at NQ prior-session and opening-range levels",
                strategy_id=SID, spec_sha256=spec_sha(s),
                parameters={"kind": "tradingview_native_recorder_discovery", "owner_approval": "Approve LEVEL-DEPLETION-TV5-v1 (2026-11-18)",
                            "spec": s, "trials": 3},
                instrument="NQ", timeframe="5m TradingView RTH recorder (no execution)",
                partition="NQ 2011-11-21..2018-12-31 (partially exposed: wedge and H1-gap 5m validations; levels never examined)",
                status="REGISTERED_BEFORE_RUN", timestamp=TIMESTAMP, source="scripts/research/level_depletion_tv5_discovery.py")


def registrations(rows=None):
    rows = registry.read_registry() if rows is None else rows
    return [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == SID]


def register(dry_run: bool, approved: bool) -> dict:
    s = spec()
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


def outcomes_recorded() -> list:
    return [r for r in registry.read_registry() if r.get("event_type") == "experiment_outcome" and r.get("strategy_id") == SID]


def check() -> int:
    regs = registrations()
    if len(regs) != 1 or regs[0]["spec_sha256"] != spec_sha():
        print(f"NOT REGISTERED (or the pinned files changed): {len(regs)} registration(s); current spec {spec_sha()[:12]}")
        return 1
    if outcomes_recorded():
        print("ALREADY ANALYSED: the discovery outcome is recorded; never run again")
        return 2
    print(f"REGISTERED {regs[0]['experiment_id'][:12]}, spec {spec_sha()[:12]}: ready for the one discovery run")
    return 0


def discover(path: Path) -> dict:
    import level_depletion_parity as P
    from src.research import level_depletion_tv5_stats as S
    if check() != 0:
        raise SystemExit("refused: not registered with the current pinned files, or already analysed")
    rec = P.parse(path)
    sess = sorted(s["session"] for s in rec["sessions"])
    problems = []
    if not rec["outcomes"]:
        problems.append("no LO outcome records (the recorder did not run in RESEARCH mode)")
    if any(e["session"] >= "20221101" for e in rec["events"] + rec["placebo_events"]):
        problems.append("events inside a protected window")
    if any(e["session"] < WINDOW[0] or e["session"] > WINDOW[1] for e in rec["events"] + rec["placebo_events"]):
        problems.append("events outside the registered window")
    if not sess or sess[0] > "20111231" or sess[-1] < "20181201":
        problems.append("session records do not cover the window")
    if any(rec[k] for k in ("unterminated", "missing_seq", "dup_seq")):
        problems.append("record integrity failure")
    if problems:
        raise SystemExit("refused, nothing analysed: " + "; ".join(problems))
    complete = {s["session"] for s in rec["sessions"] if s["bars"] == EXPECTED_BARS}
    prep = S.prepare(rec, complete)
    res = S.analyse(prep)
    mt = registry.registry_multiple_testing()
    res.update(spec_sha256=spec_sha(), export_sha256=sha(path), sessions_complete=len(complete),
               registry_context={"registered_trials": mt["registered_trials"], "trials_with_p_values": mt["trials_with_p_values"]},
               completed_at=datetime.now(timezone.utc).isoformat(),
               limitations=["TradingView feed and roll schedule (parity: 546/546 real, 504/505 placebo on 2025 data)",
                            "5-minute resolution: SAME_BAR_AMBIGUOUS handled by bounds", "observational: level strength and depletion not fully separable",
                            "partially exposed discovery data (see spec.exposure)", "probability result only; no trading or profitability claim"])
    OUT.mkdir(parents=True, exist_ok=True)
    body = json.dumps(res, indent=1, default=str)
    (OUT / "DISCOVERY_RESULT.json").write_text(body)
    h = hashlib.sha256(body.encode()).hexdigest()
    (OUT / "DISCOVERY_RESULT.sha256").write_text(h)
    registry.record_spec_experiment_outcome(strategy_id=SID, spec_sha256=spec_sha(),
                                            outcome={"results_sha256": h, "study_verdict": res["study_verdict"],
                                                     "verdicts": {t: v["verdict"] for t, v in res["tests"].items()},
                                                     "p_holm": {t: v["primary"].get("holm_p") for t, v in res["tests"].items()}},
                                            status=res["study_verdict"], source="scripts/research/level_depletion_tv5_discovery.py",
                                            recorded_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", action="store_true")
    g.add_argument("--register", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--discover", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--approved", action="store_true")
    a = ap.parse_args()
    if a.plan:
        print(json.dumps({"spec_sha256": spec_sha(), "spec": spec()}, indent=1))
    elif a.register:
        print(json.dumps(register(a.dry_run, a.approved), indent=1, default=str))
    elif a.check:
        return check()
    else:
        r = discover(a.discover)
        print(json.dumps({"study_verdict": r["study_verdict"], "verdicts": {t: v["verdict"] for t, v in r["tests"].items()}}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
