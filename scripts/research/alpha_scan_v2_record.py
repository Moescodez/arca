"""Record the ALPHA-SCAN-v2 AS03 outcome and disposition in the registry (append-only).

    .venv/bin/python scripts/research/alpha_scan_v2_record.py           # dry run: prints the exact events, writes nothing
    .venv/bin/python scripts/research/alpha_scan_v2_record.py --apply --forward no-forward \\
        --owner-approval "2026-12-04: '<the owner's words>'"

Events (the red-team evidence review, workflow wf_bebd181e-34b, checked their content; the owner approves them):
  1. experiment_outcome for ALPHA-SCAN-v2-AS03-NEWS8K-LONG (status UNRESOLVED), linked to its registration
  2. ALPHA-SCAN-v2-AS03-DISPOSITION-1 (research_decision), which also carries the owner's forward-trading choice
Refuses when a result file, the spec or the registry chain no longer matches what the review verified. Nothing is
regenerated, rerun or deleted. UNRESOLVED is not a DEAD_ENDS row (spec section 6), so DEAD_ENDS.md is not touched.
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

from src.research import experiment_registry as REG  # noqa: E402

STUDY = "ALPHA-SCAN-v2"
TRIAL = "ALPHA-SCAN-v2-AS03-NEWS8K-LONG"
DISPOSITION = "ALPHA-SCAN-v2-AS03-DISPOSITION-1"
RUN_STARTED = "ALPHA-SCAN-v2-RUN-STARTED"
LABEL = "UNRESOLVED"
RUN = "reports/research/alpha_scan_v2/run_v1"
SPEC_FILE = "docs/research/alpha_scan/SPEC_ALPHA_SCAN_v2.json"
WRITE_UP = "docs/research/alpha_scan/RESULT_AS03_v1.md"
REVIEW_DOC = "docs/research/alpha_scan/RED_TEAM_EVIDENCE_REVIEW_AS03.md"
SPEC = "99aa747373d3be912a3f9b4cf194baa40df8f77c64b467399bca45017d9906df"
FREEZE_COMMIT = "7d908cd7"
PINNED = {  # sha256 after the run; the review's recomputation read these bytes
    f"{RUN}/RESULT.json": "ed61331a207a33079e9e18d38108924706c9be162487f9b54c41d86760ca144c",
    f"{RUN}/EVENT_LEDGER.csv": "d8a530cfe8b113c799dea3093f6506ec2dd48a212fc6f515942f9f050bb14fcd",
    f"{RUN}/TWIN_LEDGER.csv": "322d9e8f126396ba96bb2d16a5fdd82c5a6e48078e3a70e8bd47c2a7afee6b04",
    f"{RUN}/CALENDAR_DAILY.csv": "489ce94689c2ddbfb95632c6f92c63661fa9000c16ae5230279afca4f092569b",
    f"{RUN}/RUN_STARTED.json": "17a471927fc8e4884415a3f40dc55e815195ab88403bf9a90454c76af738f72b",
    f"{RUN}/OUTPUT_SCAN.json": "ab44e69f03e1fa98657e762d6061175cba509d661910c2275aec03c5f74a610e",
}
REVIEW = ("red-team evidence review, workflow wf_bebd181e-34b (2026-12-04): 13 agents, read-only; red-team verdict "
          "LABEL_STANDS; two skeptics on each of five claims; independent recomputation from the saved files "
          "reproduced every recomputable figure; Sleeve A sizing supports no risk level")
FORWARD = {
    "no-forward": "AS03 does not go to 2027 forward paper trading (the red team's and the main session's "
                  "recommendation).",
    "forward-paper": "The owner sends AS03 to 2027 forward paper trading against the recommendation. A forward "
                     "protocol must be frozen and registered first; this run is not evidence for it.",
    "undecided": "The owner has not decided on forward paper trading. Nothing forward is built or registered "
                 "until they do.",
}


def sha(rel: str) -> str:
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


def canonical_sha(value) -> str:
    """The registry's own digest: sha256 of canonical JSON (sorted keys, no spaces)."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def verify(rows: list[dict]) -> tuple[dict, dict]:
    """Every check before an event is built. Returns (RESULT.json, the trial's registration row)."""
    bad = sorted(p for p, want in PINNED.items() if sha(p) != want)
    if bad:
        raise SystemExit(f"REFUSED: files changed since the review: {bad}")
    if sha(SPEC_FILE) != SPEC:
        raise SystemExit("REFUSED: the frozen spec no longer has the registered hash")
    for doc in (WRITE_UP, REVIEW_DOC):
        if not (ROOT / doc).exists():
            raise SystemExit(f"REFUSED: document missing: {doc}")
    r = json.loads((ROOT / f"{RUN}/RESULT.json").read_text())
    scan = json.loads((ROOT / f"{RUN}/OUTPUT_SCAN.json").read_text())
    facts = {"synthetic": r.get("synthetic") is False, "label": r.get("label") == LABEL,
             "headline_label": (r.get("headline") or {}).get("label") == LABEL, "spec": r.get("spec_sha256") == SPEC,
             "trial": r.get("trial") == TRIAL, "sleeve": r.get("sleeve") == "A",
             "sentinel": (r.get("sentinel_D1") or {}).get("tripped") == 0,
             "output_scan": scan.get("pass") is True and not scan.get("problems") and not scan.get("unexpected")}
    if not all(facts.values()):
        raise SystemExit(f"REFUSED: RESULT.json is not the reviewed result: {sorted(k for k, v in facts.items() if not v)}")
    regs = [x for x in rows if x.get("event_type") == "experiment_registration" and x.get("strategy_id") == TRIAL]
    if len(regs) != 1 or regs[0].get("spec_sha256") != SPEC:
        raise SystemExit(f"REFUSED: expected one registration of {TRIAL} with the frozen spec hash; found {len(regs)}")
    started = [x for x in rows if x.get("name") == RUN_STARTED]
    if len(started) != 1 or started[0].get("event_id") != r.get("run_started_event_id"):
        raise SystemExit(f"REFUSED: the registry's {RUN_STARTED} row is not the one RESULT.json names")
    ids = {x.get("event_id") for x in rows}
    for key in ("admission_event_id", "code_freeze_event_id"):
        if r.get(key) not in ids:
            raise SystemExit(f"REFUSED: RESULT.json {key} is not in the registry")
    return r, regs[0]


