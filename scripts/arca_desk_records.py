#!/usr/bin/env python3
"""Arca Desk v1.1: the exposure record for the desk's live cache, as one registry row (as CYBORG-LEADER-v1's row 2343).

    .venv/bin/python scripts/arca_desk_records.py            # prints the row; writes nothing
    .venv/bin/python scripts/arca_desk_records.py --apply    # appends it once (refuses a different payload under the same name)

research_decision ARCA-DESK-v1.1-LIVE-CACHE-DAILY-EXPOSURE-1: `scripts/arca_desk.py --fetch` keeps a rolling ~400-calendar-day
window of Massive end-of-day bars in data/desk/live_cache/<date>/ (gitignored): SPY and QQQ (index family), and the common
stocks of the CYBORG top 10 and the desk watchlist (context family). Those bars cover the sealed 2026-H1 index validation
window, protected 2026-H2 and the sealed M2K holdout dates inside it. The matching entries in
src/data_acquisition/protected.py (EXPOSURES: index 2026-H1, index 2026-H2, context 2026-H2) are the owner-approved edit of
2026-12-11. A record unlocks nothing: assert_permitted refuses exactly as before. No trial is registered.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as registry  # noqa: E402

NAME = "ARCA-DESK-v1.1-LIVE-CACHE-DAILY-EXPOSURE-1"
STUDY = "ARCA-DESK-5AGENT-v1"
ENTRY_IDS = ("ARCA-DESK-v1.1-INDEX-2026H1-DAILY-EXPOSURE-1", "ARCA-DESK-v1.1-INDEX-2026H2-DAILY-EXPOSURE-1",
             "ARCA-DESK-v1.1-CONTEXT-2026H2-DAILY-EXPOSURE-1")
OWNER_WORDS = {
    "v1_1_request_2026_12_11": "fetches live bars/earnings/catalysts/option quotes into `data/desk/live_cache/` ... "
                               "(a) >=250 daily OHLC bars + SPY benchmark ... fetches prior OHLC/ATR14, SPY/QQQ tone ... "
                               "Zero backtest contamination: store all live desk fetches strictly in `data/desk/live_cache/` "
                               "(gitignored). Never read from or write to `data/historical/`, never touch `protected.py`, and "
                               "never register a trial.",
    "protected_entries_2026_12_11": "Record the live-desk `SPY` 2026 bar exposure in the registry/protected.py the exact same "
                                    "way `CYBORG-LEADER-v1`'s live paper exposure is documented (noting it is strictly isolated "
                                    "live desk telemetry in `data/desk/live_cache/`).",
}


def _h(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def exposure_event() -> dict:
    payload = {
        "families": ["index", "context"],
        "instruments": {"index": ["SPY", "QQQ"],
                        "context": "common stocks of the CYBORG-LEADER-v1 top 10 and configs/desk_watchlist.json core leaders "
                                   "(2026-12-11: AMZN AVGO CHTR FTNT INSM META MOD MSFT NTSK NVDA PANW S SLS SMMT ZS)"},
        "from": "2025-11-06", "first_protected": {"index": "2026-01-03", "context": "2026-07-01"},
        "first_fetched": "2026-12-11, about 06:00-06:20 UTC (capability probe, not stored; then the first live desk run)",
        "store": "data/desk/live_cache/<date>/raw/massive_*.json (gitignored; DESK_LIVE_ONLY)",
        "source": "Massive Stocks Basic, /v2/aggs daily (end of day) and 5-minute history (09:30 bar volume only)",
        "exposed": "Daily bars of SPY and QQQ, and of the desk's common stocks, over a rolling window of about 400 calendar days "
                   "ending at the last finished session, refetched on each desk run. They cover the sealed 2026-H1 index "
                   "validation window and protected 2026-H2, including the sealed M2K holdout dates (2026-07-01..10-23). The "
                   "owner and Claude see derived values (SMA50/60/200, RS vs SPY, ATR14, pullback, gap and RVOL) in the desk "
                   "briefings, not research results.",
        "consequence": "Not clean for any later daily-horizon S&P 500, Nasdaq-100 or single-stock rule on these dates: such a "
                       "study must disclose this cache. Research use is not granted: nothing in the cache may be used to "
                       "discover, tune, select or judge a rule. Intraday index validation must still disclose it. MNQ-C1 "
                       "forward and the MGC forecast journal are frozen protocols and are unaffected. No gold-family "
                       "instrument is held; a gold-miner name in a later desk run would need its own record.",
        "sealed_holdout_dates_included": ["sealed index validation 2026-01-03..2026-06-30 (SPY, QQQ)",
                                          "M2K sealed holdout dates 2026-07-01..2026-10-23, index information (SPY, QQQ)"],
        "owner_statement": OWNER_WORDS["v1_1_request_2026_12_11"],
        "owner_statement_on_the_protected_entries": OWNER_WORDS["protected_entries_2026_12_11"],
        "owner_statement_on_sealed_dates": OWNER_WORDS["protected_entries_2026_12_11"],
        "recorded_beyond_the_owner_words": "The owner named SPY. QQQ (the v1.1 day spec's 'SPY/QQQ tone') and the common stocks "
                                           "are in the same cache, so they are recorded too: a record discloses, it unlocks nothing.",
        "protected_entries": list(ENTRY_IDS),
        "research_use": "NOT_GRANTED", "trial_registered": False,
    }
    return {"event_id": _h({"event": "research_decision", "name": NAME}), "event_type": "research_decision", "name": NAME,
            "strategy_id": STUDY, "sleeve": "A", "status": "EXPOSURE_RECORDED",
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "payload": payload,
            "payload_sha256": _h(payload), "source": "scripts/arca_desk_records.py", "broker_execution_enabled": False}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--apply", action="store_true")
    a = p.parse_args(argv)
    event = exposure_event()
    if not a.apply:
        print(json.dumps(event, indent=1, ensure_ascii=False))
        print("DRY RUN: nothing written. Use --apply.")
        return 0
    rows = registry.read_registry()
    seen = [(i + 1, r) for i, r in enumerate(rows) if r.get("name") == NAME]
    if seen:
        row_no, r = seen[0]
        if r["payload_sha256"] != event["payload_sha256"]:
            raise SystemExit(f"{NAME} exists (row {row_no}) with another payload; a change needs a new versioned record")
        print(f"{NAME} already recorded: row {row_no}, event {r['event_id'][:12]}")
        return 0
    if not registry.append_event(event):
        raise SystemExit(f"{NAME} was not written")
    rows = registry.read_registry()
    print(f"{NAME} recorded: row {len(rows)}, event {event['event_id'][:12]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
