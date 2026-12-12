"""Record the PRE-EARN-DRIFT v1 disposition and the 1c stage-2 integrity records in the registry (append-only).

    .venv/bin/python scripts/research/pre_earn_record_dispositions.py           # dry run: prints the exact events, writes nothing
    .venv/bin/python scripts/research/pre_earn_record_dispositions.py --apply \\
        --spy-ruling exposure-no-release --trackers map-to-index --owner-approval "2026-12-03: '<the owner's words>'"

Events (the red-team evidence review, workflow wf_30cfa271-544, drafted their content; the owner approves them):
  1. PRE-EARN-DRIFT-v1-DISPOSITION-1 (research_decision)
  2. INTEGRITY-LIMITED-PRE-EARN-OWNER-FILLS-STAGE2-1 (integrity_limitation; only under --spy-ruling exposure-no-release)
  3. INDEX-2026H1-DAILY-EXPOSURE-1 (research_decision: the owner's SPY and tracker rulings)
  4. PRE-EARN-OWNER-FILLS-AUDIT-v1-STAGE2-DISPOSITION-1 (research_decision)
Refuses when a result file no longer matches the hash the review verified. Nothing is regenerated, rerun or deleted.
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

from src.backtest.gold import registry_events as EV  # noqa: E402
from src.research import experiment_registry as REG  # noqa: E402

RUN = "reports/research/pre_earn_drift_v1/run_v1"
AUDIT = "reports/research/owner_fills_audit_v1"
WRITE_UP = "docs/research/pre_earn/RESULT_PRE_EARN_DRIFT_v1.md"
PINNED = {  # sha256 verified by the review (rehashed with shasum) and by outcome rows 2326/2327
    f"{RUN}/RESULT.json": "814f56031211f84d4824b6bffb2a9d42625dcf0450caae1079deb5d1692b4f1a",
    f"{RUN}/EVENT_LEDGER.csv": "57ef3dc9067dcdac68623fe283685a257babe0c5f4de76fc907fe49b2a159249",
    f"{RUN}/CONTROLS_TWINS_SUMMARY.json": "c3a0a2cedb546b3b5a2d95b11127f7f42911f9aedaac5b847cf843c45a00db53",
    f"{RUN}/SENSITIVITIES.json": "938a19a48575dc70f91cc59c970a6d9aad9f884ba03f06593c18f316407b1af8",
    f"{RUN}/RUN_STARTED.json": "3f511ca0c44b903fad0ae7ca5950a22b16d6c3ad1e41b6cea9cc05edb5b3877a",
    f"{AUDIT}/STAGE2_SUMMARY.json": "3f1d92fd388aff0932324259a51957e5ea292dc6425ce06e3df003cda1994e3a",
    f"{AUDIT}/stage2_lots.csv": "e11ae5e9b65cb4e980470d4cc05e981b2c148fed8b819952a15b64158d05f2cc",
}
SPEC_1A = "32477c2aeffaadb74be70dec2de22ea37a687c2d61effe5671cedc43cdc73fdf"
SPEC_1C = "c90e33ddbf30da744eb0345a677289f434596e7e45b4113f12a7a9f4b0902c23"
STAGE2_CODE = "53c44e8bdf7672e5e901b8af13252e25f45ed7f40066771986c31f79675fb5f8"
OUTCOME_1A = "23128732b22a9948e7d52a75f3ea30a94742bc06f0d910333323a3af9918e7a4"   # row 2326
OUTCOME_1C = "bbcffba5475adff216d8fd723bdc39db63d7ee09ceb4626d9022e9add0a4e42c"   # row 2327
REVIEW = "red-team evidence review, workflow wf_30cfa271-544 (2026-12-03): 60 agents, read-only, verdict CONFIRM_NOT_SUPPORTED"
INTEGRITY_NAME = "INTEGRITY-LIMITED-PRE-EARN-OWNER-FILLS-STAGE2-1"

SPY_RULINGS = {
    "exposure-no-release": "No retroactive release. The stage-2 SPY read is recorded as an integrity-limited exposure of the "
                           "sealed index window, and stage 2 stays INTEGRITY_LIMITED.",
    "retroactive-release": "Retroactive owner release of SPY daily bars 2026-01-06..2026-06-26 for PRE-EARN-OWNER-FILLS-AUDIT-v1 "
                           "stage 2 only. The read preceded the release, and the exposure consequence below applies the same way.",
}
TRACKER_RULINGS = {
    "map-to-index": "Leveraged and sibling trackers of the Nasdaq-100, S&P 500 and Russell 2000 (TQQQ, SQQQ and the like; the list "
                    "is fixed in a separate, approved change to src/data_acquisition/protected.py) join the index family.",
    "leave-unmapped": "Leveraged and sibling trackers stay unmapped (context family, guarded from 2026-07-01 only).",
}


def sha(rel: str) -> str:
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


def verify() -> None:
    bad = {p: sha(p) for p, want in PINNED.items() if sha(p) != want}
    if bad:
        raise SystemExit(f"REFUSED: files changed since the review: {sorted(bad)}")
    if not (ROOT / WRITE_UP).exists():
        raise SystemExit(f"REFUSED: write-up missing: {WRITE_UP}")


def build(spy: str, trackers: str, approval: str) -> list[dict]:
    r = json.loads((ROOT / f"{RUN}/RESULT.json").read_text())
    assert r["synthetic"] is False and r["verdict"] == "NOT_SUPPORTED" and r["spec_sha256"] == SPEC_1A
    p, g, t = r["primary_net_abnormal"], r["gross_abnormal"], r["event_minus_twin"]
    s2 = json.loads((ROOT / f"{AUDIT}/STAGE2_SUMMARY.json").read_text())
    assert s2["spec_sha256"] == SPEC_1C and s2["code_sha256"] == STAGE2_CODE

    disposition_1a = {"name": "PRE-EARN-DRIFT-v1-DISPOSITION-1", "source": WRITE_UP, "payload": {
        "instrument": "US common stocks (Sleeve A)", "sleeve": "A", "trial": r["trial"],
        "verdict": r["verdict"], "labels": ["UNDERPOWERED", "cost-fragile (I18: 1x Sharpe <= 0; gross +12.6 bps, p 0.21)"],
        "review": REVIEW, "spec_sha256": SPEC_1A, "result_sha256": PINNED[f"{RUN}/RESULT.json"],
        "outcome_event_id": OUTCOME_1A, "freeze_commit": "97b7d479", "trials": 1,
        "trial_count_note": "family N = 1 under the spec (2 if the unregistered earnings_runup_study runs are counted); programme N = 898",
        "figures": {
            "events": r["headline"]["events"], "entry_month_clusters": r["headline"]["entry_month_clusters"],
            "effective_clusters": 9.0, "mean_net_abnormal_bps": p["mean_bps"], "se_cr1_bps": p["se_cr1_bps"],
            "cr1_t": p["cr1_t"], "bootstrap_p_one_sided": p["bootstrap_p_one_sided"],
            "mean_gross_abnormal_bps": g["mean_bps"], "gross_p_one_sided": g["bootstrap_p_one_sided"],
            "mean_round_trip_cost_bps": 15.49, "event_minus_twin_bps": t["mean_bps"],
            "event_minus_twin_p_one_sided": t["bootstrap_p_one_sided"], "entry_quarters_positive": r["headline"]["seasons"],
            "mean_net_R": -0.00023, "net_R_t": -0.005, "sharpe_per_event_1x_2x": r["headline"]["sharpe_1x_2x"],
            "net_upper_bound_one_sided_95_bps": {"cr1_t17": 21.5, "t8": 23.1, "frozen_bootstrap_inverted": 25.3},
            "flip_shift_bps": {"p_below_0.05": 28.7, "four_of_six_quarters": 16.9},
            "frozen_mde_bps": 49.7, "realised_one_sided_mde_bps": [34.8, 38.5],
            "dsr": {"family_N1": 0.4946, "programme_upper_N898": 0.0006}, "g5_t": -0.005, "g6": "not applicable (one configuration)",
        },
        "conclusion": "NOT_SUPPORTED (UNDERPOWERED, cost-fragile), confirmed on verified evidence. Net abnormal -2.87 bps "
                      "(t -0.205, p 0.581); gross +12.62 bps (p 0.21) below the 15.49 bps round trip; event minus twins +9.79 bps "
                      "(p 0.29, gross timing); 2 of 6 entry quarters positive. Against the frozen benchmark, net above about +25 bps "
                      "is excluded at one-sided 95%; 0 to +25 bps is open. About 22% of control slots could not be screened for their "
                      "own releases, so this is no evidence either way about drift against a clean benchmark. Not a refutation.",
        "caveats": [
            "Development result on the consumed discovery window, not validation.",
            "9,363 of 41,900 control slots (22.35%, 341 CIKs, largely foreign filers by proxy) could never be excluded for their "
            "own releases; post hoc diagnostics put the bias at 0 to about 60 bps toward the null and cannot separate composition "
            "from contamination.",
            "Sector match: SIC-2 14.8%, SIC-1 41.6%, none 43.7% of events; SIC is EDGAR's current value fetched 2026-12-02 (I24), "
            "so red-team fix 8's claim that current-state metadata were stripped is inaccurate.",
            "9.5% (800) to 14.7% (1,233) of events were held through their own release; the primary measures a fixed-calendar "
            "window. Cleaned readings stay negative (-3.72 to -7.44 bps).",
            "Twins: screened with releases known at the event's decision (point-in-time rule 6; spec line 72), conditioned on later "
            "eligibility; the twin -13.17 bps is mostly cost; event minus twin is carried by 2026 (2025 -11.53, 2026 +47.12). "
            "No direction-only baseline.",
            "18 entry months behave like about 9 clusters; two-sided 95% interval [-35.1, +29.4] bps at 8 df.",
            "Entry quarters: 2025 pooled -22.45 bps (t -2.77), 2026 +34.68 (t 1.47, 6 clusters); 2026 is the D1-released window.",
            "R has no absolute floor (kurtosis 128, worst trade -37.8R).",
            "The acquisition and freeze scripts are untracked and unpinned; no file records the run's exit code; EDGAR coverage "
            "(11,422 irregular reporters among 23,617 candidates) was not counted.",
            "Sizing dollars are control-netted and not tradable; not a sizing candidate.",
        ],
        "not_permitted": "Rerunning T1 or an identical configuration; promoting, re-testing or citing any SENSITIVITIES figure (T2 "
                         "cuts, lags, exits, anchor, liquidity cut, 2x costs) - later use is a new counted trial on new data with G6; "
                         "selecting or re-weighting subsets; re-estimating v1 on this window with a re-specified benchmark; reusing US "
                         "common stocks 2024-12-09..2026-06-30 for any pre-earnings-drift variant; raw-return, market-level, "
                         "equal-weighted or price-level figures for entries or holds from 2026-01-03; treating 2026-01-03..06-30 as "
                         "clean for daily-horizon S&P 500 or Russell 2000 validation; citing event minus twin, the twin t or sizing "
                         "dollars as edge; calling the result refuted, negative, drift absent or promising.",
        "windows_consumed_for_this_rule": ["US common stocks 2024-12-09..2026-06-30 (consumed for the pre-earnings-drift family)"],
        "index_exposure": "D1 (owner 2026-12-02, row 2315): 2026-01-03..06-30 common-stock bars released; the 2026-H1 S&P 500 and "
                          "Russell 2000 daily paths are rebuildable from the saved snapshot (stated in the approval text); raw, "
                          "market-level and equal-weighted figures suppressed for entries or holds from 2026-01-03.",
        "reuse_fixes": "Twins screened only on releases known at each twin's decision; point-in-time SIC or no sector match; controls "
                       "restricted to CIKs with a checkable release calendar, control CIKs saved; acquisition code pinned; each "
                       "instrument gated by its own protected family; the 9.5-14.7% held-through-release rate carried into the exit.",
        "next_question": "Does buying options before earnings pay as executed? The next evidence is PRE-EARN-IV-FWD v1's forward "
                         "record on unseen 2027 events (bought at the ask, sold at the bid, quote times recorded). 1b is on hold; "
                         "lifting it is the owner's decision.",
        "write_up": WRITE_UP, "owner_approval": approval}}

    integrity = {"event_id": hashlib.sha256(INTEGRITY_NAME.encode()).hexdigest(), "event_type": "integrity_limitation",
                 "name": INTEGRITY_NAME, "strategy_id": "PRE-EARN-OWNER-FILLS-AUDIT-v1", "status": "INTEGRITY_LIMITED",
                 "affected_files": [{"path": f, "current_sha256": PINNED[f]} for f in (f"{AUDIT}/STAGE2_SUMMARY.json",
                                                                                     f"{AUDIT}/stage2_lots.csv")],
                 "affected_outcome_event_id": OUTCOME_1C,
                 "finding": "Stage 2 gated its bar dates with assert_permitted('US-STOCKS', ...), which maps to the context family "
                            "(guarded from 2026-07-01 only). SPY is index-family; its sealed validation window is 2026-01-03..06-30. "
                            "SPY daily bars from the 1a snapshot were loaded on all 50 bar days 2026-01-06..06-26 without a release, and "
                            "raw SPY levels were written for 17 decomposed lots on 12 sealed dates (3 more SPY lots failed the entry IV "
                            "inversion). D1 covers common-stock bars for 1a; row 2317 says ETF bars are ignored; row 2161 keeps SPY "
                            "guarded. The approved 1c spec made ETF lots eligible without naming the sealed window. Outcome row 2327's "
                            "price_data_opened text omits this. No effect on 1a (read after its primary; loader keeps common stocks).",
                 "replacement": "NONE. Stage 2 is not rerun; nothing is regenerated or deleted.",
                 "effect": "Stage 2 may be cited as a descriptive audit with this label; it cannot support validation or promotion. "
                           "Without SPY: 60 decomposed lots, net -$4,298.31.",
                 "source": WRITE_UP, "owner_approval": approval, "broker_execution_enabled": False}

    exposure = {"name": "INDEX-2026H1-DAILY-EXPOSURE-1", "source": WRITE_UP, "payload": {
        "instrument": "S&P 500 (SPY), Russell 2000, Nasdaq-100 trackers - daily", "window": ["2026-01-03", "2026-06-30"],
        "exposures": [
            "D1 (owner 2026-12-02, row 2315): US common-stock daily bars acquired for PRE-EARN-DRIFT v1; the 2026-H1 S&P 500 and "
            "Russell 2000 daily paths are rebuildable from the saved snapshot (accepted in the approval text).",
            "1c stage 2 (2026-12-03): SPY daily open, close and VWAP read on 50 bar days 2026-01-06..06-26 without a release; raw "
            "SPY levels written for 17 lots on 12 dates (stage2_lots.csv); review agents that opened the file saw them.",
            "TQQQ (3x Nasdaq-100; levels on 7 sealed dates), SOXL and SPCX read as context-family instruments under the current "
            "mapping. Nasdaq-100 2026 information was already exposed for pattern rules by QQQ-2026-PATTERN-EXPLORATION-v1.",
        ],
        "spy_ruling": SPY_RULINGS[spy], "trackers_ruling": TRACKER_RULINGS[trackers],
        "consequence": "2026-01-03..06-30 is not clean for any daily-horizon S&P 500 or Russell 2000 rule. Any intraday index "
                       "validation on those dates must disclose these exposures. MNQ-C1 forward is unaffected.",
        "follow_up": "Separate approved change to src/data_acquisition/protected.py: a per-instrument guard for snapshot readers, "
                     "the tracker mapping if approved, and an exposure list that windows() and sealed_holdouts() can show.",
        "owner_approval": approval}}

    limited = spy == "exposure-no-release"
    disposition_1c = {"name": "PRE-EARN-OWNER-FILLS-AUDIT-v1-STAGE2-DISPOSITION-1", "source": WRITE_UP, "payload": {
        "instrument": "owner option fills (Sleeve A)", "study": "PRE-EARN-OWNER-FILLS-AUDIT-v1", "stage": "stage2",
        "status": "INTEGRITY_LIMITED_DESCRIPTIVE" if limited else "DESCRIPTIVE_UNDER_RETROACTIVE_SPY_RELEASE",
        "integrity_limitation": INTEGRITY_NAME if limited else None, "review": REVIEW,
        "spec_sha256": SPEC_1C, "code_sha256": STAGE2_CODE, "outcome_event_id": OUTCOME_1C,
        "summary_sha256": PINNED[f"{AUDIT}/STAGE2_SUMMARY.json"], "lots_csv_sha256": PINNED[f"{AUDIT}/stage2_lots.csv"],
        "conclusion": "Fills arithmetic reconciles to the cent: pre-July closed option lots lost $4,469.01 net (fees $10.48). The 77 "
                      "decomposed lots show -$7,146.47 because the two largest winners failed the exit IV inversion; 34 of them "
                      "expired worthless (-$8,904 premium). The Greek split is not identified lot by lot (gamma and theta offset; "
                      "absolute residual $11,116.82; vega mechanical), so nothing supports 'earned from gamma or IV' or 'lost to an "
                      "IV crush'. Diagnostic only: time decay was the largest drag under every revaluation order. No inference about "
                      "the owner's method (sold_before is 4 lots, 3 same-day), the profitable post-July lots (about +$12,193 on 44) "
                      "or repeatability.",
        "caveats": [
            "SPY read inside the sealed index window without a release (see the integrity limitation and INDEX-2026H1-DAILY-EXPOSURE-1).",
            "Selection: 6 undecomposed pre-July lots net +$2,677.46, so the decomposed set overstates the pre-July loss by about 60%.",
            "Classes are assigned per contract: 3 of 77 lots mislabelled; held_through is 3 positions.",
            "Spread sits inside the IV inversion; fill time fixed at 12:45 ET with the day's VWAP; about 46 positions; SPY trades "
            "from one three-week episode drive etf_index.",
            "The 1c spec and stage-1/stage-2 code are untracked; registry hashes are the only pins.",
        ],
        "not_permitted": "Rerunning stage 2 v1; quoting Greek components as sources of profit or loss; reading stage 2 as evidence "
                         "about the owner's stated method or for Sleeve B.",
        "next_question": "Where did the post-July profit come from? Needs a new versioned audit with fill timestamps and "
                         "time-stamped bid, ask and IV quotes, an owner release of 2026-H2 bars for those names, and this ruling first.",
        "write_up": WRITE_UP, "owner_approval": approval}}

    events = [{"kind": "research_decision", **disposition_1a}]
    if limited:
        events.append({"kind": "integrity_limitation", "event": integrity})
    events += [{"kind": "research_decision", **exposure}, {"kind": "research_decision", **disposition_1c}]
    return events


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--spy-ruling", choices=sorted(SPY_RULINGS))
    ap.add_argument("--trackers", choices=sorted(TRACKER_RULINGS))
    ap.add_argument("--owner-approval")
    args = ap.parse_args(argv)
    verify()
    if not args.apply:
        events = build(args.spy_ruling or "exposure-no-release", args.trackers or "map-to-index",
                       args.owner_approval or "<owner approval line>")
        print(json.dumps(events, indent=1, ensure_ascii=False))
        print(f"DRY RUN: {len(events)} events; nothing written")
        return 0
    if not (args.spy_ruling and args.trackers and args.owner_approval):
        raise SystemExit("REFUSED: --apply needs --spy-ruling, --trackers and --owner-approval (the owner's words)")
    events = build(args.spy_ruling, args.trackers, args.owner_approval)
    for e in events:
        if e["kind"] == "integrity_limitation":
            ev = {**e["event"], "recorded_at": datetime.now(timezone.utc).isoformat()}
            print(("appended " if REG.append_event(ev) else "already present ") + ev["name"])
        else:
            row = EV.record("research_decision", e["name"], e["payload"], source=e["source"])
            print("recorded", e["name"], row["event_id"][:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
