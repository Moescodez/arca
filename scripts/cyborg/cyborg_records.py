#!/usr/bin/env python3
"""CYBORG-LEADER-v1: the owner's approval and decisions, the exposure record, the data authorization, the baseline
grant and the rule change of 2026-12-07, as registry rows.

    .venv/bin/python scripts/cyborg/cyborg_records.py --first-session 2026-11-02            # prints the rows; writes nothing
    .venv/bin/python scripts/cyborg/cyborg_records.py --first-session 2026-11-02 --apply \
        [--trial-use "<the owner's words letting the baseline leg of the exit comparison read these bars>"]

Row 1, research_decision CYBORG-LEADER-v1-OWNER-APPROVAL: the owner's five decisions of 2026-12-05, word for word, with
the hash of the rule set they approve.
Row 1b, research_decision CYBORG-LEADER-v1-OWNER-DECISIONS-2026-12-06: the owner's five sign-offs of 2026-12-06, word for
word. They fix the first stored session at 2026-11-02 and replace item 5 of row 1: the manual-versus-1.5 x ATR
comparison is kept in the journal as a personal discipline metric, and no trial is registered for it.
Row 2, research_decision CYBORG-LEADER-v1-2026H2-DAILY-EXPOSURE-1: the store holds large-cap and gold-miner daily bars
of protected 2026-H2, so later daily-horizon index, gold or single-stock studies on these dates must disclose it. The
matching entries in src/data_acquisition/protected.py (EXPOSURES; one each for the index, gold and context families,
starting on or before --first-session) are a separate, owner-approved edit; the collector makes no request until they
exist.
Row 3, forward_collection_authorization CYBORG-LEADER-v1-SCREEN-COLLECTION-AUTH-1: Massive grouped daily bars for US
common stocks only, from --first-session, for live screening and never as research evidence.
Row 4, only with --trial-use, research_decision CYBORG-LEADER-v1-TRIAL-USE-GRANT-1: the owner's words letting the
baseline leg of the manual-versus-1.5 x ATR exit comparison read the stored bars of the traded underlyings. Without it
the store is for screening only and the morning run settles no trade. The row keeps the name and the trial key the
code reads; its payload says that no trial is registered (owner, 2026-12-06). The grant is a row of its own so that
it can be given after the others, by running the same command again with --trial-use.
Row 5, research_decision CYBORG-LEADER-v1-RULE-CHANGE-2026-12-07-INTERIM-WARMUP: the owner's words of 2026-12-07 adding
the interim warm-up ranking (INTERIM_20D_WARMUP, used only while 20 to 63 sessions are stored), with the hash of the
rule set before and after. Rows 1 and 1b keep the hash of the rule set they were given for. The command refuses a rule
set on disk whose hash is not the one recorded here: another change needs the owner's words and a new record.

--first-session is the owner's choice and has no default. The owner chose 2026-11-02 on 2026-12-06; any other date is
refused here and needs the owner's new words and a new versioned record. A date on or before 2026-10-30 lies inside the dates of the
sealed M2K and MGC holdouts: it is refused unless --sealed-dates carries the owner's words for exactly that, and src/cyborg/data.py
checks for those words on row 2 before it requests or reads such a session.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.cyborg import data, exit_trial, journal, rules  # noqa: E402

STUDY = "CYBORG-LEADER-v1"
APPROVAL = "CYBORG-LEADER-v1-OWNER-APPROVAL"
EXPOSURE = data.EXPOSURE_RECORD
GRANT = data.TRIAL_USE_RECORD
DECISIONS = "CYBORG-LEADER-v1-OWNER-DECISIONS-2026-12-06"
AUTHORIZED_ON = "2026-12-05"
DECIDED_ON = "2026-12-06"
DECIDED_FIRST_SESSION = "2026-11-02"
RULE_CHANGE = "CYBORG-LEADER-v1-RULE-CHANGE-2026-12-07-INTERIM-WARMUP"
CHANGED_ON = "2026-12-07"
RULES_SHA256_2026_12_05 = "99afb6bf73989ea000988449d8f3cf519c28e7bb436d77a14a4f77d95e44518c"      # approved 12-05, in force on 12-06
RULES_SHA256_2026_12_07 = "fa8b8928aa2c687b1a194338ebd9353b38fe6087633b5ae7e89f5b1f76d8c60d"      # with screen.interim_warmup
SEALED_HOLDOUT_ENDS = data.SEALED_HOLDOUT_ENDS
OWNER_WORDS = {
    "summary": "Approve CYBORG plan with Decision 2 updated (drop the $400 cap)",
    "1_dte_structure": "Approved — 21–45 DTE single long calls as a new CYBORG rule set (leaving ARCA OPTIONS at 90+ DTE).",
    "2_risk_cap": "Drop the $400 / $4.00 full-premium cap completely so mega-cap leaders ($90+ like NVDA/META/AVGO) are never filtered out. "
                  "Let me size my own contracts freely, while still recording actual premium paid as R alongside the mandatory underlying "
                  "invalidation level, −40% premium stop, and 7-DTE exit floor.",
    "3_daily_bars": "Approved — authorize Massive grouped daily for common stocks only (including the ~70-session warm-up) strictly for "
                    "CYBORG screening, never as research evidence.",
    "4_option_quotes": "Approved — manual broker-ticket entry for v1.",
    "5_forward_comparison": "Approved — register manual exits vs. 1.5× ATR underlying trail as 1 Sleeve A forward trial before the first trade.",
    "also": "Also fix the `SEC_USER_AGENT` vs `SEC_EDGAR_USER_AGENT` env mismatch in `src/desk/sec_events.py` while building, then proceed in "
            "your exact order (universe/ban list -> screen -> earnings tags -> journal -> daily guard check) with synthetic tests at each step.",
}
# The owner's message of 2026-12-06, word for word. Decision 4 replaces item 5_forward_comparison above.
OWNER_DECISIONS = {
    "summary": "The CYBORG-LEADER-v1 code is already built and green (566 tests) — do NOT run any more red-team passes. Here are my final "
               "sign-offs on all 5 decisions:",
    "1_first_stored_session": "First stored session: **2026-11-02** (keeps M2K/MGC holdouts untouched).",
    "2_protection_entries": "Protection entries: Approved — add the three `protected.EXPOSURES` entries for the CYBORG daily store.",
    "3_baseline_bars": "Baseline bars: Approved — allow the passive 1.5× ATR exit baseline to read the CYBORG screening bars for live forward "
                       "comparison on my own trades.",
    "4_registration": "Registration exception: Keep the manual-vs-1.5× ATR comparison running locally inside the CYBORG journal as a personal "
                      "discipline metric — no formal registry trial registration needed.",
    "5_backup": "Backup: Approved — add the CYBORG journal to `scripts/backup_thesisforge.py`.",
    "instruction": "Go ahead and apply these, commit the CYBORG build locally (no push), pull the 2026-11-02 onward Massive common-stock "
                   "screening bars, and print my **first live CYBORG morning watchlist** (top single-stock leaders, earnings tags, and key "
                   "ATR/prior-day levels) ready for tomorrow's open.",
}


# The owner's message of 2026-12-07, word for word.
OWNER_RULE_CHANGE = ("Go with Option 3: add an interim warm-up ranking mode (e.g., 20-session return percentile + close > 10 DMA > 20 DMA, "
                     "clearly labelled `INTERIM_20D_WARMUP`) whenever stored sessions are between 20 and 63, automatically switching to the "
                     "full 63-session / 20–50 DMA rule once 64 sessions are on disk (2027-02-04). Keep all sealed holdout dates untouched. "
                     "Commit locally and re-run `watchlist_2026-12-07.md` so I get my ranked Top-10 single-stock leaders, live SEC/Finnhub "
                     "earnings tags, and key ATR/prior-day levels for Monday's open.")


def _h(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def sealed_overlap(first: date) -> list[str]:
    return [f"{name}, sealed to {end}" for name, end in SEALED_HOLDOUT_ENDS.items() if first <= end]


def scope(first: date, sealed_words: str) -> str:
    text = ("Existing Massive subscription. Grouped daily bars (unadjusted) for US common stocks only: Massive type CS, filtered in memory "
            "before anything is saved; index trackers, ETFs, funds and ADRs are never stored; rows under $5 or under $25M of daily dollar "
            "volume are dropped unless the stock has a journaled trade. Also the reference ticker list and the split list (no prices). "
            f"Sessions from {first.isoformat()}, then each new session. Permitted use: CYBORG-LEADER-v1 live screening for Sleeve A "
            f"(watchlist, levels, guard checks). One further use exists only if the owner grants it in the registry row {GRANT}: the "
            "baseline leg of the owner's manual-versus-1.5 x ATR exit comparison, which reads the stored bars of the traded "
            "underlyings from the ATR window before each entry to the baseline's exit. That comparison is a personal discipline "
            f"metric kept in the CYBORG journal; no trial is registered for it (owner, {DECIDED_ON}).")
    text += (" Never research evidence: nothing stored may be used to discover, tune, select or judge a rule. Disclosure: no index or gold "
             "instrument is requested by name or stored, but large-cap and gold-miner daily bars carry the daily information of protected "
             f"2026-H2 ({EXPOSURE}); any later daily-horizon index, gold or single-stock study on these dates must disclose it.")
    hit = sealed_overlap(first)
    if hit:
        text += (f" The first sessions are dates of sealed holdouts ({'; '.join(hit)}), stored on the owner's words '{sealed_words}'.")
    return text


def approval_event() -> dict:
    cfg = rules.load()
    payload = {"owner_statement": OWNER_WORDS, "approved_on": AUTHORIZED_ON, "sleeve": "A", "rules_config": "configs/cyborg_leader_v1.json",
               "rules_sha256": RULES_SHA256_2026_12_05, "evidence_label": cfg["evidence_label"],
               "what_it_is": "A live-assist screen and discipline journal. Not a backtest, not a trial and not evidence of an edge.",
               "risk": "No premium cap in CYBORG (decision 2). R is the premium actually paid. The Desk's $400 limit is unchanged and does not apply.",
               "prior_rule_left_in_place": "ARCA OPTIONS v2 keeps its 90-day minimum (owner, 2026-11-20).",
               "broker_execution_enabled": False, "tradingview_automation": "not used; STOP_TRADINGVIEW_AUTOMATION stands"}
    return {"event_id": _h({"event": "research_decision", "name": APPROVAL, "rules": payload["rules_sha256"]}),
            "event_type": "research_decision", "name": APPROVAL, "strategy_id": STUDY, "sleeve": "A", "status": "OWNER_APPROVED_BUILD",
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "payload": payload, "payload_sha256": _h(payload),
            "source": "scripts/cyborg/cyborg_records.py", "broker_execution_enabled": False}


def decisions_event() -> dict:
    payload = {"owner_statement": OWNER_DECISIONS, "decided_on": DECIDED_ON, "sleeve": "A", "rules_sha256": RULES_SHA256_2026_12_05,
               "first_stored_session": DECIDED_FIRST_SESSION,
               "replaces": f"Item 5_forward_comparison of {APPROVAL} ({AUTHORIZED_ON}: 'register ... as 1 Sleeve A forward trial before the "
                           f"first trade'). {exit_trial.TRIAL} is not registered, and no trade waits for a registration.",
               "comparison_status": "PERSONAL_DISCIPLINE_METRIC_NOT_EVIDENCE. The manual-versus-1.5 x ATR figure is kept in the journal and "
                                    "shown on the scorecard for closed and settled trades. No test is run on it, and nothing can be "
                                    "promoted, selected or claimed from it. It is not a registered trial and not research evidence.",
               "red_team": "No further red-team pass, on the owner's words. The second read of the revised code left no verdict on file "
                           "(docs/cyborg/RED_TEAM_PRE_REG_CYBORG_EXIT_TRIAL_v1.md).",
               "claude_note_not_owner_words": "When these words were given, 22 tests of the registered-trial scripts "
                                              "(tests/test_cyborg_trial_scripts.py) were stale against the last code revision of 2026-12-05 "
                                              "and did not pass; the working tree was not green. docs/TAKEOVER_CHECKPOINT.md has the state "
                                              "after the repair.",
               "broker_execution_enabled": False, "tradingview_automation": "not used; STOP_TRADINGVIEW_AUTOMATION stands"}
    return {"event_id": _h({"event": "research_decision", "name": DECISIONS}), "event_type": "research_decision", "name": DECISIONS,
            "strategy_id": STUDY, "sleeve": "A", "status": "OWNER_DECIDED",
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "payload": payload, "payload_sha256": _h(payload),
            "source": "scripts/cyborg/cyborg_records.py", "broker_execution_enabled": False}


def rule_change_event(journal_events: int) -> dict:
    cfg = rules.load()
    s, w = cfg["screen"], cfg["screen"]["interim_warmup"]
    payload = {"owner_statement": OWNER_RULE_CHANGE, "decided_on": CHANGED_ON, "sleeve": "A", "rules_config": "configs/cyborg_leader_v1.json",
               "previous_rules_sha256": RULES_SHA256_2026_12_05, "rules_sha256": RULES_SHA256_2026_12_07,
               "evidence_label": cfg["evidence_label"], "ranking_label": w["label"],
               "interim_rule": {"used_while_stored_sessions": f"{w['min_sessions']} to {s['rs_lookback']}",
                                "uptrend": f"close > SMA{w['sma_fast']} > SMA{w['sma_slow']}, no rising-average condition",
                                "rank": f"{w['rs_lookback']}-session price return, as a percentile among the liquid names",
                                "first_ranked_store": f"{w['rs_lookback'] + 1} sessions: the return and the ATR need one close before the window"},
               "full_rule_unchanged": {"from_stored_sessions": s["rs_lookback"] + 1, "first_list_for": "2027-02-04",
                                       "uptrend": f"close > SMA{s['sma_fast']} > SMA{s['sma_slow']}, both rising over {s['rising_lookback']} sessions",
                                       "rank": f"{s['rs_lookback']}-session price return", "switch": "by the count of stored sessions; no manual step"},
               "unchanged": "The universe and ban list, the liquidity floor, the top 10, the levels, the option, guardrail and risk rules, "
                            f"the first stored session ({DECIDED_FIRST_SESSION}) and the data authorization. No session is added to the "
                            "store by this change, and no sealed-holdout date is requested or read.",
               "evidence_status": "RULE_SCREEN_UNTESTED. The interim rule is a different rule from the full one and equally untested: no "
                                  "backtest, no trial, not evidence of an edge. The stored bars were not used to choose or judge it.",
               "how_the_values_were_set": "The owner's example values were taken as written. No interim list was computed before they were "
                                          "fixed, and no other value was tried.",
               "journal_events_before_the_change": journal_events,
               "claude_note_not_owner_words": "The owner's words name no rising-average condition, so the interim rule has none. A store of "
                                              "exactly 20 sessions shows no name, because a 20-session return needs 21 closes. Each plan row "
                                              "in the journal records which rule ranked the name (watchlist_ranking), and every journal line "
                                              "carries the hash of the rule set in force.",
               "broker_execution_enabled": False, "tradingview_automation": "not used; STOP_TRADINGVIEW_AUTOMATION stands"}
    return {"event_id": _h({"event": "research_decision", "name": RULE_CHANGE, "rules": RULES_SHA256_2026_12_07}),
            "event_type": "research_decision", "name": RULE_CHANGE, "strategy_id": STUDY, "sleeve": "A", "status": "OWNER_DECIDED_RULE_CHANGE",
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "payload": payload, "payload_sha256": _h(payload),
            "source": "scripts/cyborg/cyborg_records.py", "broker_execution_enabled": False}


def exposure_event(first: date, sealed_words: str) -> dict:
    payload = {"families": list(data.EXPOSURE_FAMILIES), "from": first.isoformat(), "store": "data/cyborg/leader_v1 (gitignored)",
               "exposed": "Daily bars of liquid US common stocks from this date, kept for the CYBORG-LEADER-v1 screen. The S&P 500, "
                          "Nasdaq-100 and Dow daily paths can be approximated from the large caps, and gold's from the miners. The owner "
                          "and Claude see a daily ranked list built from them.",
               "consequence": "Not clean for any later daily-horizon index, gold or single-stock rule on these dates: such a study must "
                              "disclose this store. Intraday validation is unaffected in substance and must still disclose it. MNQ-C1 "
                              "forward and the MGC forecast journal are frozen protocols and are unaffected.",
               "sealed_holdout_dates_included": sealed_overlap(first), "owner_statement": OWNER_WORDS["3_daily_bars"],
               "owner_statement_on_the_first_session": OWNER_DECISIONS["1_first_stored_session"],
               "owner_statement_on_the_protected_entries": OWNER_DECISIONS["2_protection_entries"],
               "owner_statement_on_sealed_dates": sealed_words or None, "research_use": "NOT_GRANTED"}
    return {"event_id": _h({"event": "research_decision", "name": EXPOSURE}), "event_type": "research_decision", "name": EXPOSURE,
            "strategy_id": STUDY, "sleeve": "A", "status": "EXPOSURE_RECORDED",
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "payload": payload, "payload_sha256": _h(payload),
            "source": "scripts/cyborg/cyborg_records.py", "broker_execution_enabled": False}


def grant_event(words: str, cfg: dict) -> dict:
    payload = {"trial": exit_trial.TRIAL, "authorization": cfg["data"]["collection_authorization"], "owner_statement": words,
               "granted_use": "The baseline leg of the owner's manual-versus-1.5 x ATR exit comparison: settling each closed live trade "
                              "from the stored bars of its underlying, from the ATR window before the entry to the baseline's exit, and "
                              "showing the running figure on the scorecard.",
               "registration": f"NOT_REGISTERED. Owner, {DECIDED_ON}: '{OWNER_DECISIONS['4_registration']}' The name {exit_trial.TRIAL} "
                               "is kept here only as the key the code reads.",
               "evidence_status": "PERSONAL_DISCIPLINE_METRIC_NOT_EVIDENCE: no test is run, and nothing can be promoted, selected or claimed.",
               "not_granted": "Any other research use. Nothing stored may be used to discover, tune, select or judge a rule.",
               "sleeve": "A"}
    return {"event_id": _h({"event": "research_decision", "name": GRANT}), "event_type": "research_decision", "name": GRANT,
            "strategy_id": STUDY, "sleeve": "A", "status": "OWNER_GRANTED_TRIAL_USE",
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "payload": payload, "payload_sha256": _h(payload),
            "source": "scripts/cyborg/cyborg_records.py", "broker_execution_enabled": False}


def main(argv: list[str] | None = None) -> int:
    from src.data_acquisition import forward_collection as fc
    from src.research import experiment_registry as registry
    ap = argparse.ArgumentParser()
    ap.add_argument("--first-session", required=True, help="the first stored session: the owner's choice (no default)")
    ap.add_argument("--trial-use", default="", help="the owner's words letting the baseline leg of the exit comparison read these bars")
    ap.add_argument("--sealed-dates", default="", help="the owner's words for storing sessions on sealed-holdout dates")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    cfg = rules.load()
    if rules.sha() != RULES_SHA256_2026_12_07:
        raise SystemExit(f"refused: configs/cyborg_leader_v1.json is not the rule set recorded on {CHANGED_ON} ({RULE_CHANGE}). A changed "
                         "rule set needs the owner's words and a new record")
    first = date.fromisoformat(a.first_session)
    if not rules.is_session(first, cfg):
        raise SystemExit(f"refused: {first} is not a session in the CYBORG calendar")
    if sealed_overlap(first) and len(a.sealed_dates.strip()) < 12:
        raise SystemExit(f"refused: {first} is on or before the end of a sealed holdout ({'; '.join(sealed_overlap(first))}). Storing those "
                         "dates needs the owner's own words in --sealed-dates; the first session after both is 2026-11-02")
    if first.isoformat() != DECIDED_FIRST_SESSION:
        raise SystemExit(f"refused: the owner fixed the first stored session at {DECIDED_FIRST_SESSION} on {DECIDED_ON}; {first} needs "
                         "the owner's new words and a new versioned record")
    if a.trial_use and len(a.trial_use.strip()) < 12:
        raise SystemExit("refused: --trial-use needs the owner's words")
    d = cfg["data"]
    auth = dict(name=d["collection_authorization"], instrument=d["authorization_instrument"], source=d["source"],
                first_session=first.isoformat(), scope=scope(first, a.sealed_dates.strip()),
                owner_statement=f"{AUTHORIZED_ON}: '{OWNER_WORDS['3_daily_bars']}' {DECIDED_ON}: '{OWNER_DECISIONS['1_first_stored_session']}'",
                authorized_on=DECIDED_ON)
    events = [approval_event(), decisions_event(), exposure_event(first, a.sealed_dates.strip())]
    grant = grant_event(a.trial_use.strip(), cfg) if a.trial_use.strip() else None
    change = rule_change_event(len(journal.read(journal.PATH)))
    if not a.apply:
        print(json.dumps(events + [{"event_type": fc.AUTH_EVENT, **auth}] + ([grant] if grant else []) + [change], indent=1, ensure_ascii=False))
        print("DRY RUN: nothing written. Use --apply.")
        return 0
    rows = registry.read_registry()
    same = [r for r in rows if r.get("name") == APPROVAL]
    if same and same[0]["payload"].get("rules_sha256") != events[0]["payload"]["rules_sha256"]:
        raise SystemExit(f"{APPROVAL} exists for another rule-set hash; a changed rule set needs a new version and a new approval")
    changed = [r for r in rows if r.get("name") == RULE_CHANGE]
    if changed and changed[0]["payload"].get("rules_sha256") != RULES_SHA256_2026_12_07:
        raise SystemExit(f"{RULE_CHANGE} exists for another rule-set hash; it is kept as recorded")
    decided = [r for r in rows if r.get("name") == DECISIONS]
    seen = [r for r in rows if r.get("name") == EXPOSURE]
    if seen and seen[0]["payload"].get("from") != first.isoformat():
        raise SystemExit(f"{EXPOSURE} exists from {seen[0]['payload'].get('from')}; another first session needs a new versioned record")
    for event, present in ((events[0], same), (events[1], decided), (events[2], seen)):
        if not present and not registry.append_event(event):
            raise SystemExit(f"{event['name']} was not written")
        print(event["name"], "already recorded" if present else "recorded")
    row = fc.record_authorization(**auth)
    print(row["name"], "in the registry; first session", row["payload"]["first_session"])
    if grant:
        held = [r for r in rows if r.get("name") == GRANT]
        if held and held[0]["payload"].get("owner_statement") != grant["payload"]["owner_statement"]:
            raise SystemExit(f"{GRANT} exists with other words; it is kept as recorded")
        if not held and not registry.append_event(grant):
            raise SystemExit(f"{GRANT} was not written")
        print(GRANT, "already recorded" if held else "recorded")
    else:
        print(f"No --trial-use: the store is for screening only. The morning run settles no trade without {GRANT}.")
    if not changed and not registry.append_event(change):
        raise SystemExit(f"{RULE_CHANGE} was not written")
    print(RULE_CHANGE, "already recorded" if changed else "recorded")
    print("Next: the owner-approved EXPOSURES entries in src/data_acquisition/protected.py (index, gold and context, starting on or "
          f"before {first}). The collector makes no request before them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
