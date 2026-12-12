"""ALPHA-SCAN v2 (Sleeve A): freeze the spec, then register its one trial. Opens no price data.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/alpha_scan_v2_freeze.py                  # dry run: print the spec
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/alpha_scan_v2_freeze.py --write          # freeze
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/alpha_scan_v2_freeze.py --register --approval "owner words"

**Order (owner, 2026-12-04).** The engine is built first. Then comes the counts-only admission, which records
ALPHA-SCAN-v2-ADMISSION-PASSED. After it, this script freezes the spec and registers the trial. The code freeze and the
single run come last.

**What the frozen JSON pins**
- the definitions text: ALPHA_SCAN_v2_SPEC_FOR_APPROVAL.md §3–§7 and its pre-freeze clarifications §9, by sha256;
- the power protocol;
- the binding counts run (run 4);
- the proposal and its checker verdict;
- the admission decision, its report and the code hashes and runtime it carries;
- the data binding to the PRE-EARN receipt manifest, cross-checked against the registry and the admission;
- α = 0.10, the owner's ruling before the freeze, with the simulated sizes of every decision condition disclosed;
- the power of the SHORTLIST conjunction (red-team v2 S5), computed by the engine on simulated data only;
- the engine's INTERPRETATIONS, verbatim.

**Refusals (before anything is written).** The freeze and the registration each require exactly one
ADMISSION-PASSED for the receipt manifest whose code map equals the current files, with the same Python and NumPy
versions, and whose report on disk has the hash the admission recorded. `--register` also requires the current code to
equal the spec's admission pins, so the registration is never written for code the admission did not see.

**`--register`** records the owner's approval (research_decision ALPHA-SCAN-v2-OWNER-APPROVAL, with the spec hash and
the owner's words), then the trial registration.
- A rerun completes any missing event.
- An event already present with another spec hash is refused. A change needs a new version.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

DOC = ROOT / "docs" / "research" / "alpha_scan"
SPEC = DOC / "SPEC_ALPHA_SCAN_v2.json"
SHA = DOC / "SPEC_ALPHA_SCAN_v2.sha256"
DEFINITIONS = DOC / "ALPHA_SCAN_v2_SPEC_FOR_APPROVAL.md"
PROTOCOL = DOC / "POWER_PROTOCOL_v2.md"
RED_TEAMS = (DOC / "RED_TEAM_PRE_REG_ALPHA_SCAN_v1.md", DOC / "RED_TEAM_PRE_REG_ALPHA_SCAN_v2.md")
PROPOSAL = ROOT / "docs" / "research" / "proposals" / "ALPHA_SCAN_v2_AS03.yaml"
PROPOSAL_CHECK = DOC / "ALPHA_SCAN_v2_AS03.check.json"
PE_SPEC = ROOT / "docs" / "research" / "pre_earn" / "SPEC_PRE_EARN_DRIFT_v1.json"
PE_SHA = ROOT / "docs" / "research" / "pre_earn" / "SPEC_PRE_EARN_DRIFT_v1.sha256"
COUNTS = ROOT / "reports" / "research" / "alpha_scan_v1" / "power_counts_v2" / "COUNTS.json"
COUNTS_SHA = "4592cf1f3ae1b874f1829a79a76b773c7bdcfb5e030a1f9b7d6a3a9883737659"     # binding run 4
ADMISSION = ROOT / "reports" / "research" / "alpha_scan_v2" / "admission_v1" / "ADMISSION.json"
STUDY = "ALPHA-SCAN-v2"
TRIAL = "ALPHA-SCAN-v2-AS03-NEWS8K-LONG"
APPROVAL = "ALPHA-SCAN-v2-OWNER-APPROVAL"
ADMISSION_PASSED = "ALPHA-SCAN-v2-ADMISSION-PASSED"
FIRST, LAST = "2024-12-09", "2026-06-30"
ALPHA = 0.10
SEED = 20261204
RUNTIME_KEYS = ("python_version", "numpy_version")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _h(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def binding(rows: list[dict]) -> tuple[str, str]:
    """The PRE-EARN spec hash and its unique receipt manifest, from the registry (raises SystemExit)."""
    from src.research import pre_earn_drift_gates as gates
    pe_digest, _ = gates.frozen_spec(PE_SPEC, PE_SHA)
    return pe_digest, gates.receipt_manifest(rows, pe_digest)


def admission_decision(rows: list[dict], manifest_sha: str, pe_digest: str) -> dict:
    """Exactly one ADMISSION-PASSED for this manifest whose code map equals the current files, recorded under this
    runtime, whose report on disk is the one it recorded (raises SystemExit)."""
    from src.research import alpha_scan_v2 as engine
    from src.research import pre_earn_drift_gates as gates
    current = engine.code_sha256(ROOT)
    found = [r for r in engine.named(rows, ADMISSION_PASSED)
             if (r.get("payload") or {}).get("manifest_sha256") == manifest_sha
             and (r.get("payload") or {}).get("code_sha256") == current]
    if len(found) != 1:
        others = len(engine.named(rows, ADMISSION_PASSED)) - len(found)
        raise SystemExit(f"refused: expected exactly one {ADMISSION_PASSED} for this manifest and the current code map, "
                         f"found {len(found)} ({others} for other code); run the admission first")
    p = found[0].get("payload") or {}
    if p.get("pre_earn_spec_sha256") != pe_digest:
        raise SystemExit(f"refused: {ADMISSION_PASSED} names another PRE-EARN spec hash")
    now = gates.runtime()
    for key in RUNTIME_KEYS:
        if p.get(key) is None or p.get(key) != now[key]:
            raise SystemExit(f"refused: {key} differs from {ADMISSION_PASSED} (admitted {p.get(key)!r}, now {now[key]!r})")
    if not ADMISSION.exists() or sha(ADMISSION) != p.get("report_sha256"):
        raise SystemExit(f"refused: {ADMISSION.name} on disk is not the report {ADMISSION_PASSED} recorded")
    return found[0]


def statistics_block(conj: dict) -> dict:
    return {
        "primary": ("mean y (gross bps), one-sided p = max(Webb wild cluster bootstrap-t with the null imposed, 9,999 "
                    "draws, seed 20261204, clusters = 20-entry-session blocks; block-sum HAC t, uniform kernel lag 1 "
                    "across blocks, no finite-sample factor, df G-1, Bartlett 0.5 fallback when not positive (A24)); "
                    "CR1 alongside"),
        "alpha_one_sided": ALPHA, "alpha_basis": "owner 2026-12-04: BH q 0.10 with m = 1; paper-trading gate only",
        "alpha_is_nominal": ("under the protocol's Gaussian planning model (rho 0.046, run-4 blocks) the p-condition "
                             "rejects more often than 0.10 at a true zero effect; the simulated sizes of the p-condition, "
                             "of each method alone and of the full SHORTLIST conjunction are in "
                             "power_G3.conjunction_power_simulated (spec §9 C1). The test is kept as approved."),
        "killed_economic_rule": ("KILLED_ECONOMIC when max(Webb wild cluster bootstrap p, block-HAC p) <= 0.05 for "
                                 "H1: mean(cost_rt_i - y_i) > 0, same blocks, draws and seed (A12 as amended; spec §9 "
                                 "C2); the HAC upper bound is report-only"),
        "overlap_rule": ("F2 (spec §5) governs only a time-series statistic on overlapping h-session returns; this "
                         "trial computes none (per-event tests use the F1 20-session blocks, M5; the calendar series "
                         "is daily), so Hansen-Hodrick has no consumer here"),
        "dsr_primary_n": ("experiment_registration rows up to and including this trial's own registration (spec §5); "
                          "the count when the run starts is reported alongside; effective N 320 and 520 report-only"),
        "dsr_sr_var": None,
        "dsr_sr_var_basis": ("spec §5 names the programme B1 store; DEFLATED_SHARPE_METHOD.md forbids mixing a measured "
                             "V across trials of different units and sample sizes, and the B1 series are futures R "
                             "series, so the null 1/(n-1) is used and disclosed (spec §9 C3)"),
        "conjunction_effects_bps": list(conj.get("effects_bps") or []),
    }


def build_spec(rows: list[dict]) -> dict:
    from src.research import alpha_scan_v2 as engine
    if sha(COUNTS) != COUNTS_SHA:
        raise SystemExit("refused: the binding counts output (run 4) differs from its recorded sha256")
    check = json.loads(PROPOSAL_CHECK.read_text())
    if check.get("verdict") != "READY_FOR_SPEC":
        raise SystemExit("refused: the proposal checker verdict is not READY_FOR_SPEC")
    pe_digest, manifest_sha = binding(rows)
    counts = json.loads(COUNTS.read_text())
    if (counts["data"]["manifest_sha256"], counts["data"]["pre_earn_spec_sha256"]) != (manifest_sha, pe_digest):
        raise SystemExit("refused: run 4's data binding differs from the registry's PRE-EARN receipt")
    admission = admission_decision(rows, manifest_sha, pe_digest)
    adm = admission.get("payload") or {}
    conj = engine.conjunction_power()
    spec = {
        "study": STUDY, "trial": TRIAL, "sleeve": "A", "version": "v2",
        "question": ("After a non-earnings 8-K whose d0 abnormal reaction is z >= +2 against 5 matched controls, does the "
                     "stock out-earn those controls over the next 20 sessions (gross, control-netted, long-only)?"),
        "owner_rulings_2026_12_04": [
            "batch AS03/AS06'/AS08 under Design B with a counts-only power check; AS08 dropped, AS06' parked",
            "long-only: no stock shorting, no borrow feed; returns net of the matched benchmark",
            "PRE-EARN D1 terms for 2026: only net-of-benchmark returns published, nothing saved by calendar date",
            "Sleeve A $25,000, at most 10 concurrent positions; sizing at $400 primary R with $250/$500/$1,000",
            "alpha fixed at 0.10 one-sided before the freeze (paper-trading gate only)",
        ],
        "definitions": {"text": str(DEFINITIONS.relative_to(ROOT)), "sections": "3-7 and 9 (pre-freeze clarifications)",
                        "sha256": sha(DEFINITIONS)},
        "interpretations": list(engine.INTERPRETATIONS),
        "data": {"binding": "PRE-EARN-DRIFT v1 snapshot (receipt row 2322), reused, exploratory; 2026-H1 under D1 with "
                            "exposures 2330/2332/2333",
                 "first_session": FIRST, "last_session": LAST,
                 "manifest_sha256": manifest_sha, "pre_earn_spec_sha256": pe_digest,
                 "guards": "assert_permitted US-STOCKS over the window; protected-family tickers excluded by CIK (ES); "
                           "assert_permitted_each on the universe tickers"},
        "parameters": {"seed": SEED, "hold_sessions": 20, "z_trigger": 2.0, "n_controls": 5, "n_twins": 20,
                       "twin_gap_after_exit": 5, "block_sessions": 20, "event_cutoff_et": "15:50 (12:50 early close)",
                       "news_screen": "(close of d0-5, 15:45 ET d0+1] (A23)", "screen_days": 400, "expected_days": 364,
                       "expected_window_sessions": 5, "report_date_min": "d0-1", "price_floor": 5.0,
                       "dv20_floor": 5e6, "min_bars": 22, "cost_bps_side": {">=100M": 3, "25-100M": 7, "5-25M": 15},
                       "shumway_stress": -0.30, "tradable_slots": 10, "tradable_notional_cap": 2500,
                       "risk_levels_usd": [400, 250, 500, 1000]},
        "statistics": statistics_block(conj),
        "labels": ("spec section 6 (fail closed): INSUFFICIENT_SAMPLE, SHORTLIST_FOR_FORWARD, KILLED_ECONOMIC, "
                   "UNRESOLVED; KILLED_ECONOMIC read as statistics.killed_economic_rule"),
        "event_set": {"n": adm.get("n"), "block_counts": adm.get("block_counts"),
                      "rule": "the run refuses before any forward return unless it rebuilds exactly this event set"},
        "power_G3": {"protocol": {"path": str(PROTOCOL.relative_to(ROOT)), "sha256": sha(PROTOCOL)},
                     "counts": {"path": str(COUNTS.relative_to(ROOT)), "sha256": COUNTS_SHA},
                     "AS03": counts["AS03"]["mde_primary"], "n": counts["AS03"]["primary_long_events_n"],
                     "mde_alpha_0_10_bps": adm.get("mde_alpha_0_10_bps"),
                     "conjunction_power_simulated": conj},
        "admission": {"event_id": admission.get("event_id"), "code_sha256": adm.get("code_sha256"),
                      "python_version": adm.get("python_version"), "numpy_version": adm.get("numpy_version"),
                      "report": str(ADMISSION.relative_to(ROOT)), "report_sha256": adm.get("report_sha256")},
        "proposal": {"path": str(PROPOSAL.relative_to(ROOT)), "sha256": sha(PROPOSAL), "checker": check.get("verdict")},
        "red_team": [{"path": str(p.relative_to(ROOT)), "sha256": sha(p)} for p in RED_TEAMS],
        "sequence": ["engine built (quant-engineer)", "pre-freeze adversarial code review and fixes",
                     "admission (counts only) -> ADMISSION-PASSED", "this freeze",
                     "--register: owner approval + trial", "code freeze -> CODE-FREEZE",
                     "one run (scripts/research/alpha_scan_v2_run.py)", "red-team evidence review, sizing",
                     "disposition on owner approval"],
        "dropped": {"AS08": "dropped by the owner 2026-12-04 (power, not tested)",
                    "AS06p": "parked by the owner 2026-12-04 (power, not tested)"},
        "frozen_by": "scripts/research/alpha_scan_v2_freeze.py",
    }
    engine.check_spec(spec, pe_digest, manifest_sha)
    return spec


def register(approval: str) -> int:
    from src.research import alpha_scan_v2 as engine
    from src.research import experiment_registry as registry
    if not SPEC.exists():
        raise SystemExit("write the spec first")
    digest = sha(SPEC)
    if digest != SHA.read_text().split()[0]:
        raise SystemExit("spec hash differs from the recorded sha256")
    if len(approval.strip()) < 10:
        raise SystemExit("--approval needs the owner's approval words")
    spec = json.loads(SPEC.read_text())
    rows = registry.read_registry()
    pe_digest, manifest_sha = binding(rows)
    engine.check_spec(spec, pe_digest, manifest_sha)
    current = engine.code_sha256(ROOT)
    if current != (spec.get("admission") or {}).get("code_sha256"):
        pinned = (spec.get("admission") or {}).get("code_sha256") or {}
        raise SystemExit(f"refused: code differs from the spec's admission pins: "
                         f"{sorted(k for k in set(pinned) | set(current) if pinned.get(k) != current.get(k))}")
    admission = admission_decision(rows, manifest_sha, pe_digest)
    if admission.get("event_id") != spec["admission"]["event_id"]:
        raise SystemExit(f"refused: the spec names another {ADMISSION_PASSED} than the one matching the current code")
    regs = [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == TRIAL]
    if any(r.get("spec_sha256") != digest for r in regs):
        raise SystemExit(f"{TRIAL} is registered with another spec hash; a change needs a new version")
    same = [r for r in rows if r.get("name") == APPROVAL]
    if any((r.get("spec_sha256") or (r.get("payload") or {}).get("spec_sha256")) != digest for r in same):
        raise SystemExit(f"{APPROVAL} exists with another spec hash; a change needs a new version")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload = {"spec_sha256": digest, "owner_statement": approval, "trial": TRIAL, "sleeve": "A",
               "alpha_one_sided": ALPHA, "admission_event_id": spec["admission"]["event_id"]}
    event = {"event_id": _h({"event": "research_decision", "name": APPROVAL, "spec": digest}),
             "event_type": "research_decision", "name": APPROVAL, "strategy_id": STUDY, "sleeve": "A",
             "spec_sha256": digest, "recorded_at": now, "status": "OWNER_APPROVED_FOR_REGISTRATION",
             "payload": payload, "payload_sha256": _h(payload), "source": "scripts/research/alpha_scan_v2_freeze.py",
             "broker_execution_enabled": False}
    present = {r.get("event_id") for r in rows}
    if event["event_id"] not in present and not registry.append_event(event):
        raise SystemExit("approval event was not written")
    print(APPROVAL, "recorded" if event["event_id"] not in present else "already recorded")
    if regs:
        print(TRIAL, "already registered")
        return 0
    ok = registry.register_experiment(
        hypothesis=f"ALPHA-SCAN v2 AS03 (Sleeve A): {spec['question']}", strategy_id=TRIAL, spec_sha256=digest,
        parameters={"trial": "AS03", "sleeve": "A", "alpha_one_sided": ALPHA, "approval_event_id": event["event_id"],
                    "admission_event_id": spec["admission"]["event_id"]},
        instrument="US common stocks (Massive CS; SEC 8-K)", timeframe="1D", partition=f"discovery {FIRST}..{LAST}",
        status="registered", timestamp=now, source="scripts/research/alpha_scan_v2_freeze.py")
    if not ok:
        raise SystemExit(f"{TRIAL} registration was not written")
    print(TRIAL, "registered")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--approval", default="")
    args = ap.parse_args()
    if args.register:
        return register(args.approval)
    if SPEC.exists():
        raise SystemExit("the spec is frozen; a change needs a new version")
    from src.research import experiment_registry as registry
    text = json.dumps(build_spec(registry.read_registry()), indent=1) + "\n"
    if not args.write:
        print(text)
        print("dry run: nothing written")
        return 0
    SPEC.write_text(text)
    SHA.write_text(f"{sha(SPEC)}  {SPEC.name}\n")
    print("frozen:", sha(SPEC))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
