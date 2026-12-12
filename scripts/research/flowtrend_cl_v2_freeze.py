"""FLOWTREND-CL-v2 (Sleeve B): freeze the spec, then register. v1's research rule with a purchase that can complete.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/flowtrend_cl_v2_freeze.py            # dry run: prints the spec
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/flowtrend_cl_v2_freeze.py --write    # SPEC_v2.json and its sha256
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/flowtrend_cl_v2_freeze.py --register [--diff-review FILE]
                                                         # main session only, after the owner approves registration

The spec is v1's own text (scripts/research/flowtrend_cl_freeze.build_spec, pinned and unchanged) built under the v2
names and session calendar, with the three v2 changes written over it: the acquisition, the vendor-flagged
non-decision dates, and the identity. The EIA calendar file is v1's, reused and pinned by hash.

Opens no price data and makes no network call. The dry run and --write read three records, none of them bars: the
frozen v1 spec, the saved vendor condition answer, and v1's four receipts in the registry (the adopted hashes are
checked against them, never against the files). --register writes two registry rows: the experiment registration
(FLOWTREND-CL-v2) and the dataset acquisition registration (DATA-DATABENTO-CL-FLOWTREND-DISC-v2). Neither approves
the purchase: scripts/research/flowtrend_cl_v2_fetch.py refuses until its PURCHASE_APPROVAL is recorded there.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import flowtrend_cl_v2 as ft  # noqa: E402

base = ft.v1_script(ROOT, "flowtrend_cl_freeze", "_flowtrend_cl_v2_freeze_base")
v1_fetch = ft.v1_script(ROOT, "flowtrend_cl_fetch", "_flowtrend_cl_v2_freeze_fetch")

SPEC = ROOT / ft.SPEC_REL
SOURCE = "scripts/research/flowtrend_cl_v2_freeze.py"
CODE = ["src/research/flowtrend_cl.py", "src/research/flowtrend_cl_v2.py",
        "scripts/research/flowtrend_cl_freeze.py", ft.v1.FETCH_REL, "scripts/research/flowtrend_cl_stage0.py",
        "scripts/research/flowtrend_cl_run.py",
        SOURCE, ft.FETCH_REL, "scripts/research/flowtrend_cl_v2_stage0.py", "scripts/research/flowtrend_cl_v2_run.py",
        "tests/test_flowtrend_cl.py", "tests/test_flowtrend_cl_v2.py"]
V1 = {"id": ft.v1.ID, "spec": ft.v1.SPEC_REL, "spec_sha256": "73c1edb544b3f1b12ff22d6c59ca45ae852ae6e602dc6729dd3e3954b34a2c5b",
      "experiment_event_id": "f53abb58a75eb062bcc1be4bd9bbd53ecc258caec3694ba0504bb4806de4d5f3",
      "acquisition_event_id": "2b22da6f9f579c63dcc45aa7d1df22e3fe44caec60f887f63dfe9c5ff12d2267",
      "registered": "2026-12-08 (registry time 2026-12-09T00:53:43Z)"}
WARNING_SEEN = ("HTTP 200 and an x-warning header beginning [\"Warning: The streaming request contained one or more days "
                "which have reduced quality: 2014-06-11 (degraded), 2014-06-12 (degraded), 2014-06-13 (degraded)... See: "
                "https://databento.com/docs/api-refer (cut there: v1's refusal message printed the header's first 200 "
                "characters; the vendor names three days and abbreviates the rest)")
LIMIT_OF_DAY = ("A listed date is a UTC day. Trade date d runs from 18:00 ET of the previous calendar day to 17:00 ET of d, "
                "so its decision bars and their 30-minute windows (08:30-13:30 ET) and every order and exit (to 14:25 ET) lie "
                "inside UTC day d, and the whole of them is excluded. NOT excluded: the hours of a listed UTC day from 18:00 "
                "ET on, which belong to the next trade date. That date stays a decision session, and those evening bars are "
                "in its 1h and 4h trend bars, its true range and the trade-date volume that picks the following date's held "
                "contract. The listed dates' own bars also stay in the EMA, ATR and held-contract state of later dates.")
OPEN_POINTS_V2 = [
    "v2: docs/research/DEAD_ENDS.md records the owner's reopen as 'strictly for FLOWTREND-CL-v1'. Registering v2 needs "
    "the owner's words extending it to FLOWTREND-CL-v2; this spec does not assume them.",
    "v2: the x-warning header is read as a JSON list of warning texts and anything else is refused (fail closed). The "
    "real header's full text is NOT VERIFIED: only its first 200 characters were printed by v1's refusal. A refusal "
    "leaves the v2 purchase incomplete, and a wider rule is a new version.",
    "v2: the warning rule is applied as written. A warning naming a frozen date that lies outside the chunk, or naming "
    "no date at all, is accepted when the chunk holds a frozen degraded day. The vendor abbreviates the list after "
    "three days, so a warning never confirms the whole list: the saved condition answer is the source.",
    "v2: the vendor's condition list can change (its rows were last modified 2026-08-30..2026-09-03). The saved answer "
    "carries no timestamp: the query date 2026-12-08 is the main session's statement. A day newly flagged between "
    "that query and the fetch is named outside the frozen list, so its chunk is refused; a day flagged after the "
    "fetch is not seen.",
    "v2: " + LIMIT_OF_DAY,
    "v2: 'signals on all other dates are identical to v1's' does not hold as a general statement. A listed date sits "
    "in the 40-session rank window of the next 40 eligible sessions at each slot, so signals there can differ from what "
    "v1 would have decided; it sits in twin windows for 120 sessions; and every later date's eligible-session count, "
    "and so its bootstrap block, shifts by one. v1 was never run, so no v1 result exists to differ from. The tests "
    "assert what is exact: identity before the first listed date, identical signals again once every slot's rank "
    "window has passed the last listed date, identity on bars with no listed date, and identical bar, trend, "
    "risk-unit and held-contract state on every date.",
    "v2: raw verification is stricter than v1's. All twelve frozen chunk files must have a v2 receipt and a matching "
    "file, so stage 0 cannot run on a partly bought window.",
    "v2: the $18.77 limit assumes the four delivered chunks cost the $7.73 quoted. What Databento billed for them, and "
    "whether v1's refused 2014 request was billed, is NOT VERIFIED here.",
    "v2: tests/test_flowtrend_cl.py::test_real_paths_refuse_without_registration_pins_or_stage0 calls v1's verify_raw "
    "on the real raw folder, which now holds four files and would hash them. The v2 build ran v1's tests with that one "
    "test deselected. v2's tests use temporary folders only.",
    "v2: the four delivered files were not opened, parsed or hashed for this freeze. Their sizes and hashes are v1's "
    "receipts; the fetch hashes each file once against its receipt before adopting it.",
]


def checks() -> None:
    """Fail closed unless the records v2 is built on are the ones frozen here. Reads no bar."""
    if ft.sha(ROOT / V1["spec"]) != V1["spec_sha256"]:
        raise SystemExit("refused: SPEC_v1.json is not the registered v1 spec")
    ft.v1.verify_pins(ROOT)
    if (ROOT / ft.CALENDAR_REL).read_text() != base.calendar_text():
        raise SystemExit(f"refused: {ft.CALENDAR_REL} differs from the rule in the engine")
    condition = ROOT / ft.CONDITION_REL
    if not condition.exists() or ft.sha(condition) != ft.CONDITION_SHA256:
        raise SystemExit(f"refused: {ft.CONDITION_REL} is missing or differs from the pinned sha256")
    answer = json.loads(condition.read_text())
    if [r["date"] for r in answer["rows_not_available"]] != list(ft.DEGRADED) or answer["counts"] != {"available": 3447, "degraded": 19}:
        raise SystemExit("refused: the saved vendor condition answer does not give the frozen degraded list")
    from src.research.experiment_registry import read_registry
    rows = read_registry()
    for start, frozen in ft.ADOPTED.items():
        seen = [{"file": r["payload"]["file"], "bytes": r["payload"]["bytes"], "sha256": r["payload"]["sha256"],
                 "v1_receipt_event_id": r["event_id"]}
                for r in ft.named_rows(rows, "dataset_acquisition_receipt", f"{ft.ADOPTED_FROM}-{start}")]
        if seen != [frozen]:
            raise SystemExit(f"refused: the adopted facts for the {start} chunk differ from v1's receipt in the registry")
    for name, key in ((V1["id"], "experiment_event_id"), (ft.ADOPTED_FROM, "acquisition_event_id")):
        if not any(r.get("event_id") == V1[key] and name in (r.get("strategy_id"), r.get("name")) for r in rows):
            raise SystemExit(f"refused: v1's registry row {V1[key][:12]} ({name}) was not found")


def acquisition_payload(digest: str) -> dict:
    payload = base.acquisition_payload(digest)
    payload.update(
        limit_usd=ft.LIMITS["full_window_usd"], limit_remaining_usd=ft.LIMITS["remaining_usd"],
        delivered_quoted_usd=ft.LIMITS["delivered_quoted_usd"], supersedes=ft.ADOPTED_FROM,
        adopted_chunks=ft.ADOPTED, adopted_from=ft.ADOPTED_FROM,
        vendor_degraded_dates=list(ft.DEGRADED), condition_sha256=ft.CONDITION_SHA256,
        purchase="NOT approved by this row. scripts/research/flowtrend_cl_v2_fetch.py refuses until its PURCHASE_APPROVAL "
                 "records the owner's words, adopts the four delivered chunks by hash, re-quotes first and refuses above "
                 "either limit.")
    return payload


def build_spec() -> dict:
    spec = base.build_spec()        # v1's text under the v2 names and session calendar; the three changes follow
    exact = spec["power"]["calendar_exact"]
    weekdays = [d for d in ft.DEGRADED if date.fromisoformat(d).weekday() < 5]
    chunks = [{"start": s, "end": e, "file": v1_fetch.file_name(s, e), "frozen_degraded_days": ft.degraded_days_in(s, e),
               "source": "adopted from v1 by hash" if s in ft.ADOPTED else "to download"} for s, e in v1_fetch.CHUNKS]
    spec.update(
        version=2,
        owner_instruction=base.OWNER + " (v1's build instruction.) v2 was prepared on the main session's instruction of "
                          "2026-12-08 as an unregistered draft, after v1's purchase stopped. The owner has not approved v2.",
        status="FROZEN on synthetic bars only, as an unregistered draft. No engine has read a CL bar, and the four "
               "delivered files were not opened, parsed or hashed for this freeze. Nothing is registered; the v2 "
               "registration and the v2 purchase are NOT approved.",
        precedent="docs/research/DEAD_ENDS.md, 'commodity intraday momentum' row: owner ruling 2026-12-08 'Approved to reopen "
                  "strictly for FLOWTREND-CL-v1'. The ruling names v1 only; see open_points. Registry when v2 was frozen: "
                  "FLOWTREND-CL-v1's registration, its acquisition row and four receipts; no stage-0 or outcome row.",
        red_team_review={**base.RED_TEAM, "scope": "v1's pre-registration pass. The v2 difference is not reviewed in this "
                                                    "spec: the main session records that review with the registration."},
        code_sha256={rel: (ft.approval_normalised_sha(ROOT / rel) if rel in ft.NORMALISED else ft.sha(ROOT / rel)) for rel in CODE},
        code_sha256_note=f"{ft.FETCH_REL} and {ft.v1.FETCH_REL} are hashed with their PURCHASE_APPROVAL line normalised to "
                         "None. The v1 engine and the four v1 scripts are pinned because v2 runs their code.",
        open_points=[p.replace(f"{ft.v1.ID}-STAGE0-OWNER-GO", ft.STAGE0_OWNER_GO).replace("forces v2", "forces a new version")
                     for p in base.OPEN_POINTS] + OPEN_POINTS_V2)
    spec["supersedes"] = {
        **V1, "run": "never. Stage 0 has not run, no engine has read a bar, zero outcome trials.",
        "to_be_recorded": "WITHDRAWN, NOT TESTED, by the main session if the owner approves v2",
        "reason": "v1's purchase cannot complete as frozen. Its spec refuses a chunk on 'HTTP 206 or any x-warning header', "
                  "and Databento answered the 2014 chunk with " + WARNING_SEEN + ". Five more chunks hold a listed day.",
        "delivered_before_the_stop": "four chunks (2010-06-06, 2011, 2012, 2013), receipts in the registry"}
    spec["changes_from_v1"] = {
        "research_rule": "unchanged: bars, slots, EIA rule and calendar file, ranks, trend, risk unit, spacing, execution, "
                         "costs, twins, statistic, baseline, verdict, gate and parameters are v1's code and text",
        "1_acquisition": f"{ft.ACQUISITION}: four delivered chunks adopted by hash, eight downloaded under the warning rule",
        "2_session_calendar": f"{len(weekdays)} vendor-flagged weekdays are not decision sessions",
        "3_identity": "ids, registry event names, spec path, output paths, pin list"}
    spec["design_sources"] += [f"{V1['spec']} (sha256 {V1['spec_sha256']})", ft.CONDITION_REL]
    data = spec["data"]
    data["quote"] = {**base.QUOTE, "delivered_quoted_usd": ft.LIMITS["delivered_quoted_usd"],
                     "limit_remaining_usd": ft.LIMITS["remaining_usd"],
                     "note": "reports/research/flowtrend_cl/databento_cost.json (v1's fresh quote at its fetch): $25.2314 for "
                             "the window, $7.7340 for the four delivered chunks, $17.4973 for the other eight"}
    data["chunks"] = chunks
    data["chunk_files"] = [c["file"] for c in chunks]
    data["adoption"] = {"adopted_from": ft.ADOPTED_FROM, "chunks": ft.ADOPTED,
                        "rule": "At fetch time each delivered chunk gets a receipt under the v2 acquisition carrying the v1 "
                                "receipt's sha256, bytes and event id and adopted_from. The file on disk is hashed once "
                                "against the v1 receipt then; a mismatch refuses. No request is sent for these chunks.",
                        "source": "sha256, bytes and event ids copied from v1's receipts in the registry, not from the files"}
    data["guards"][2] = ("all twelve frozen chunk files must have a v2 acquisition receipt and a file with that receipt's "
                         "sha256, and the raw folder may hold nothing else")
    data["purchase"] = {
        "approved": False, "licence": base.LICENCE,
        "fetch_refuses_unless": ["the PURCHASE_APPROVAL line of the v2 fetch script parses (ast.literal_eval) to a non-empty "
                                 "string", "the frozen v2 pins match", "both v2 registry rows exist for this spec",
                                 "the window passes protected.py, ends at the frozen end time and has the frozen chunks",
                                 "each delivered chunk's v1 receipt equals the frozen facts and its file matches it",
                                 "no chunk still to buy has a file without a v2 receipt or a receipt without a file",
                                 f"a fresh quote is at or below ${ft.LIMITS['full_window_usd']:.2f} for the full window and at "
                                 f"or below ${ft.LIMITS['remaining_usd']:.2f} for the eight chunks still to buy"],
        "limits": {**ft.LIMITS, "basis": "the owner's $26.50, less the $7.73 quoted for the four delivered chunks"},
        "chunk_kept_only_if": {
            "http_status": 200,
            "x_warning": "absent; or a JSON list of warnings that ALL begin with the prefix below, in which every date named "
                         "(YYYY-MM-DD) is in the frozen degraded list, on a chunk whose own date range contains at least "
                         "one frozen degraded day",
            "prefix": ft.WARNING_PREFIX,
            "refused": "HTTP 206 or any other status, any other warning, a named date outside the list, a quality warning "
                       "on a chunk with no listed day, a header that is not a JSON list of texts. Nothing of that chunk is "
                       "kept.",
            "receipt": "records the full warning text and the frozen degraded days in the chunk"},
        "request": "compression=none, encoding=csv, pretty_px, pretty_ts, map_symbols"}
    data["labels"] = data["labels"] + [
        "Vendor-flagged quality: 19 days are listed as degraded by Databento; trade dates equal to a listed date are not "
        "decision sessions, and their bars still feed the trend, ATR and held-contract state"]
    calendar = spec["session_calendar"]
    calendar["not_decision_sessions"] = calendar["not_decision_sessions"] + ["trade dates equal to a vendor-flagged degraded date (v2)"]
    calendar["vendor_degraded"] = {
        "dates": list(ft.DEGRADED), "count": len(ft.DEGRADED), "weekdays": len(weekdays),
        "already_non_decision": [d for d in ft.DEGRADED if d not in weekdays],
        "decision_dates_removed": 2745 - exact["decision_dates_by_rule"],
        "source": {"endpoint": "metadata.get_dataset_condition (free)", "dataset": "GLBX.MDP3",
                   "range": "2010-06-06..2021-06-30", "counts": {"available": 3447, "degraded": 19},
                   "file": ft.CONDITION_REL, "sha256": ft.CONDITION_SHA256, "queried": ft.CONDITION_QUERIED},
        "rule": "A trade date equal to a listed date is not a decision session: it gives no signal, leaves the rank "
                "history and is ineligible as a twin. Its bars are kept for the EMA, ATR and held-contract state, as "
                "with the other excluded dates.",
        "label": "Vendor-flagged quality, known from vendor metadata queried before any bar was read by the engine. "
                 "Outcome-blind: the list was fixed without a price, a signal or a result.",
        "limit": LIMIT_OF_DAY,
        "calendar_file": f"{ft.CALENDAR_REL} is v1's file, reused for its EIA rows and pinned by hash. Its "
                         "non_decision_weekdays field is v1's list and does not carry these dates; the engine does."}
    spec["power"]["v1_calendar_exact"] = "v1: 2,745 decision dates by rule, 536 signals after the literal EIA rule, 429 trades"
    return spec


def register(diff_review: str | None) -> int:
    from src.backtest.gold import registry_events as events
    from src.research.experiment_registry import read_registry, register_experiment
    spec, digest = ft.verify_pins(ROOT)
    if any(r.get("event_type") == "experiment_registration" and r.get("strategy_id") == ft.ID for r in read_registry()):
        raise SystemExit(f"{ft.ID} is already registered; a change needs a new versioned id")
    parameters = {"sleeve": ft.SLEEVE, "trials": 1, "stage0_first": True, "gate": spec["stage0"]["gate"],
                  "params": spec["params"], "eia_variant": spec["eia_fallback"]["variant"],
                  "eia_rule": spec["eia_fallback"]["rule"], "calendar_sha256": spec["calendar"]["sha256"],
                  "acquisition": ft.ACQUISITION, "supersedes": spec["supersedes"]["id"],
                  "supersedes_spec_sha256": spec["supersedes"]["spec_sha256"],
                  "vendor_degraded_dates": spec["session_calendar"]["vendor_degraded"]["dates"],
                  "condition_sha256": ft.CONDITION_SHA256}
    if diff_review:
        path = Path(diff_review).resolve()
        parameters["red_team_review_v2_diff"] = {"file": str(path.relative_to(ROOT)), "sha256": ft.sha(path)}
    new = register_experiment(
        hypothesis=spec["hypothesis"], strategy_id=ft.ID, spec_sha256=digest, parameters=parameters,
        instrument="CL (GLBX.MDP3 CL.v.0, CL.v.1; MCL costs, proxy)", timeframe="5m",
        partition=f"discovery {ft.DATA_START}..{ft.DATA_END_EXCLUSIVE} (exclusive); validation 2021-07-01..2026-06-30 unbought",
        status="registered", timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"), source=SOURCE)
    print(ft.ID, "registered" if new else "already registered")
    row = events.record("dataset_acquisition_registration", ft.ACQUISITION, acquisition_payload(digest), source=SOURCE)
    print(ft.ACQUISITION, "recorded", row["event_id"][:12])
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--diff-review", help="with --register: the red team's review of the v2 difference, recorded in the row")
    args = ap.parse_args()
    if args.register:
        return register(args.diff_review)
    if SPEC.exists():
        raise SystemExit("SPEC_v2.json exists: the spec is frozen; a change needs a new version")
    checks()
    text = json.dumps(build_spec(), indent=1) + "\n"
    if not args.write:
        print(text)
        print("dry run: nothing written")
        return 0
    SPEC.write_text(text)
    SPEC.with_suffix(".sha256").write_text(f"{ft.sha(SPEC)}  SPEC_v2.json\n")
    print("calendar (v1's, reused):", ft.sha(ROOT / ft.CALENDAR_REL))
    print("frozen:", ft.sha(SPEC))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