def build_outcome(r: dict) -> dict:
    """The experiment_outcome body. It holds no clock time of recording, so a repeat is idempotent."""
    h, cal = r["headline"], r["calendar_time"]
    return {
        "kind": "registered single run (PRE-EARN snapshot reused, exploratory; development evidence only)",
        "trial": TRIAL, "sleeve": "A", "label": LABEL, "flags": r["flags"],
        "alpha_one_sided": r["alpha_one_sided"],
        "data_window": "2024-12-09..2026-06-30 (389 sessions); D1: control-netted figures only, no raw return or "
                       "price for any date, no calendar date on rows from 2026-01-03",
        "primary_events": r["counts"]["primary_events"], "realised_events": h["realised_events"],
        "no_entry_bar": h["no_entry_bar"], "halts": h["halts"], "delistings": h["delistings"],
        "clusters": r["primary"]["cr1"]["clusters"],
        "mean_y_bps": h["mean_y_bps"], "net_mean_bps": h["net_mean_bps"],
        "mean_round_trip_cost_bps": h["mean_round_trip_cost_bps"],
        "p_one_sided": h["p_one_sided"], "p_bootstrap": h["p_bootstrap"], "p_hac": h["p_hac"],
        "event_minus_twin_unpaired_bps": h["event_minus_twin_unpaired_bps"],
        "event_minus_mover_bps": h["event_minus_mover_bps"],
        "quarters_positive": f"{r['quarters']['positive_of_those']}/{r['quarters']['quarters_with_30_plus']}",
        "kill_p_one_sided": h["kill_p_one_sided"], "kill_p_bootstrap": h["kill_p_bootstrap"],
        "kill_p_hac": h["kill_p_hac"],
        "sharpe_annual_net_1x_2x": h["sharpe_annual_net_1x_2x"],
        "mean_net_R": r["report_only"]["R_units"]["mean_net_R"],
        "dsr_at_registration": cal["dsr"]["at_registration"]["deflated_sharpe_ratio"],
        "dsr_trials": cal["dsr"]["at_registration"]["n_trials"],
        "files_sha256": {Path(p).name: v for p, v in PINNED.items()},
        "admission_event_id": r["admission_event_id"], "code_freeze_event_id": r["code_freeze_event_id"],
        "run_started_event_id": r["run_started_event_id"], "freeze_commit": FREEZE_COMMIT,
        "run": f"started {r['started_utc']}, written {r['written_utc']}; exit 0; Python {r['python_version']}, "
               f"NumPy {r['numpy_version']}",
        "report_only_not_evidence": "RESULT.json report_only (item, dollar-volume tier, earnings-in-hold, bad-news "
                                    "side, S8 stress, paired twins, tradable version) is never promotable",
        "interpretation": f"reviewed ({REVIEW}); the disposition is {DISPOSITION}",
    }


