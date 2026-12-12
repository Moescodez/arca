#!/usr/bin/env python3
"""CYBORG-LEADER-v1 paper week: the owner's decisions of 2026-12-07 and the two paper data-use grants, as registry rows.

    .venv/bin/python scripts/cyborg/paper_records.py            # prints the rows; writes nothing
    .venv/bin/python scripts/cyborg/paper_records.py --apply

Row 1, research_decision CYBORG-LEADER-v1-OWNER-DECISIONS-2026-12-07-PAPER-WEEK: the owner's request and approval of
2026-12-07, word for word: a paper week, the separate paper option journal, the auto-paper tracker registered as one
Sleeve A forward paper trial, the tracker rules as tabled, and the red-team spec review waived.
Row 2, research_decision CYBORG-LEADER-v1-PAPER-USE-GRANT-1: the owner's words letting two paper uses read the stored
bars: the paper tracker (bars from 2026-12-07, to score the watchlist) and the paper journal's exit comparison (the bars
of the paper trades' underlyings). src/cyborg/data.py (paper_use_granted) reads this row. Every other research use
stays not granted.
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
from src.cyborg import data, paper_tracker, rules  # noqa: E402

STUDY = "CYBORG-LEADER-v1"
DECISIONS = "CYBORG-LEADER-v1-OWNER-DECISIONS-2026-12-07-PAPER-WEEK"
GRANT = data.PAPER_USE_RECORD
DECIDED_ON = "2026-12-07"
# The owner's two messages of 2026-12-07, word for word.
OWNER_REQUEST = (
    "I want to run this full week (Monday 2026-12-07 through Friday 2026-12-11) strictly as **Paper Trading** on `CYBORG-LEADER-v1` (keep "
    "broker execution OFF and keep sealed holdouts untouched). Add a clean two-layer **Paper Trading Mode (`--paper`)** so I get both "
    "automatic tracking of the system's recommendations AND optional manual option paper trades, cleanly isolated from any future "
    "real-money journal: 1. **Auto-Paper Stock Tracker (zero manual input):** - Automatically log and track simulated paper trades on "
    "every \"clear\" Top-10 name from each day's watchlist using Massive daily OHLC bars after the close (e.g., simulated long entry if "
    "price breaks above Prior High, tracked against Prior Low invalidation and a 1.5× ATR trail, through Friday's close). - Measure "
    "**rank accuracy** (Top 1–5 vs. 6–10, `POST_EARNINGS` vs. non-earnings, clear vs. warning names), breakout hit rate, mechanical win "
    "rate, and average R. 2. **Manual Cyborg Option Paper Journal (`--paper`):** - Keep `plan / entry / exit / guard` available with a "
    "`--paper` flag (separate paper journal) where I can type live broker **Ask** at entry and **Bid** at exit (never mid) for the 1–3 "
    "option setups I personally pick on TradingView, measuring my real option win rate, Ask→Bid % return, stop/DTE breaches, and manual "
    "exit vs. 1.5× ATR trail. 3. **Weekly Paper Scorecard (`scorecard --paper`):** - Print both tables side-by-side at the end of the week "
    "so I can see (a) how well the system's own recommendations performed automatically, and (b) how my manual option picks performed. "
    "Show me the build plan and the exact 2–3 daily commands I'll run once ready.")
OWNER_APPROVAL = {
    "summary": "Approved — build Layer 2 first, then Layers 1 and 3, and freeze the tracker well before 18:00 ET today so Monday "
               "2026-12-07 counts cleanly:",
    "1_data_use": "Data use: \"The paper tracker may read the CYBORG bars from 2026-12-07 to score the watchlist.\"",
    "2_registration": "Registration: Register the auto-paper tracker as 1 Sleeve A forward paper trial (target sample: first 100 "
                      "clear-name entries, with an interim Friday 2026-12-11 weekly scorecard). Waive the red-team spec review so we "
                      "don't miss today's 18:00 ET freeze cutoff.",
    "3_tracker_rules": "Tracker rules: Approved exactly as written in your table (with the ongoing 100-clear-entry sample plus this "
                       "Friday's interim scorecard).",
    "4_paper_exit_comparison": "Paper exit comparison: \"The paper exit comparison may read the bars of my paper trades' underlyings.\"",
    "closing": "Commit locally once tests pass, freeze the tracker before 18:00 ET, and ping me as soon as Layer 2 (`--paper` option "
               "journal) is ready to use.",
}
# The table the owner approved "exactly as written" (Claude's build plan of 2026-12-07, shown before Monday's open).
TABLE = {
    "Candidates": "All 10 names on each day's list, 12-07 to 12-11. Clear names are the headline group; warning names are tracked for "
                  "comparison only",
    "Entry": "On the list's own session only: long if the high goes above the prior high. Fill at the prior high, or at the open if it "
             "opens above. 5 bps slippage a side, also reported at 10",
    "Invalidation": "Prior low. Fill there, or at the open if it gaps below",
    "R": "Entry minus prior low, floored at 0.25 × ATR20. Results are also given in %",
    "Both levels hit on the entry day": "A daily bar cannot say which came first, so it counts as a full −1R loss and is flagged",
    "Trail": "The journal's existing baseline: highest close since entry minus 1.5 × ATR20; a close below it exits at the next open",
    "Time exit": "Friday 12-11 close",
    "Repeats": "One open trade per ticker",
    "Benchmarks": "The same rule on every other liquid uptrend name that day (about 300), and plain open-to-Friday-close on the Top 10",
}


def _h(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def decisions_event() -> dict:
    payload = {"owner_request": OWNER_REQUEST, "owner_statement": OWNER_APPROVAL, "decided_on": DECIDED_ON, "sleeve": "A",
               "rules_sha256": rules.sha(), "tracker_rules_table_approved": TABLE,
               "times_utc": {"owner_request": "2026-12-07T06:23:25Z", "table_shown_to_the_owner": "2026-12-07T06:27:10Z",
                             "owner_approval": "2026-12-07T17:02:17Z",
                             "note": "The table was shown before Monday's 09:30 ET open. The approval came at 12:02 ET, during "
                                     "Monday's session. Line breaks in the owner's two messages are flattened here; the words are unchanged."},
               "what_was_decided": {
                   "paper_week": "2026-12-07 to 2026-12-11 is paper only. Broker execution stays off.",
                   "paper_option_journal": "A journal file of its own (data/journal/cyborg_leader_v1_paper.jsonl), reached with --paper. "
                                           "Entries fill at the typed ask and exits at the typed bid.",
                   "tracker": f"{paper_tracker.TRIAL}: one Sleeve A forward paper trial, to be registered by "
                              "scripts/cyborg/paper_tracker_freeze.py before the 2026-12-07 bars exist in the store.",
                   "red_team": "The red-team spec review of the tracker is waived, on the owner's words.",
                   "data_use": f"Two paper uses of the stored bars, recorded as {GRANT}."},
               "claude_notes_not_owner_words": {
                   "time_exit_after_the_first_week": "The table says 'Friday 12-11 close'. The sample runs past that week, so the rule is "
                                                     "frozen as the close of the last session of the entry's calendar week.",
                   "sample_window": "The trial judges the lists ranked by the interim rule (INTERIM_20D_WARMUP), the rule in force this "
                                    "week. The full rule ranks from the list for 2027-02-04; those lists are tracked apart and are not "
                                    "in the sample. If fewer than 100 clear-name entries exist by the list for 2027-02-03, the sample "
                                    "is what exists, with a floor of 60 closed entries and 6 entry weeks.",
                   "both_levels": "Frozen as R = the lower of -1 and the priced result, for any entry session whose low is at or below "
                                  "the prior low, whether the stock opened above the prior high or broke it later.",
                   "decision_rule": "The owner's words name the sample and the measures. The test (one-sided, whole entry weeks "
                                    "flipped, alpha 0.10, against zero and against the pool) and the labels are Claude's, fixed in "
                                    "the spec before any 2026-12-07 bar was stored.",
                   "timely_lists": "A list counts only if it was recorded before its session's bars could be in the store (before "
                                   "18:00 ET on that session, with no bar of it on disk). Monday's list was generated at "
                                   "2026-12-07T06:07:15Z, before the open, and is imported at registration.",
                   "proposal_check": "scripts/research/check_proposal.py returns NEEDS_WORK on one flag: no validation sample. The "
                                     "owner approved one forward sample; the best label is development-level.",
                   "prior": "The nearest closed studies are negative (docs/research/DEAD_ENDS.md: the five-year daily pattern "
                            "study, H1-H6 daily trend and pullback, sector relative strength). The owner was told before approving."},
               "broker_execution_enabled": False, "tradingview_automation": "not used; STOP_TRADINGVIEW_AUTOMATION stands"}
    return {"event_id": _h({"event": "research_decision", "name": DECISIONS}), "event_type": "research_decision", "name": DECISIONS,
            "strategy_id": STUDY, "sleeve": "A", "status": "OWNER_DECIDED",
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "payload": payload, "payload_sha256": _h(payload),
            "source": "scripts/cyborg/paper_records.py", "broker_execution_enabled": False}


def grant_event(cfg: dict) -> dict:
    first = paper_tracker.load()["lists"]["first_session"]
    payload = {"authorization": cfg["data"]["collection_authorization"], "granted_on": DECIDED_ON, "sleeve": "A",
               "uses": {
                   "paper_tracker": {
                       "owner_statement": "The paper tracker may read the CYBORG bars from 2026-12-07 to score the watchlist.",
                       "from_session": first,
                       "granted_use": f"The registered forward paper trial {paper_tracker.TRIAL} reads the stored daily bars from "
                                      f"{first} on, to score the lists recorded before each session. Building a list is screening and "
                                      "needs no grant."},
                   "paper_exit_comparison": {
                       "owner_statement": "The paper exit comparison may read the bars of my paper trades' underlyings.",
                       "granted_use": "The baseline leg of the manual-versus-1.5 x ATR exit comparison for trades in the paper journal: "
                                      "settling each closed paper trade from the stored bars of its underlying. A personal discipline "
                                      "metric, not evidence; no trial is registered for it."}},
               "changes": "The owner's term of 2026-12-05 ('strictly for CYBORG screening, never as research evidence') and "
                          "research_use NOT_GRANTED on the exposure record stay in force for everything except these two uses and the "
                          f"live baseline grant ({data.TRIAL_USE_RECORD}).",
               "not_granted": "Any other research use. Nothing stored may be used to discover, tune, select or judge a rule outside the "
                              "registered tracker, and no bar before 2026-12-07 may be used to score a list."}
    return {"event_id": _h({"event": "research_decision", "name": GRANT}), "event_type": "research_decision", "name": GRANT,
            "strategy_id": STUDY, "sleeve": "A", "status": "OWNER_GRANTED_PAPER_USE",
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "payload": payload, "payload_sha256": _h(payload),
            "source": "scripts/cyborg/paper_records.py", "broker_execution_enabled": False}


def main(argv: list[str] | None = None) -> int:
    from src.research import experiment_registry as registry
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    cfg = rules.load()
    events = [decisions_event(), grant_event(cfg)]
    if not a.apply:
        print(json.dumps(events, indent=1, ensure_ascii=False))
        print("DRY RUN: nothing written. Use --apply.")
        return 0
    rows = registry.read_registry()
    for event in events:
        held = [r for r in rows if r.get("name") == event["name"]]
        if held and held[0]["payload"].get("owner_statement", held[0]["payload"].get("uses")) != event["payload"].get("owner_statement", event["payload"].get("uses")):
            raise SystemExit(f"{event['name']} exists with other words; it is kept as recorded")
        if not held and not registry.append_event(event):
            raise SystemExit(f"{event['name']} was not written")
        print(event["name"], "already recorded" if held else "recorded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
