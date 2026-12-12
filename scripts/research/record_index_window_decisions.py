"""Record two index-window decisions of 2026-12-03 in the registry (append-only).

    .venv/bin/python scripts/research/record_index_window_decisions.py      # dry run: prints the exact events, writes nothing
    .venv/bin/python scripts/research/record_index_window_decisions.py --apply --owner-approval "2026-12-03: '<the owner's words>'"

Events (research_decision):
  1. INDEX-2026H1-NASDAQ100-DAILY-EXPOSURE-1: the owner asked "record a Nasdaq-100 daily exposure". It supplements
     INDEX-2026H1-DAILY-EXPOSURE-1 (row 2330), whose consequence names only the S&P 500 and Russell 2000.
  2. INDEX-FAMILY-DOW-SEALED-1: the owner said "seal the Dow with the index family"; the guard change maps
     protected.DOW_COMPLEX to the index family.
Before building, every fact the events cite is checked against the registry, the guard and the pinned stage-2 lots file.
Only the root, date and level-presence columns of that file are read; no price level is printed or stored. Nothing
is released, rerun, regenerated or deleted.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest.gold import registry_events as EV  # noqa: E402
from src.data_acquisition import protected  # noqa: E402
from src.research import experiment_registry as REG  # noqa: E402

SOURCE = "scripts/research/record_index_window_decisions.py"
NDX_NAME = "INDEX-2026H1-NASDAQ100-DAILY-EXPOSURE-1"
DOW_NAME = "INDEX-FAMILY-DOW-SEALED-1"
LOTS = "reports/research/owner_fills_audit_v1/stage2_lots.csv"
LOTS_SHA = "e11ae5e9b65cb4e980470d4cc05e981b2c148fed8b819952a15b64158d05f2cc"   # pinned by the 2026-12-03 review
ACQUIRE = "scripts/research/pre_earn_drift_acquire.py"
DOW = ("YM", "MYM", "DJI", "DJIA", "DIA", "UDOW", "DDM", "DOG", "DXD", "SDOW", "DJX", "DJXW")
SEALED = ("2026-01-03", "2026-06-30")
CITED = {  # registry row -> (event name, event id prefix or None)
    2161: ("QQQ-2026-PATTERN-EXPLORATION-RELEASE-1", None),
    2315: ("PRE-EARN-DRIFT-v1-OWNER-APPROVAL", "7847c33eceda"),
    2329: ("INTEGRITY-LIMITED-PRE-EARN-OWNER-FILLS-STAGE2-1", None),
    2330: ("INDEX-2026H1-DAILY-EXPOSURE-1", "34db2cafcd79"),
}


def sha(rel: str) -> str:
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


def stage2_facts() -> dict:
    """TQQQ lots and dates with an underlying level inside the sealed window, and any Dow root. No values are kept."""
    if sha(LOTS) != LOTS_SHA:
        raise SystemExit(f"REFUSED: {LOTS} changed since the review")
    inside = lambda d: SEALED[0] <= (d or "")[:10] <= SEALED[1]                       # noqa: E731
    lots, dates, roots = 0, set(), set()
    with (ROOT / LOTS).open(newline="") as handle:
        for row in csv.DictReader(handle):
            roots.add(row["root"])
            if row["root"] != "TQQQ":
                continue
            hit = False
            for day, level in ((row["entry_date"], row["s_entry"]), (row["exit_date"], row["s_exit"])):
                if (level or "").strip() and inside(day):
                    dates.add(day[:10])
                    hit = True
            lots += hit
    return {"tqqq_lots": lots, "tqqq_dates": len(dates), "dow_roots": sorted(roots & set(DOW))}


def verify(rows: list[dict]) -> dict:
    for n, (name, prefix) in CITED.items():
        r = rows[n - 1]
        if r.get("name") != name or (prefix and not r["event_id"].startswith(prefix)):
            raise SystemExit(f"REFUSED: registry row {n} is not {name}")
    if tuple(protected.DOW_COMPLEX) != DOW or {protected.family(s) for s in DOW} != {"index"}:
        raise SystemExit("REFUSED: protected.DOW_COMPLEX does not map exactly these symbols to the index family")
    if {protected.family(s) for s in ("DD", "DOW", "NDOW")} != {"context"}:
        raise SystemExit("REFUSED: a namesake (DD, DOW, NDOW) is not context")
    src = (ROOT / ACQUIRE).read_text()
    if "/v2/aggs/grouped/locale/us/market/stocks/" not in src or "write_gz(path, payload)" not in src:
        raise SystemExit(f"REFUSED: {ACQUIRE} no longer saves the whole grouped-daily response")
    facts = stage2_facts()
    if (facts["tqqq_lots"], facts["tqqq_dates"], facts["dow_roots"]) != (5, 7, []):
        raise SystemExit(f"REFUSED: stage-2 facts differ from the draft: {facts}")
    dow_rx = re.compile(r"(?<![A-Za-z0-9_])(" + "|".join(sorted(DOW, key=len, reverse=True)) + r")(?![A-Za-z0-9_])")
    named = [r.get("name") or r.get("strategy_id") for r in rows if dow_rx.search(json.dumps(r, default=str))]
    return {"registry_rows": len(rows), "rows_naming_a_dow_symbol": named}


def build(rows: list[dict], approval: str) -> list[dict]:
    scan = verify(rows)
    acquire_sha = sha(ACQUIRE)
    ndx = {"name": NDX_NAME, "source": SOURCE, "payload": {
        "instrument": "Nasdaq-100 (QQQ, NQ/MNQ, trackers) - daily", "window": list(SEALED),
        "supplements": "INDEX-2026H1-DAILY-EXPOSURE-1 (row 2330, event 34db2cafcd79), whose consequence names only the "
                       "S&P 500 and Russell 2000.",
        "exposures": [
            f"D1 (owner 2026-12-02, row 2315): the PRE-EARN-DRIFT v1 acquisition saved each session's whole Massive "
            f"grouped-daily response ({ACQUIRE}, massive_grouped; sha256 {acquire_sha[:12]}), so the saved files hold a daily "
            "bar for every exchange-listed US ticker that traded on 2026-01-03..06-30, including QQQ, its trackers and the "
            "Nasdaq-100 members. "
            "The 1a loader kept common stocks only. The Nasdaq-100's 2026-H1 daily path can be rebuilt from the saved files.",
            "1c stage 2 (2026-12-03): TQQQ (3x Nasdaq-100) daily levels were read for 5 lots on 7 sealed dates and written to "
            "stage2_lots.csv; review agents saw them (rows 2329, 2330).",
            "QQQ-2026-PATTERN-EXPLORATION-RELEASE-1 (owner 2026-11-27, row 2161): QQQ bars 2026-01-03..11-26 were released "
            "for pattern and indicator exploration and read by the studies run under that release.",
        ],
        "consequence": "2026-01-03..06-30 is not clean for any daily-horizon Nasdaq-100 rule (QQQ, NQ, MNQ, trackers). "
                       "Intraday Nasdaq-100 validation on those dates must disclose these exposures. Nothing is released: the "
                       "guard refuses exactly as before. MNQ-C1 forward is unaffected.",
        "follow_up": "protected.EXPOSURES gains this record, so windows(), the catalog, the proposal checker and the "
                     "operator's side file show it.",
        "owner_request": "2026-12-03: 'record a Nasdaq-100 daily exposure'",
        "owner_approval": approval}}
    dow = {"name": DOW_NAME, "source": SOURCE, "payload": {
        "instrument": "Dow Jones Industrial Average (YM, MYM, DIA, trackers, DJX)",
        "ruling": "The Dow joins the index family. Its symbols take the index windows: 2022-11-01..2023-10-31, "
                  "2023-11-01..2024-10-31, 2026-01-03..06-30, and 2026-07-01 onward.",
        "symbols": list(DOW),
        "stays_context": "DD (DuPont) and DOW (Dow Inc.), which are unrelated common stocks; NDOW, an unrelated ETF (the "
                         "E-nano Dow future shares the code; CME announced its listing for 2026-08-24, inside 2026-H2, which "
                         "every family protects); dividend-weighted DJD, equal-weight EDOW, half-overwritten DYLG, DOGG, and the Dow "
                         "Jones sector, internet, REIT and global funds.",
        "ticker_check": "Massive reference-ticker snapshots 2024-12-09..2026-06-01, metadata only: YM, MYM, DJI, DJX and "
                        "DJXW are not listed stock tickers. DJIA is Global X's Dow 30 covered-call ETF, which holds the 30 "
                        "members, and is sealed with the index.",
        "reason": "The Dow's bars on an index-window date carry the same market-wide information as the other index products. "
                  "Three documents already treated YM as sealed: the TREND-PORTFOLIO v1 validation predeclaration "
                  "(2026-12-01), the CARRY-PORTFOLIO v1 data check (2026-12-02) and the tv-connector-data skill. "
                  "configs/tradingview_research_v1.json lists YM and MYM as index futures. The guard had them as context.",
        "prior_reads": [
            f"Registry scan at recording ({scan['registry_rows']} rows): rows naming a Dow symbol: "
            f"{scan['rows_naming_a_dow_symbol'] or 'none'}.",
            "CARRY-PORTFOLIO v1 data check (unregistered, 2026-12-02): the YM 1! and 2! pages include trade date 2022-11-01, "
            "the first day of the reserved reclaim window, as the ES, NQ and RTY pages do. Only dates and the 1!/2! close "
            "equality were read (docs/research/carry_portfolio/DATA_CHECK_v1.md; owner decision D6 pending).",
            "1c stage 2: no lot has a Dow root.",
        ],
        "exposure_2026H1": "D1 (row 2315): the saved grouped-daily files hold daily bars for the 30 Dow members, DIA and "
                           "the Dow trackers on 2026-01-03..06-30, so the Dow's 2026-H1 daily path can be rebuilt. "
                           "2026-01-03..06-30 is not clean for any daily-horizon Dow rule, and intraday Dow validation on "
                           "those dates must disclose it.",
        "effect": "Fails closed: from the guard change on, reads of these symbols inside the index windows are refused. "
                  "Nothing is released. No caller in the code and no registered study passes a Dow symbol to the guard; "
                  "the market pulse and movers pages read DIA through their own fetchers, outside it. MNQ-C1 forward is "
                  "unaffected.",
        "code": {"file": "src/data_acquisition/protected.py", "constant": "DOW_COMPLEX",
                 "symbols_sha256": hashlib.sha256(",".join(DOW).encode()).hexdigest(),
                 "tests": "tests/test_protected_dow.py"},
        "owner_instruction": "2026-12-03: 'seal the Dow with the index family'",
        "owner_approval": approval}}
    return [ndx, dow]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--owner-approval")
    args = ap.parse_args(argv)
    rows = REG.read_registry()
    if not args.apply:
        events = build(rows, args.owner_approval or "<owner approval line>")
        print(json.dumps(events, indent=1, ensure_ascii=False))
        print(f"DRY RUN: {len(events)} events; nothing written")
        return 0
    if not (args.owner_approval or "").strip():
        raise SystemExit("REFUSED: --apply needs --owner-approval (the owner's words)")
    taken = sorted({r.get("name") for r in rows} & {NDX_NAME, DOW_NAME})
    if taken:
        raise SystemExit(f"REFUSED: already in the registry: {taken}; a changed record needs a new versioned name")
    for e in build(rows, args.owner_approval):
        row = EV.record("research_decision", e["name"], e["payload"], source=e["source"])
        print("recorded", e["name"], row["event_id"][:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