def outcome_event_id(registration: dict, outcome: dict) -> str:
    """The id record_spec_experiment_outcome will give this outcome."""
    return canonical_sha({"event": "outcome", "experiment_id": registration["experiment_id"],
                          "result_sha256": canonical_sha(outcome)})


def build_disposition(r: dict, outcome_id: str, forward: str, approval: str) -> dict:
    h, ro, cal = r["headline"], r["report_only"], r["calendar_time"]
    tv = ro["tradable_version"]
    return {
        "instrument": "US common stocks (Sleeve A)", "sleeve": "A", "study": STUDY, "trial": TRIAL, "trials": 1,
        "label": LABEL,
        "flags": {"cost_fragile": "set by the frozen A10 branch (net Sharpe at the modelled cost is at or below 0); "
                                  "doubling the cost worsens the Sharpe by 17.6%, under the 30% study-rule line",
                  "concentrated": False},
        "review": REVIEW, "review_doc": REVIEW_DOC, "write_up": WRITE_UP,
        "spec_sha256": SPEC, "result_sha256": PINNED[f"{RUN}/RESULT.json"],
        "files_sha256": {Path(p).name: v for p, v in PINNED.items()},
        "outcome_event_id": outcome_id, "admission_event_id": r["admission_event_id"],
        "code_freeze_event_id": r["code_freeze_event_id"], "run_started_event_id": r["run_started_event_id"],
        "freeze_commit": FREEZE_COMMIT,
        "figures": {
            "primary_events": r["counts"]["primary_events"], "realised_events": h["realised_events"],
            "clusters": r["primary"]["cr1"]["clusters"],
            "mean_y_bps": h["mean_y_bps"], "se_cr1_bps": r["primary"]["cr1"]["se_bps"],
            "se_hac_bps": r["primary"]["hac"]["se"], "p_one_sided": h["p_one_sided"],
            "p_bootstrap": h["p_bootstrap"], "p_hac": h["p_hac"], "alpha_one_sided": r["alpha_one_sided"],
            "net_mean_bps": h["net_mean_bps"], "mean_round_trip_cost_bps": h["mean_round_trip_cost_bps"],
            "event_minus_twin_unpaired_bps": h["event_minus_twin_unpaired_bps"],
            "event_minus_twin_paired_bps_report_only": ro["event_minus_twin_paired"]["mean_bps"],
            "event_minus_mover_bps": h["event_minus_mover_bps"],
            "quarter_means_bps": {q: v["mean_y_bps"] for q, v in r["quarters"]["by_quarter"].items()},
            "quarters_positive": f"{r['quarters']['positive_of_those']}/{r['quarters']['quarters_with_30_plus']}",
            "kill_p_one_sided": h["kill_p_one_sided"], "kill_p_bootstrap": h["kill_p_bootstrap"],
            "kill_p_hac": h["kill_p_hac"],
            "upper95_gross_bps_hac_report_only": h["upper95_gross_bps_hac_report_only"],
            "upper95_gross_bps_coverage_calibrated_review": "about +91 to +93 (reviewers' Gaussian simulation on "
                                                            "synthetic data, realised block sizes)",
            "mean_y_R": ro["R_units"]["mean_y_R"], "mean_net_R": ro["R_units"]["mean_net_R"],
            "sharpe_annual_gross": cal["sharpe_annual_gross"],
            "sharpe_annual_net_1x_2x": h["sharpe_annual_net_1x_2x"],
            "dsr": {"at_registration_N": cal["dsr"]["at_registration"]["n_trials"],
                    "at_registration": cal["dsr"]["at_registration"]["deflated_sharpe_ratio"],
                    "effective_n_320_report_only": cal["dsr"]["effective_n_320_report_only"]["deflated_sharpe_ratio"],
                    "effective_n_520_report_only": cal["dsr"]["effective_n_520_report_only"]["deflated_sharpe_ratio"]},
            "gates_v3": "G4 fails (DSR about 0); G5 fails (net mean negative); G6 not applicable (one configuration)",
            "fills": {"events_filled": r["counts"]["filled"], "no_entry_bar": h["no_entry_bar"], "halts": h["halts"],
                      "delistings": h["delistings"], "controls_chosen": r["counts"]["controls"]["chosen"],
                      "controls_unfilled": r["counts"]["controls"]["unfilled"],
                      "twins_realised": r["twins"]["realised"], "twins_drawn": r["twins"]["counts"]["drawn"],
                      "mover_selections": r["no_news_movers"]["realised_selections"]},
            "sizing_benchmark_relative_usd": {
                k: {"total": tv[k]["total_usd"], "max_drawdown": tv[k]["max_drawdown_usd"],
                    "longest_losing_streak": tv[k]["longest_losing_streak"],
                    "capped_at_2500": tv[k]["capped_at_notional_cap"]}
                for k in ("risk_250", "risk_400", "risk_500", "risk_1000")},
            "sizing_events_taken": f"{tv['events_taken']}/{tv['realised_events']} (10 slots, $25,000)",
        },
        "conclusion": (
            f"{LABEL} under the frozen rule, confirmed by the review (LABEL_STANDS). No evidence of positive drift "
            f"after good-news non-earnings 8-Ks: mean {h['mean_y_bps']} bps gross and {h['net_mean_bps']} bps net per "
            f"event against matched controls over 20 sessions ({h['realised_events']} realised events, 18 blocks, "
            f"one-sided p {h['p_one_sided']}). All five SHORTLIST conditions fail. KILLED_ECONOMIC is not reached "
            f"(kill p {h['kill_p_one_sided']}; bootstrap alone {h['kill_p_bootstrap']}). News jumps did no better "
            f"than no-news jumps ({h['event_minus_mover_bps']} bps). A true gross effect of about 100 bps or more is "
            "excluded at roughly 95%; 0 to 50 bps cannot be told from zero. No Sleeve A risk level is supported. "
            "Not validation, and not a refutation of a small effect."),
        "caveats": [
            "Development result on a reused window (PRE-EARN snapshot, receipt row 2322); never validation.",
            "Takeover targets entered the sample: the frozen screen catches only item 1.01 or 2.01 filings with a deal "
            "form in the 20 sessions before; 24 of 26 delistings are completed deals; the 16 delisted legs before 2026 "
            "average +212 bps. This pushed the mean up. A design gap, not a coding error; a cleaner sample would move "
            "toward KILLED_ECONOMIC, never toward SHORTLIST.",
            "18 blocks: the block-HAC SE is biased low (about 10% on the SE; its 95% bound covers about 91% in "
            "simulation), so the saved +53.27 bps bound is too tight. Under the planning model the primary test "
            "rejects about 12% of the time at a nominal 10%. Neither a SHORTLIST nor a kill was reached, so the bias "
            "cannot explain the label.",
            "Returns were noisier than planned (SD of y 1,758 bps against 1,310 assumed) and likely heavy-tailed; "
            "the calibrated bound depends on a Gaussian model.",
            "Twins come only from sessions at least 5 after the exit (74% of twin legs in the 2026 scope against 41% "
            "of events; 83 events without twins). The review did not confirm that this inflates the contrast; the "
            "2026 part cannot be checked under D1. The label does not depend on twins.",
            "Rows in the 2026 scope carry a quarter label only (D1), so event-level checks cover the 347 rows before "
            "2026. Quarter labels and the D1 scope differ for 4 + 71 rows; the counts reconcile.",
            "The S8 stress (-212.84 bps) applies -30% to completed takeovers and is not a downside estimate.",
            "Sizing dollars are control-netted, not an unhedged long book's P&L; $400 is capped at $2,500 notional on "
            "about half the trades. The 2025-only gains at $400 and above come from weighting and slot selection.",
            "Minor: metadata dates (run timestamps, window end) are exempt from the output scan by design; "
            "ADMISSION.json is not scanned; y minus net reveals the cost tier of in-scope rows; an empty "
            "run_v1/.claude/.cc-writes folder was made by session tooling after the scan passed.",
        ],
        "not_permitted": (
            "Rerunning this trial or an identical configuration; promoting, re-testing or citing any report-only "
            "split (item, dollar-volume tier, earnings-in-hold, bad-news side, paired twins) - later use is a new "
            "counted trial on new data; re-cutting the sample (for example without takeover targets) on this window; "
            "citing the S8 stress as downside or the 2025-only dollars as profit; raw-return, price or dated figures "
            "for anything on or after 2026-01-03; calling the result refuted, supported or promising; using it as "
            "Sleeve B or prop-firm evidence."),
        "windows_consumed_for_this_rule": "US common stocks and SEC 8-K filings 2024-12-09..2026-06-30 for AS03 "
                                          "(good-news non-earnings 8-K, long, 20-session hold) and any variant of it",
        "dead_ends": "No DEAD_ENDS row: the frozen spec (section 6) says UNRESOLVED is not one. The window is "
                     "consumed for this rule and the registry refuses a repeat.",
        "forward_choice": forward, "forward": FORWARD[forward],
        "next_question": (
            "None worth buying for AS03 on this window. Only a separately registered replication of the same frozen "
            "rule on an earlier window never opened for it (for example 2019-2023), showing about +100 bps gross and "
            "a positive event-minus-mover gap, would change the recommendation. That needs new data and a new owner "
            "approval."),
        "owner_approval": approval,
    }


