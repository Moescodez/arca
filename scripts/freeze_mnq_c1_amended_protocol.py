"""Freeze amended protocol A1 for the MNQ-C1 independent evaluation, before any outcome exists.

A1 changes one thing in TF-MNQ-C1-INDEPENDENT-01: the evidence standard for the historical exchange
calendar (gate G4). It adds an explicit data-licence gate. Strategy, window, execution, costs and
decision rules are the original's, bound here by hash. The original stays registered and unedited.

Reads only calendar evidence and the original's preregistration. Opens no price data.

    .venv/bin/python scripts/freeze_mnq_c1_amended_protocol.py            # write and freeze
    .venv/bin/python scripts/freeze_mnq_c1_amended_protocol.py --register # also append registry events
    .venv/bin/python scripts/freeze_mnq_c1_amended_protocol.py --check    # verify the freeze
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

BASE = ROOT / "reports/futures/trade_first/mnq_c1_independent_evaluation"
OUT = BASE / "amended_a1"
ORIGINAL_ID = "TF-MNQ-C1-INDEPENDENT-01"
AMENDED_ID = "TF-MNQ-C1-INDEPENDENT-01-A1"
ORIGINAL_PLAN_SHA = "4b80d97824f74b8a5cc627f7045c1b0566e86eeb7247612c2b431d6907c25ba7"
WINDOW = ("2023-11-01", "2024-10-25")

# Every file the calendar decision rests on. Hashes are taken now and frozen.
SOURCES = {
    "ORIGINAL_PREREG": ("v1/PREREGISTRATION.json", "-", "Frozen original protocol"),
    "CME_MNQ_HOURS": ("calendar_certification_v1/sources/CME_MNQ_HOURS.web.txt", "T2",
                      "CME Clearing Advisory 19-118, MNQ product hours: Globex Sunday-Friday 17:00-16:00 CT"),
    "CME_THANKSGIVING_2023": ("calendar_certification_v1/sources/CME_THANKSGIVING_2023.web.txt", "T2",
                              "CME trading-hours notice thanksgiving-day-2023.pdf, text capture, bytes not held"),
    "CME_CHRISTMAS_2023": ("calendar_dependency_v2/sources/CHRISTMAS.web.txt", "T2",
                           "CME trading-hours notice christmas-day-2023.pdf, text capture, bytes not held"),
    "CME_NEWYEAR_2024": ("calendar_certification_v1/sources/CME_NEWYEAR_2024.web.txt", "T2",
                         "CME trading-hours notice new-years-day-2024.pdf, text capture, bytes not held"),
    "CME_MSN12_04_23": ("primary_check_v4/sources/MSN.web.txt", "T2-TD",
                        "CME Market Surveillance notice MSN12-04-23, 2023-12-04: 2024 holidays mapped to trade dates. "
                        "Trade-date identity only, never matching hours"),
    "CME_MEP_2024": ("primary_check_v4/sources/MEP.web.txt", "X",
                     "CME Messaging Efficiency Program holiday calendar. Holiday recognition only, not a schedule"),
    "PGM_MLK": ("public_calendar_v3/sources/MLK.pdf", "T3c", "Paragon Global Markets broker schedule, PDF created 2024-01-09"),
    "PGM_PRESIDENTS": ("public_calendar_v3/sources/Presidents.pdf", "T3c", "PGM, PDF created 2024-02-13"),
    "PGM_GOODFRIDAY": ("public_calendar_v3/sources/GoodFriday.pdf", "T3c", "PGM, PDF created 2024-03-25"),
    "PGM_GOODFRIDAY_RENDER": ("public_calendar_v3/sources/GoodFriday.png", "T3c", "Rendered page of PGM_GOODFRIDAY"),
    "PGM_MEMORIAL": ("public_calendar_v3/sources/Memorial.pdf", "T3c", "PGM, PDF created 2024-05-21"),
    "PGM_JUNETEENTH": ("public_calendar_v3/sources/Juneteenth.pdf", "T3c", "PGM, PDF created 2024-06-14"),
    "PGM_INDEPENDENCE": ("public_calendar_v3/sources/Independence.pdf", "T3c", "PGM, PDF created 2024-07-01"),
    "PGM_INDEPENDENCE_RENDER": ("public_calendar_v3/sources/Independence.png", "T3c", "Rendered page of PGM_INDEPENDENCE"),
    "OPTIMUS_LABOR": ("public_calendar_v3/sources/Labor.png", "T3c",
                      "Optimus Futures broker schedule image, printed 2024-08-15, posted 2024-08-29. Header typo SEPT 4"),
    "IQFEED_JUNETEENTH": ("public_calendar_v3/sources/IQFeed.http_body", "T3c",
                          "DTN IQFeed vendor schedule, updated 2024-07-08, explicit trade-date assignment"),
    "IQFEED_GOODFRIDAY": ("public_calendar_v3/sources/FURTHER_WEB_CAPTURE.txt", "T3c",
                          "DTN IQFeed Good Friday 2024 page, updated 2024-05-16, text capture"),
    "KIBOT_CALENDAR": ("public_calendar_v3/sources/Kibot.http_body", "T3r",
                       "Kibot vendor holiday calendar with a CME equity-index futures column, retrospective"),
    "NYSE_2023": ("calendar_certification_v1/sources/NYSE_2023.pdf", "X", "NYSE cash calendar. Corroborates date identity only"),
    "NYSE_2024": ("calendar_certification_v1/sources/NYSE_2024.pdf", "X", "NYSE cash calendar. Corroborates date identity only"),
    "OBSERVED_COVERAGE": ("public_calendar_v3/DATE_RECONCILIATION.csv", "T4",
                          "Bar counts per date from earlier coverage checks. Counts only, no prices"),
}

TIERS = {
    "T1": "Authenticated CME record: original exchange bytes held and hashed",
    "T2": "Exchange-issued CME record held as captured text or an archived copy, original bytes not held",
    "T2-TD": "Exchange-issued CME trade-date mapping. Admissible for trade-date identity only, never for matching hours",
    "T3c": "Contemporaneous broker or vendor schedule: names the CME Globex equity-index row, published no later than 90 days after the date",
    "T3r": "Retrospective broker or vendor schedule naming the CME equity-index futures session",
    "T4": "Observed bar counts. Corroborate or contradict only, never establish",
    "X": "Not schedule evidence: generic holiday lists, cash-market calendars, clearing, settlement, reporting or messaging calendars",
}

RULES = {
    "facts": {
        "F1_daytime_state": "CME Globex equity-index matching state during 09:30-16:00 ET: regular, closed, halt at a time, or close at a time. Sets expected RTH minutes",
        "F2_trade_date_identity": "Whether the civil date is an exchange trade date with its own regular session. Sets the immediate scheduled previous session that C1 uses for reference levels",
    },
    "time": "Matching times are stated in America/Chicago. Chicago and New York change DST on the same dates, so ET = CT + 1 hour for every date in the window. Regular-hours grid: 09:30-15:59 ET minute starts, 390 minutes",
    "admit_F1": [
        "Any T1 or T2 statement, with no contradicting T1 or T2 statement, or",
        "At least two T3 statements from independent publishers that agree, at least one T3c, each naming the equity-index Globex row rather than pit, ClearPort or a generic list",
        "And in both cases no unresolved contradiction from any tier, including T4",
    ],
    "admit_F2": [
        "A T1 or T2 trading-hours notice assigning the date's trading to a trade date, or",
        "A T2-TD exchange trade-date mapping, consistent with an admitted F1 and not contradicted by any T1-T3 statement",
        "A vendor label that names bars by civil date is not a trade-date statement and cannot contradict F2",
    ],
    "regular_days": "A weekday is a regular 390-minute session when MNQ product hours (T2) apply and no T1-T3 source in the record lists an exception for it. Completeness of the 2024 holiday list rests on CME MSN12-04-23 (T2-TD). 2023 rests on the two CME notices, with NYSE and Kibot as cross-checks",
    "conflict_resolution": [
        "1. Higher tier prevails for the same fact",
        "2. Within a tier: product-row specific over generic, contemporaneous over retrospective, explicit statement over inference, rendered document over machine-extracted text",
        "3. A T4 contradiction of an admitted F1, meaning bars present for more than two minutes inside a stated closure or halt, makes the date unresolved",
        "4. Anything still conflicting is UNRESOLVED",
        "Strategy outcomes, profitability and trade counts are never inputs to any step. No outcome exists when this protocol is frozen",
    ],
    "unresolved_dates": "An UNRESOLVED date and the next weekday session are both excluded from evaluation as calendar exclusions, not no-trade sessions, and reported before outcomes",
    "blocking": "BLOCK if more than three dates are UNRESOLVED, or if exclusions leave fewer than 180 evaluation sessions",
    "freeze": "Calendar, classifications and rules are frozen by hash before data admission. Evidence found later goes into a newly registered version only, and only before any outcome. After execution nothing is amended",
}

# Exception dates. F1 and F2 are decided from the sources above, by the rules above.
EXCEPTIONS = {
    "2023-11-23": dict(name="Thanksgiving", f1="HALT 12:00 CT (13:00 ET)", f1_sources=["CME_THANKSGIVING_2023"], f1_tier="T2",
                       scheduled=False, f2="Trading from Wed 17:00 CT to the Thu 12:00 CT halt is trade date Fri Nov 24", f2_sources=["CME_THANKSGIVING_2023"], f2_tier="T2",
                       corroboration=["KIBOT_CALENDAR", "NYSE_2023"]),
    "2023-11-24": dict(name="Day after Thanksgiving", f1="CLOSE 12:15 CT (13:15 ET), 225 RTH minutes", f1_sources=["CME_THANKSGIVING_2023"], f1_tier="T2",
                       scheduled=True, minutes=225, f2="Own trade date", f2_sources=["CME_THANKSGIVING_2023"], f2_tier="T2",
                       corroboration=["KIBOT_CALENDAR", "OBSERVED_COVERAGE"]),
    "2023-12-25": dict(name="Christmas", f1="CLOSED", f1_sources=["CME_CHRISTMAS_2023"], f1_tier="T2",
                       scheduled=False, f2="Equities preopen 16:00 CT, open 17:00 CT Dec 25 for trade date Tue Dec 26", f2_sources=["CME_CHRISTMAS_2023"], f2_tier="T2",
                       corroboration=["KIBOT_CALENDAR", "NYSE_2023"]),
    "2024-01-01": dict(name="New Year's Day", f1="CLOSED, no day session", f1_sources=["CME_NEWYEAR_2024"], f1_tier="T2",
                       scheduled=False, f2="Equities open 17:00 CT Jan 1 for trade date Tue Jan 2", f2_sources=["CME_NEWYEAR_2024", "CME_MSN12_04_23"], f2_tier="T2",
                       corroboration=["KIBOT_CALENDAR", "NYSE_2024"]),
    "2024-01-15": dict(name="Martin Luther King Jr. Day", f1="HALT 12:00 CT (13:00 ET)", f1_sources=["PGM_MLK", "KIBOT_CALENDAR"], f1_tier="T3",
                       scheduled=False, f2="Holiday mapped to trade date Fri Jan 12, next business day Tue Jan 16", f2_sources=["CME_MSN12_04_23"], f2_tier="T2-TD",
                       corroboration=["CME_MEP_2024", "NYSE_2024", "OBSERVED_COVERAGE"]),
    "2024-02-19": dict(name="Presidents' Day", f1="HALT 12:00 CT (13:00 ET)", f1_sources=["PGM_PRESIDENTS", "KIBOT_CALENDAR"], f1_tier="T3",
                       scheduled=False, f2="Holiday mapped to trade date Fri Feb 16, next business day Tue Feb 20", f2_sources=["CME_MSN12_04_23"], f2_tier="T2-TD",
                       corroboration=["CME_MEP_2024", "NYSE_2024", "OBSERVED_COVERAGE"]),
    "2024-03-29": dict(name="Good Friday", f1="CLOSED all day; no Thu Mar 28 overnight session", f1_sources=["PGM_GOODFRIDAY_RENDER", "IQFEED_GOODFRIDAY", "KIBOT_CALENDAR"], f1_tier="T3",
                       scheduled=False, f2="Holiday mapped to trade date Thu Mar 28, next business day Mon Apr 1. IQFeed: Sun Mar 31 opening is for trade date Apr 1", f2_sources=["CME_MSN12_04_23", "IQFEED_GOODFRIDAY"], f2_tier="T2-TD",
                       corroboration=["CME_MEP_2024", "NYSE_2024", "OBSERVED_COVERAGE"],
                       note="Resolved discrepancy: PGM's machine-extracted text places CLOSED after the Monday column. The rendered page shows Friday CLOSED and Monday REGULAR for every Globex row. Rule 2 (rendered over extracted). Good Friday is year-specific: Kibot shows 2023 with a session to 09:15 ET, so no other year was used"),
    "2024-05-27": dict(name="Memorial Day", f1="HALT 12:00 CT (13:00 ET)", f1_sources=["PGM_MEMORIAL", "KIBOT_CALENDAR"], f1_tier="T3",
                       scheduled=False, f2="Holiday mapped to trade date Fri May 24, next business day Tue May 28", f2_sources=["CME_MSN12_04_23"], f2_tier="T2-TD",
                       corroboration=["CME_MEP_2024", "NYSE_2024", "OBSERVED_COVERAGE"]),
    "2024-06-19": dict(name="Juneteenth", f1="HALT 12:00 CT (13:00 ET), resume 17:00 CT", f1_sources=["PGM_JUNETEENTH", "IQFEED_JUNETEENTH", "KIBOT_CALENDAR"], f1_tier="T3",
                       scheduled=False, f2="Holiday mapped to trade date Tue Jun 18, next Thu Jun 20. IQFeed: Jun 18 17:00 CT opening and the Jun 19 halt and resume are trade date Jun 20", f2_sources=["CME_MSN12_04_23", "IQFEED_JUNETEENTH"], f2_tier="T2-TD",
                       corroboration=["CME_MEP_2024", "NYSE_2024", "OBSERVED_COVERAGE"]),
    "2024-07-03": dict(name="Day before Independence Day", f1="CLOSE 12:15 CT (13:15 ET), 225 RTH minutes", f1_sources=["PGM_INDEPENDENCE_RENDER", "KIBOT_CALENDAR"], f1_tier="T3",
                       scheduled=True, minutes=225, f2="Own trade date; it is the trade date that the Jul 4 holiday maps to", f2_sources=["CME_MSN12_04_23"], f2_tier="T2-TD",
                       corroboration=["OBSERVED_COVERAGE"], note="T4: 225 bars, 09:30-13:14 ET, agree. NYSE's 13:00 ET cash close is a different market"),
    "2024-07-04": dict(name="Independence Day", f1="HALT 12:00 CT (13:00 ET)", f1_sources=["PGM_INDEPENDENCE_RENDER", "KIBOT_CALENDAR"], f1_tier="T3",
                       scheduled=False, f2="Holiday mapped to trade date Wed Jul 3, next business day Fri Jul 5", f2_sources=["CME_MSN12_04_23"], f2_tier="T2-TD",
                       corroboration=["CME_MEP_2024", "NYSE_2024", "OBSERVED_COVERAGE"],
                       note="Not material: Jul 5's previous session is Jul 3, an excluded early close, so Jul 5 has no C1 reference levels either way. The development binding listed 2025-07-04 as a scheduled early close; that was a vendor session label in another year"),
    "2024-09-02": dict(name="Labor Day", f1="HALT 12:00 CT (13:00 ET), resume 17:00 CT", f1_sources=["OPTIMUS_LABOR", "KIBOT_CALENDAR"], f1_tier="T3",
                       scheduled=False, f2="Holiday mapped to trade date Fri Aug 30, next business day Tue Sep 3", f2_sources=["CME_MSN12_04_23"], f2_tier="T2-TD",
                       corroboration=["CME_MEP_2024", "NYSE_2024", "OBSERVED_COVERAGE"],
                       note="Optimus header says MON, SEPT 4, 2024; Sep 4 was a Wednesday. Its column and post date say Sep 2, and CME MSN12-04-23 names Sep 2 as Labor Day. Date identity resolved by T2-TD; the times come from Optimus and Kibot"),
}

LICENCE = {
    "gate": "L1 data licence: admitted bars must come from a source whose written terms, on file, permit storage and automated processing for the owner's private research",
    "candidates": [
        {"source": "TradingView Desktop chart exports, overlap_recovery_v3 (246 complete dates)", "coverage": "yes",
         "licence": "NOT_PERMITTED_ON_ITS_FACE", "basis": "TradingView Policies section 3: display-only use; no machine processing. docs/DATA_RIGHTS_AND_COVERAGE.md. No written permission on file"},
        {"source": "Massive futures aggregates (current account)", "coverage": "no",
         "licence": "OWNER_STATED_RESOLVED_2026-11-02_WRITTEN_SCOPE_NOT_ON_FILE",
         "basis": "Two availability probes on 2026-10-28 returned 0 bars (v1/PROVIDER_PROBES.json). Current plan reaches about two years back. Owner declined an upgrade on 2026-11-02"},
        {"source": "FirstRate Data MNQ contract files", "coverage": "yes, per vendor page", "licence": "PERMITTED_PRIVATE_USE",
         "basis": "Requires a purchase ($199.95 MNQ). Not authorised by this request"},
        {"source": "Kibot MNQ 1-minute", "coverage": "listed, start unverified", "licence": "PERMITTED_INTERNAL_USE",
         "basis": "Requires a purchase. Not authorised by this request"},
    ],
    "status": "BLOCKED_NO_LICENSED_SOURCE_ON_HAND",
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def weekdays():
    day, end = date.fromisoformat(WINDOW[0]), date.fromisoformat(WINDOW[1])
    while day <= end:
        if day.weekday() < 5:
            yield day.isoformat()
        day += timedelta(days=1)


def build_calendar() -> list[dict]:
    rows, previous = [], None
    for day in weekdays():
        exception = EXCEPTIONS.get(day)
        scheduled = exception["scheduled"] if exception else True
        minutes = exception.get("minutes", 390 if scheduled else 0) if exception else 390
        kind = "regular" if scheduled and minutes == 390 else "early_close" if scheduled else "not_a_trade_date"
        rows.append({
            "date": day, "weekday": date.fromisoformat(day).strftime("%a"),
            "scheduled_session": scheduled, "schedule_type": kind, "expected_rth_minutes": minutes,
            "rth_interval_et": f"09:30-{(datetime(2000, 1, 1, 9, 30) + timedelta(minutes=minutes - 1)).strftime('%H:%M')} starts" if minutes else "",
            "previous_scheduled_session": previous if scheduled else "",
            "exception": exception["name"] if exception else "",
            "f1_daytime_state": exception["f1"] if exception else "REGULAR, product hours",
            "f1_tier": exception["f1_tier"] if exception else "T2 base rule",
            "f1_sources": ";".join(exception["f1_sources"]) if exception else "CME_MNQ_HOURS",
            "f2_trade_date": exception["f2"] if exception else "Own trade date",
            "f2_tier": exception["f2_tier"] if exception else "T2 base rule",
            "f2_sources": ";".join(exception["f2_sources"]) if exception else "CME_MNQ_HOURS",
            "resolution": "ADMITTED" if exception else "ADMITTED_BASE_RULE",
            "note": exception.get("note", "") if exception else "",
        })
        if scheduled:
            previous = day
    return rows


def check_exceptions(sources: dict) -> list[str]:
    """Apply the admission rules mechanically to each exception date."""
    problems = []
    for day, e in EXCEPTIONS.items():
        tiers = [sources[s]["tier"] for s in e["f1_sources"]]
        if e["f1_tier"] == "T2":
            ok = any(t == "T2" for t in tiers)
        else:
            publishers = {s.split("_")[0] for s in e["f1_sources"]}
            ok = len(publishers) >= 2 and any(t == "T3c" for t in tiers) and all(t.startswith("T3") for t in tiers)
        if not ok:
            problems.append(f"{day}: F1 does not meet its admission rule")
        f2 = [sources[s]["tier"] for s in e["f2_sources"]]
        if not any(t in ("T1", "T2", "T2-TD") for t in f2):
            problems.append(f"{day}: F2 lacks exchange-issued support")
        if any(sources[s]["tier"] in ("X", "T4") for s in e["f1_sources"] + e["f2_sources"]):
            problems.append(f"{day}: a non-schedule source was used to establish a fact")
    return problems


def protocol(original: dict, calendar_sha: str, sources_sha: str, calendar: list[dict]) -> dict:
    scheduled = [r for r in calendar if r["scheduled_session"]]
    full = [r for r in scheduled if r["schedule_type"] == "regular"]
    return {
        "schema": "mnq_c1_independent_evaluation_amended_v1",
        "evaluation_id": AMENDED_ID,
        "amends": ORIGINAL_ID,
        "original_plan_sha256": ORIGINAL_PLAN_SHA,
        "authorised_by": "Owner request in Claude Code, 2026-11-02: prospective, versioned amendment of the calendar-evidence policy",
        "frozen_before_outcomes": True,
        "label": "Amended-protocol historical evaluation. Not a pass of the original frozen G4 requirement",
        "candidate_id": original["candidate_id"],
        "candidate_rules_changed": False,
        "hypothesis": original["hypothesis"],
        "unchanged_from_original": {
            "data_except_calendar": {k: v for k, v in original["data"].items() if k != "calendar"},
            "execution": original["execution"],
            "analysis": original["analysis"],
            "execution_scenarios": original["execution_scenarios"],
            "note": "IOC canonical local engine as preregistered. CLAUDE.md now routes new research to replay_resting_limit_v2; this is not new research but the preregistered test of the unchanged candidate. A resting-limit version would need its own registration",
        },
        "changed": {
            "calendar_original": original["data"]["calendar"],
            "calendar_amended": "Evidence hierarchy T1-T4 and admission rules in this file; the frozen calendar CALENDAR.csv is the only session schedule. Shortened and closed sessions excluded without imputation; holidays are never inferred from missing bars",
            "added_gate": LICENCE["gate"],
        },
        "evidence_tiers": TIERS,
        "rules": RULES,
        "calendar": {"file": "CALENDAR.csv", "sha256": calendar_sha, "weekdays": len(calendar), "scheduled_sessions": len(scheduled),
                     "full_sessions": len(full), "early_closes": [r["date"] for r in scheduled if r["schedule_type"] == "early_close"],
                     "not_trade_dates": [r["date"] for r in calendar if not r["scheduled_session"]], "unresolved": []},
        "sources": {"file": "SOURCES.json", "sha256": sources_sha},
        "licence": LICENCE,
        "one_run_only": "Exactly one of TF-MNQ-C1-INDEPENDENT-01 and A1 may ever run on this window. If all original G4 documents are bound before A1 runs, the original runs and A1 is withdrawn unexecuted. Once A1 runs, the original can never run as an independent test",
        "gates": {
            "G1_unchanged_candidate": "inherited",
            "G2_independence": "inherited",
            "G3_native_availability": "requires a licensed source (L1)",
            "G4A_amended_calendar": "PASS_FROZEN_HERE",
            "G5_quality_warmup_sessions": "pending data",
            "G6_dataset_hash_binding": "pending data",
            "G7_execution_definition": "inherited, data-bound adapter pending",
            "L1_data_licence": LICENCE["status"],
        },
        "execute_allowed": False,
        "blocked_by": ["L1_data_licence", "G3_native_availability"],
    }


def write_once(path: Path, text: str) -> None:
    with path.open("x", encoding="utf-8") as handle:
        handle.write(text)


def freeze() -> dict:
    original_path = BASE / SOURCES["ORIGINAL_PREREG"][0]
    if sha(original_path) != ORIGINAL_PLAN_SHA:
        raise SystemExit("Original preregistration hash changed: stop")
    original = json.loads(original_path.read_text())
    sources = {}
    for key, (rel, tier, description) in SOURCES.items():
        path = BASE / rel
        sources[key] = {"path": str(path.relative_to(ROOT)), "tier": tier, "description": description, "sha256": sha(path)}
    problems = check_exceptions(sources)
    if problems:
        raise SystemExit("Admission rules not met: " + "; ".join(problems))
    calendar = build_calendar()
    if len(calendar) != 258 or sum(r["schedule_type"] == "regular" for r in calendar) != 246:
        raise SystemExit("Calendar shape differs from the recorded weekday set: stop")
    OUT.mkdir(exist_ok=False)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(calendar[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(calendar)
    write_once(OUT / "CALENDAR.csv", buffer.getvalue())
    write_once(OUT / "SOURCES.json", json.dumps({"tiers": TIERS, "sources": sources}, indent=2) + "\n")
    plan = protocol(original, sha(OUT / "CALENDAR.csv"), sha(OUT / "SOURCES.json"), calendar)
    plan["frozen_at_utc"] = datetime.now(timezone.utc).isoformat()
    write_once(OUT / "PROTOCOL.json", json.dumps(plan, indent=2) + "\n")
    receipt = {"evaluation_id": AMENDED_ID, "frozen_at_utc": plan["frozen_at_utc"],
               "files": {name: sha(OUT / name) for name in ("PROTOCOL.json", "CALENDAR.csv", "SOURCES.json")},
               "price_data_opened": False, "outcomes_exist": False, "original_files_modified": False}
    write_once(OUT / "FREEZE.json", json.dumps(receipt, indent=2) + "\n")
    return receipt


def check() -> list[str]:
    receipt = json.loads((OUT / "FREEZE.json").read_text())
    problems = [f"{name} changed" for name, digest in receipt["files"].items() if sha(OUT / name) != digest]
    sources = json.loads((OUT / "SOURCES.json").read_text())["sources"]
    problems += [f"source {key} changed" for key, s in sources.items() if sha(ROOT / s["path"]) != s["sha256"]]
    if sha(BASE / SOURCES["ORIGINAL_PREREG"][0]) != ORIGINAL_PLAN_SHA:
        problems.append("original preregistration changed")
    return problems


def register() -> None:
    from src.research import experiment_registry as registry
    receipt = json.loads((OUT / "FREEZE.json").read_text())
    plan_sha = receipt["files"]["PROTOCOL.json"]
    source = str((OUT / "PROTOCOL.json").relative_to(ROOT))
    added = registry.register_experiment(
        hypothesis="Unchanged MNQ-C1 has positive after-modeled-cost net expectancy on the unconsumed 2023-11-01 to 2024-10-25 MNQ window, "
                   "evaluated under the amended calendar-evidence protocol A1",
        strategy_id=AMENDED_ID, spec_sha256=plan_sha,
        parameters={"amends": ORIGINAL_ID, "original_plan_sha256": ORIGINAL_PLAN_SHA, "candidate_id": "TF-TRADEFIRST-MNQ-C1-v1",
                    "config": {"family": "SWEEP", "tf": 5, "exit": "2R", "entry": "IOC"}, "calendar_sha256": receipt["files"]["CALENDAR.csv"]},
        instrument="MNQ", timeframe="1m execution / 5m confirmation",
        partition="independent_historical_candidate_2023-11-01_2024-10-25_PENDING_ADMISSION; amended calendar protocol; no protected windows",
        status="PREREGISTERED_AMENDED_BLOCKED_DATA_LICENCE", timestamp=receipt["frozen_at_utc"], source=source)
    now = datetime.now(timezone.utc).isoformat()
    note = registry.append_event({
        "event_id": hashlib.sha256(f"amendment-a1:{plan_sha}".encode()).hexdigest(),
        "event_type": "experiment_gate_status", "strategy_id": ORIGINAL_ID, "plan_sha256": ORIGINAL_PLAN_SHA,
        "status": "ORIGINAL_PRESERVED_G4_UNMET; AMENDMENT_A1_REGISTERED; AT_MOST_ONE_OF_01_OR_A1_MAY_RUN",
        "amendment_plan_sha256": plan_sha, "source": source, "recorded_at": now,
        "outcomes_generated": False, "broker_execution_enabled": False})
    print(json.dumps({"registered_a1": added, "original_note": note, "plan_sha256": plan_sha}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        found = check()
        print("FREEZE VERIFIED" if not found else "FREEZE BROKEN: " + "; ".join(found))
        sys.exit(1 if found else 0)
    if not OUT.exists():
        print(json.dumps(freeze(), indent=2))
    if args.register:
        register()
