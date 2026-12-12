"""ODDLOT-TENDER-v1 stage 0b: buy the session-s daily bars and apply the entry filter (owner-approved 2026-12-10).

    .venv/bin/python scripts/research/oddlot_stage0b_run.py

Approval: buy 83 ohlcv-1d bars from Databento, one per event and for session s only (quoted $0.000127, hard cap $1).
Then apply the filter (session-s close ≤ floor × 0.99) to those 83 events and to the 10 later events, which come from
the held PRE-EARN Massive snapshot (manifest sha256 c1984b38…, receipt row 2322).

Only the session-s close is read. No later price, exit or payout is read.

D1 (row 2393): 2026 events are reported only as aggregates. Nothing about them (date, price, ticker or pass flag) is
saved or printed. Per-event detail for earlier events goes to a gitignored file under data/.

Inputs: BLIND_TERMS_v2.csv (sha-checked) and the stage-0b quote file (event list, session s, dataset, ticker).
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/research"))

import requests  # noqa: E402

from c1_hist_databento import BASE, key  # noqa: E402
from src.data_acquisition.protected import assert_permitted_each  # noqa: E402

TERMS = ROOT / "docs/research/oddlot_tender_v1/BLIND_TERMS_v2.csv"
TERMS_SHA = "5129ae5f7aac18fce46da4f999388b1da5009eff33ac13d9040991e98c3bfc2f"
QUOTE = ROOT / "reports/research/oddlot_tender_v1/stage0b/DATABENTO_QUOTE.json"
SNAP = ROOT / "data/research/pre_earn_drift_v1"
SNAP_MANIFEST_SHA = "c1984b3805dd9b6052a5be9d2e85adfab0612e902813ee88029eb37f299a2981"
RAW = ROOT / "data/research/oddlot_tender_v1/databento_1d"
DETAIL = ROOT / "data/research/oddlot_tender_v1/stage0b_events_pre2026.json"
OUT = ROOT / "reports/research/oddlot_tender_v1/stage0b/STAGE0B_RESULT.json"
CAP_USD = 1.0
FILTER = 0.99
D1_FROM = date(2026, 1, 1)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def api(k: str, endpoint: str, params: dict) -> requests.Response:
    for attempt in range(6):
        try:
            r = requests.get(f"{BASE}/{endpoint}", auth=(k, ""), params=params, timeout=120)
        except requests.exceptions.RequestException:
            time.sleep(2 ** attempt)
            continue
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 ** attempt)
            continue
        return r
    raise SystemExit(f"{endpoint}: repeated failures")


def databento_close(k: str, e: dict, spent: list[float]) -> float | None:
    s = date.fromisoformat(e["session_s"])
    p = {"dataset": e["dataset"], "symbols": e["ticker"], "schema": "ohlcv-1d", "stype_in": "raw_symbol",
         "start": s.isoformat(), "end": (s + timedelta(days=1)).isoformat()}
    path = RAW / f"{e['adsh']}.csv"
    if not path.exists():
        cost = float(api(k, "metadata.get_cost", p).json())
        if sum(spent) + cost > CAP_USD:
            raise SystemExit(f"refused: the purchase would pass the ${CAP_USD} cap")
        r = api(k, "timeseries.get_range", {**p, "encoding": "csv", "pretty_px": "true", "pretty_ts": "true",
                                            "map_symbols": "true"})
        if r.status_code != 200:
            raise SystemExit(f"get_range failed for event {e['adsh']}: HTTP {r.status_code}")
        spent.append(cost)
        RAW.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.content)
    rows = list(csv.DictReader(io.StringIO(path.read_text())))
    rows = [x for x in rows if x.get("ts_event", "")[:10] == s.isoformat()]
    return float(rows[0]["close"]) if rows else None


def massive_close(e: dict, manifest: dict) -> float | None:
    rel = f"data/research/pre_earn_drift_v1/raw/grouped_daily/{e['session_s']}.json.gz"
    p = ROOT / rel
    if manifest["sha256"].get(rel) != sha(p):
        raise SystemExit("refused: a snapshot file does not match its manifest")
    for row in json.load(gzip.open(p)).get("results") or []:
        if row.get("T") == e["ticker"]:
            return float(row["c"])
    return None


def main() -> None:
    if sha(TERMS) != TERMS_SHA:
        raise SystemExit("refused: BLIND_TERMS_v2.csv changed")
    if sha(SNAP / "MANIFEST.json") != SNAP_MANIFEST_SHA:
        raise SystemExit("refused: the PRE-EARN snapshot manifest changed")
    terms = {r["adsh"]: r for r in csv.DictReader(TERMS.open())}
    events = json.loads(QUOTE.read_text())["events"]
    manifest = json.loads((SNAP / "MANIFEST.json").read_text())
    k, spent = key(), []
    detail, agg = [], Counter()
    by_year, by_type = Counter(), Counter()
    for e in events:
        s = date.fromisoformat(e["session_s"])
        assert_permitted_each([e["ticker"]], s, s)
        t = terms[e["adsh"]]
        close = databento_close(k, e, spent) if e["source"] == "databento" else massive_close(e, manifest)
        agg["events"] += 1
        if close is None:
            agg["no_bar"] += 1
            status = "NO_BAR"
        else:
            status = "PASS" if close <= float(t["floor_price"]) * FILTER else "FAIL"
            agg[status.lower()] += 1
        if status == "PASS":
            by_year["2026" if s >= D1_FROM else str(s.year)] += 1
            by_type[t["offer_type"]] += 1
            agg["pass_conditioned"] += t["financing_condition"] == "True" or t["minimum_condition"] == "True"
            agg["pass_ads"] += t["security"] == "ADS"
            agg["pass_odd_lot_date_unspecified"] += t["odd_lot_date_rule"] == "unspecified"
        if s < D1_FROM:      # D1: no per-event record of any 2026 event
            detail.append({"adsh": e["adsh"], "ticker": e["ticker"], "session_s": e["session_s"], "source": e["source"],
                           "status": status, "close_session_s": close, "floor": t["floor_price"],
                           "offer_type": t["offer_type"]})
    passes = agg["pass"]
    decision = "RUN" if passes >= 60 else ("OWNER_DECIDES" if passes >= 40 else "STARVED_FORWARD_ONLY")
    result = {
        "study": "ODDLOT-TENDER-v1", "stage": "0b", "sleeve": "A", "approval": "Owner 2026-12-10: 'Approve the ODDLOT-TENDER-v1 "
        "stage 0b Databento purchase: 83 ohlcv-1d bars ... hard cap $1; then run stage 0b, reading only the session-s close "
        "(filter: close <= floor * 0.99) ... No later price, exit or payout is read.'",
        "prices_read": "session-s close only", "filter": "close <= floor * 0.99",
        "events_in_universe": agg["events"], "bars_missing": agg["no_bar"], "pass": passes, "fail": agg["fail"],
        "pass_by_year": dict(sorted(by_year.items())), "pass_by_offer_type": dict(by_type),
        "pass_with_financing_or_minimum_condition": agg["pass_conditioned"], "pass_ads": agg["pass_ads"],
        "pass_odd_lot_date_unspecified": agg["pass_odd_lot_date_unspecified"],
        "stage0_thresholds": {">=60": "RUN", "40-59": "OWNER_DECIDES", "<40": "STARVED_FORWARD_ONLY"}, "decision": decision,
        "databento_purchase": {"bars_bought": len(spent), "quoted_cost_usd": round(sum(spent), 6), "cap_usd": CAP_USD,
                               "raw_files_sha256": {p.name: sha(p) for p in sorted(RAW.glob("*.csv"))}},
        "inputs": {"blind_terms_v2_sha256": TERMS_SHA, "pre_earn_manifest_sha256": SNAP_MANIFEST_SHA,
                   "quote_sha256": sha(QUOTE)},
        "d1": "2026 events are counted only in the aggregate (pass_by_year '2026'); no per-event record is saved.",
        "caveats": [
            "Databento ohlcv-1d covers the venue's electronic session and may include extended-hours prints, so its close "
            "is the venue's last trade, not the consolidated official close. Massive grouped-daily closes are consolidated.",
            "The universe is not yet final: the freeze review covers ADSs, conditioned offers and the coding of the "
            "odd-lot date rule.",
        ],
        "run_utc": datetime.now(timezone.utc).isoformat(),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2) + "\n")
    DETAIL.write_text(json.dumps(detail, indent=1) + "\n")
    print("STAGE0B_RESULT.json", sha(OUT))
    print(json.dumps({x: result[x] for x in ("events_in_universe", "bars_missing", "pass", "fail", "pass_by_year",
                                             "pass_by_offer_type", "pass_with_financing_or_minimum_condition", "pass_ads",
                                             "pass_odd_lot_date_unspecified", "decision")}, indent=2))
    print("databento bars bought:", len(spent), "quoted cost:", round(sum(spent), 6))


if __name__ == "__main__":
    main()