def disposition_event(payload: dict) -> dict:
    payload_sha = canonical_sha(payload)
    return {"event_id": canonical_sha({"event": "research_decision", "name": DISPOSITION,
                                       "payload_sha256": payload_sha}),
            "event_type": "research_decision", "name": DISPOSITION, "strategy_id": STUDY, "spec_sha256": SPEC,
            "sleeve": "A", "instrument": payload["instrument"], "status": LABEL, "payload": payload,
            "payload_sha256": payload_sha, "source": WRITE_UP, "broker_execution_enabled": False}


def plan(rows: list[dict], forward: str, approval: str) -> tuple[dict, dict, str]:
    """(outcome body, disposition event without its recording time, the outcome's event id)."""
    r, registration = verify(rows)
    outcome = build_outcome(r)
    oid = outcome_event_id(registration, outcome)
    return outcome, disposition_event(build_disposition(r, oid, forward, approval)), oid


def apply(rows: list[dict], forward: str, approval: str) -> int:
    outcome, event, oid = plan(rows, forward, approval)
    existing = [x for x in rows if x.get("name") == DISPOSITION]
    if any(x.get("payload_sha256") != event["payload_sha256"] for x in existing):
        raise SystemExit(f"REFUSED: {DISPOSITION} is already recorded with different content; a change needs a new "
                         "versioned name")
    others = [x for x in rows if x.get("event_type") == "experiment_outcome" and x.get("strategy_id") == TRIAL
              and x.get("event_id") != oid]
    if others:
        raise SystemExit(f"REFUSED: another outcome is already recorded for {TRIAL}")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    wrote = REG.record_spec_experiment_outcome(strategy_id=TRIAL, spec_sha256=SPEC, outcome=outcome, status=LABEL,
                                               source=f"{RUN}/RESULT.json", recorded_at=now)
    if not [x for x in REG.read_registry() if x.get("event_id") == oid]:
        raise SystemExit("REFUSED: the outcome row is not in the registry under the expected id; nothing more written")
    print(("recorded " if wrote else "already present ") + f"experiment_outcome {oid[:12]}")
    if existing:
        print("already present", DISPOSITION, existing[0]["event_id"][:12])
        return 0
    if not REG.append_event({**event, "recorded_at": now}):
        raise SystemExit(f"{DISPOSITION} was not written")
    print("recorded", DISPOSITION, event["event_id"][:12])
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--forward", choices=sorted(FORWARD))
    ap.add_argument("--owner-approval")
    args = ap.parse_args(argv)
    rows = REG.read_registry()
    if not args.apply:
        outcome, event, oid = plan(rows, args.forward or "no-forward", args.owner_approval or "<owner approval line>")
        print(json.dumps([{"event_type": "experiment_outcome", "event_id": oid, "strategy_id": TRIAL,
                           "spec_sha256": SPEC, "status": LABEL, "source": f"{RUN}/RESULT.json", "outcome": outcome},
                          event], indent=1, ensure_ascii=False))
        print("DRY RUN: 2 events; nothing written")
        return 0
    if not (args.forward and args.owner_approval and len(args.owner_approval.strip()) >= 12):
        raise SystemExit("REFUSED: --apply needs --forward and --owner-approval (the owner's words)")
    return apply(rows, args.forward, args.owner_approval.strip())


if __name__ == "__main__":
    raise SystemExit(main())
