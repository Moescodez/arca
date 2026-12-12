#!/usr/bin/env python3
"""Freeze and register the forward paper trial CYBORG-PAPER-TRACKER-v1 (Sleeve A, one trial; owner, 2026-12-07).

    .venv/bin/python scripts/cyborg/paper_tracker_freeze.py              # prints the spec; writes nothing
    .venv/bin/python scripts/cyborg/paper_tracker_freeze.py --write      # saves the spec and its sha256, pinning the rule files
    .venv/bin/python scripts/cyborg/paper_tracker_freeze.py --register   # registers the trial and records Monday's list

The spec pins the tracker config and the rule module (src/cyborg/paper_tracker.py). After the registration the tracker
runs only while those two files and the spec are the ones registered: a changed rule is a new version and a new trial.
--register needs the owner's decision and grant rows (scripts/cyborg/paper_records.py --apply) and committed rule files.
It then records the list for 2026-12-07 from the file the morning run saved before the open, if and only if no bar of
that session is in the store and it is before 18:00 ET on that day. No price bar is opened here: building a list reads
the store up to its as-of session, as the screen does.
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.cyborg import paper_records  # noqa: E402
from src.cyborg import data, paper_ledger, paper_tracker as tracker, rules  # noqa: E402

SPEC = paper_ledger.SPEC
SHA = SPEC.with_suffix(".json.sha256")
PROPOSAL = ROOT / "docs/research/proposals/CYBORG_PAPER_TRACKER_v1.yaml"
CHECK = ROOT / "docs/cyborg/CYBORG_PAPER_TRACKER_v1.check.json"
FIRST_LIST = ROOT / "reports/cyborg/leader_v1/watchlist_2026-12-07.json"
FIRST_LIST_SHA256 = "231f624f7253e673a7616b681bf129f1c0c228fcaae9b28deab1689b55be6f76"      # the file as the 06:07Z morning run wrote it
ALSO = ("configs/cyborg_leader_v1.json", "src/cyborg/screen.py", "src/cyborg/paper_ledger.py", "src/cyborg/rules.py")
ASSUMED_SD_R, ASSUMED_DESIGN_EFFECT = 1.3, 2.25          # not measured: nothing is known about this rule's R before the trial


def sha(path: Path) -> str:
    return paper_ledger.file_sha(path)


def power(p: dict) -> dict:
    """What 100 entries can show. One-sided 0.10, power 0.80; the SD and the clustering are assumptions, not measurements."""
    n = int(p["sample"]["primary_entries"])
    z = 1.2816 + 0.8416
    return {"n": n, "alpha_one_sided": p["sample"]["alpha_one_sided"], "power": 0.8, "assumed_sd_r": ASSUMED_SD_R,
            "assumed_design_effect_from_shared_weeks": ASSUMED_DESIGN_EFFECT,
            "detectable_mean_r_if_trades_were_independent": round(z * ASSUMED_SD_R / math.sqrt(n), 3),
            "detectable_mean_r_with_shared_weeks": round(z * ASSUMED_SD_R / math.sqrt(n / ASSUMED_DESIGN_EFFECT), 3),
            "at_the_floor_of_60": round(z * ASSUMED_SD_R / math.sqrt(60 / ASSUMED_DESIGN_EFFECT), 3),
            "reading": "The sample can show only a large edge, roughly 0.3R to 0.4R a trade. A smaller true edge will most likely "
                       "come out NOT_SUPPORTED. The assumptions are not measured: no bar was opened to set them."}


def build() -> dict:
    p = tracker.load()
    check = json.loads(CHECK.read_text()) if CHECK.exists() else {}
    first = json.loads(FIRST_LIST.read_text()) if FIRST_LIST.exists() else {}
    return {
        "id": tracker.TRIAL, "version": 1, "sleeve": "A", "frozen_on": "2026-12-07", "trial_count": 1,
        "kind": "Forward paper trial. Discovery-level: a result cannot be promoted, sized or traded. Broker execution is off.",
        "question": "Do the clear Top-10 names of the CYBORG-LEADER-v1 interim-rule list, bought on a break of the prior-day high, earn "
                    "a positive mean R after costs, and more than the same rule earns on the other liquid uptrend names of the same lists?",
        "owner_approval": {"record": paper_records.DECISIONS, "registration": paper_records.OWNER_APPROVAL["2_registration"],
                           "rules": paper_records.OWNER_APPROVAL["3_tracker_rules"], "table": paper_records.TABLE,
                           "data_use_record": data.PAPER_USE_RECORD, "data_use": paper_records.OWNER_APPROVAL["1_data_use"]},
        "red_team": "Waived by the owner for this spec (2026-12-07), to meet the 18:00 ET cutoff. No independent review was made.",
        "rule": p,
        "pinned": {rel: sha(ROOT / rel) for rel in paper_ledger.PINNED},
        "recorded_not_pinned": {**{rel: sha(ROOT / rel) for rel in ALSO}, str(PROPOSAL.relative_to(ROOT)): sha(PROPOSAL),
                                str(CHECK.relative_to(ROOT)): sha(CHECK) if CHECK.exists() else None},
        "decision_rule": {
            "sample": "Entries (breakouts) on clear names from lists that are timely and ranked by the registered rule, ordered by "
                      "session then rank; the first 100. If the list for 2027-02-03 passes with fewer, the sample is what exists.",
            "when": "Once, when every sample trade is closed: after the 100th entry's week, or after the last list's week. Before that "
                    "the label is RUNNING_INTERIM_DESCRIPTIVE_NO_VERDICT and every table is descriptive.",
            "statistic": "Mean R of the closed sample trades at 5 bps slippage a side.",
            "tests": "One-sided, alpha 0.10, 10,000 sign flips of whole entry weeks (seed in the rule). (1) the mean R is above zero; "
                     "(2) the mean over entry weeks of (sample mean R minus pool mean R that week) is above zero.",
            "labels": {"PAPER_SUPPORTED_DEVELOPMENT_ONLY": "both tests pass", "RULE_POSITIVE_RANK_NOT_SHOWN": "test 1 passes, test 2 does not",
                       "NOT_SUPPORTED": "test 1 fails or the mean is not positive",
                       "INSUFFICIENT_SAMPLE": "fewer than 60 closed sample trades or fewer than 6 entry weeks",
                       "INTEGRITY_LIMITED": "closed / (closed + clear names the tracker could not score) below 0.90"},
            "reported_beside": "Win rate, breakout rate, mean R at 10 bps, the per-trade Sharpe at 5 and 10 bps (cost-fragile when "
                               "doubling the slippage cuts it by more than 30%), the groups the owner asked for (rank 1-5 against 6-10, "
                               "POST_EARNINGS against not, clear against warning), the plain open-to-week-close hold, the most "
                               "positions open at once against the Sleeve A limit of 10, and the report-only neighbours.",
            "not_permitted": "No result here changes the screen, the list or any rule. A change to the tracker rule is a new version "
                             "and a new counted trial. The weekly tables are not a reason to stop, extend or re-cut the sample."},
        "first_list": {"for_session": "2026-12-07", "file": str(FIRST_LIST.relative_to(ROOT)), "sha256": FIRST_LIST_SHA256,
                       "generated_utc": first.get("generated_utc"), "as_of_session": first.get("as_of_session"),
                       "note": "Written by the 06:07Z morning run, before Monday's open. The tracker rules were tabled at 06:27Z and "
                               "approved by the owner at 17:02Z, during Monday's session. The registration is made before any "
                               "2026-12-07 bar is in the store. Claude looked at no 2026-12-07 price before the freeze."},
        "data": {"bars": "Massive grouped daily bars, US common stocks, data/cyborg/leader_v1 (private, gitignored)",
                 "authorization": "CYBORG-LEADER-v1-SCREEN-COLLECTION-AUTH-1", "grant": data.PAPER_USE_RECORD,
                 "scored_from": p["lists"]["first_session"],
                 "protected_windows": "Every session is in protected 2026-H2 or later and is forward data collected under the owner's "
                                      "authorization. No sealed holdout date is read: the store starts 2026-11-02 and the tracker scores "
                                      "from 2026-12-07. The store's exposure of the index, gold and context families is on record "
                                      "(CYBORG-LEADER-v1-2026H2-DAILY-EXPOSURE-1).",
                 "licence": "Massive: private research use, on the owner's statement of 2026-11-02. Bars and results stay private."},
        "gates": {
            "G1_precedent": "No direct precedent in the registry (check file). Related closed studies are negative: the five-year "
                            "daily pattern study (-0.038R on 552 trades), H1-H6 daily trend and pullback, sector relative strength "
                            "(docs/research/DEAD_ENDS.md). The owner was told before approving. This is a forward measurement of "
                            "one fixed rule, not a search.",
            "G2_risk_unit": "R = entry fill minus the prior-day low, floored at 0.25 x ATR20. Deviation from the gate's wording: the "
                            "floor uses the screen's 20-session ATR, not a 14-session one. Synthetic check on the frozen code: "
                            "tests/test_cyborg_paper_tracker.py (SD of R below 5 on a made-up market). Results are also in percent.",
            "G3_power": power(p),
            "proposal_check": {"verdict": check.get("verdict"), "flags": check.get("flags"),
                               "exception": "No validation leg. The owner approved one forward sample of 100 entries; the best label "
                                            "is development-level and an independent trial would be needed before any further claim."}},
        "limits": ["Daily bars cannot order the high and the low inside a session: an entry session that touches both levels is a full loss.",
                   "Fills at the prior high and prior low are assumed, with 5 bps a side. Opening gaps fill at the open. No commission.",
                   "The clear and warning groups depend on the SEC and Finnhub reads of each morning run; an unread filing is a warning name.",
                   "A day without a morning run before 18:00 ET has no list and is simply missing from the sample.",
                   "All trades of a week share that week's market move; the test flips whole weeks for that reason, and about 8 weeks is a small number of them.",
                   "The interim ranking rule is itself untested and is replaced by the full rule on 2027-02-04. A result here says nothing about the full rule.",
                   "Stock breakouts, not options: this says nothing about the owner's 21-45 DTE calls."],
    }


def uncommitted() -> list[str]:
    files = list(paper_ledger.PINNED)
    out = subprocess.run(["git", "status", "--porcelain", "--", *files], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [line[3:] for line in out.splitlines()]


def register(now: datetime) -> int:
    from src.research import experiment_registry as registry
    cfg, p = rules.load(), tracker.load()
    if not SPEC.exists() or not SHA.exists() or SHA.read_text().split()[0] != sha(SPEC):
        raise SystemExit("refused: write the spec first (--write)")
    spec, digest = json.loads(SPEC.read_text()), sha(SPEC)
    for rel, want in spec["pinned"].items():
        if sha(ROOT / rel) != want:
            raise SystemExit(f"refused: {rel} changed after the spec was written; write the spec again")
    if uncommitted():
        raise SystemExit(f"refused: commit these first, exactly as they stand: {uncommitted()}")
    if rules.sha() != p["screen"]["rules_sha256"]:
        raise SystemExit("refused: the CYBORG rule set on disk is not the one the tracker is frozen for")
    rows = registry.read_registry()
    names = {r.get("name") for r in rows}
    if paper_records.DECISIONS not in names or not data.paper_use_granted("paper_tracker", cfg, rows):
        raise SystemExit("refused: the owner's decision and grant rows are not on the registry (scripts/cyborg/paper_records.py --apply)")
    reg = paper_ledger.registration(rows)
    if reg is not None and reg.get("spec_sha256") != digest:
        raise SystemExit(f"refused: {tracker.TRIAL} is registered with another spec; a changed spec is a new version")
    if reg is None:
        ok = registry.register_experiment(
            hypothesis=f"{tracker.TRIAL} (Sleeve A, forward paper): {spec['question']}", strategy_id=tracker.TRIAL, spec_sha256=digest,
            parameters={"sleeve": "A", "kind": "forward paper trial, discovery-level, cannot promote", "trial_count": 1,
                        "primary_entries": p["sample"]["primary_entries"], "min_usable": p["sample"]["min_usable"],
                        "min_entry_weeks": p["sample"]["min_entry_weeks"], "alpha_one_sided": p["sample"]["alpha_one_sided"],
                        "evaluation_deadline": p["sample"]["evaluation_deadline"], "slippage_bps": p["costs"]["slippage_bps"],
                        "pinned": spec["pinned"], "screen_rules_sha256": p["screen"]["rules_sha256"], "ranking_mode": p["screen"]["ranking_mode"],
                        "owner_decision": paper_records.DECISIONS, "data_use_grant": data.PAPER_USE_RECORD,
                        "red_team": "waived by the owner", "proposal_check": spec["gates"]["proposal_check"]["verdict"],
                        "spec": str(SPEC.relative_to(ROOT))},
            instrument="US common stocks: the CYBORG-LEADER-v1 Top-10 list, simulated long stock on paper", timeframe="1D",
            partition=f"forward: lists for {p['lists']['first_session']} to {p['lists']['last_session']}, each recorded before its session's bar",
            status="registered", timestamp=now.isoformat(timespec="seconds"), source="scripts/cyborg/paper_tracker_freeze.py")
        if not ok:
            raise SystemExit(f"{tracker.TRIAL} registration was not written")
    print(tracker.TRIAL, "registered" if reg is None else "already registered", "| spec", digest)
    ok, why = paper_ledger.ready(cfg)
    if not ok:
        raise SystemExit(f"registered, but the tracker cannot run: {why}")
    first = date.fromisoformat(spec["first_list"]["for_session"])
    stored = data.stored_sessions()
    if any(r["payload"]["for_session"] == first.isoformat() for r in paper_ledger.read()):
        print(f"The list for {first} is already in the tracker ledger.")
        return 0
    if not stored or stored[-1] >= first or not tracker.timely(first, now, stored[-1], p):
        print(f"The list for {first} is NOT recorded: its bar is in the store, or it is past 18:00 ET. The sample starts with the next list.")
        return 0
    if not FIRST_LIST.exists() or sha(FIRST_LIST) != FIRST_LIST_SHA256:
        print(f"The list for {first} is NOT recorded: {FIRST_LIST.name} is not the file the 06:07Z run wrote. The sample starts with the next list.")
        return 0
    snap = paper_ledger.snapshot(cfg, json.loads(FIRST_LIST.read_text()), now, source="IMPORTED_AT_REGISTRATION")
    print(paper_ledger.morning_line(snap, paper_ledger.settle(cfg, now)))
    return 0


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--register", action="store_true")
    a = ap.parse_args(argv)
    now = now or datetime.now(timezone.utc)
    if a.register:
        return register(now)
    text = json.dumps(build(), indent=1, ensure_ascii=False) + "\n"
    if not a.write:
        print(text)
        print("DRY RUN: nothing written. Use --write.")
        return 0
    if SPEC.exists() and SPEC.read_text() != text and paper_ledger.registration() is not None:
        raise SystemExit("refused: the trial is registered; a changed spec is a new version")
    if not CHECK.exists():
        raise SystemExit("refused: run scripts/research/check_proposal.py on the proposal first (its result is recorded in the spec)")
    if uncommitted():
        raise SystemExit(f"refused: commit these first, exactly as they stand: {uncommitted()}")
    SPEC.write_text(text)
    SHA.write_text(f"{sha(SPEC)}  {SPEC.name}\n")
    print("spec written:", sha(SPEC))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
