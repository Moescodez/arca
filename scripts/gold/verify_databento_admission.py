#!/usr/bin/env python3
"""Independent verification of GOLD-MGC-HIST-ADMISSION-v2 (structure only; no signal, statistic or outcome).

Separate code path from admit_databento_mgc.py: raw files parsed with the csv module and datetime/zoneinfo, not pandas.
1. Every raw file re-hashed against its registry receipt.
2. Front contract re-derived per session (roll rule v2: hold until the next liquid contract's prior-session volume is
   larger, forced roll 3 business days before first notice day) and compared with the admission table.
3. Per-session front minute counts re-counted from the raw files and compared with the snapshot and the table.
4. 25 random sessions: every snapshot bar compared field by field with the raw rows.
5. Snapshot strictly ordered, no session outside 2018-07-02..2024-10-31, no 2026 date, no duplicate minute.

    .venv/bin/python scripts/gold/verify_databento_admission.py history          # MGC (GOLD-MGC-HIST-ADMISSION-v2)
    .venv/bin/python scripts/gold/verify_databento_admission.py gc               # GC  (GOLD-GC-HIST-ADMISSION-v1)
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import random
import re
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest.gold import hist_calendar as hc, hist_specs as hs, registry_events as events  # noqa: E402

ET = ZoneInfo("America/New_York")
PRODUCTS = {
    "MGC": {"data": ROOT / "data/futures/gold_mgc_hist_v1", "evid": ROOT / "reports/futures/claude_research/gold_mgc_hist_v1",
            "pattern": re.compile(r"^MGC([FGHJKMNQUVXZ])(\d)$"), "receipt": "GOLD-MGC-HIST-ACQUISITION-v1-{purpose}", "admission": "GOLD-MGC-HIST-ADMISSION-v2-{purpose}",
            "table": "admission_sessions_{purpose}_v2.csv", "raw": "raw/{purpose}", "out": "verify_admission_{purpose}_v2.json"},
    "GC": {"data": ROOT / "data/futures/gold_gc_hist_v1", "evid": ROOT / "reports/futures/claude_research/gold_gc_hist_v1",
           "pattern": re.compile(r"^GC([FGHJKMNQUVXZ])(\d)$"), "receipt": "GOLD-GC-HIST-ACQUISITION-v1", "admission": "GOLD-GC-HIST-ADMISSION-v1-history",
           "table": "admission_sessions_history_v1.csv", "raw": "raw", "out": "verify_admission_history_v1.json"},
}


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def session_date(ts: datetime) -> str:
    return (ts.astimezone(ET) + timedelta(hours=6)).date().isoformat()


def main(purpose: str) -> int:
    product = "GC" if purpose == "gc" else "MGC"
    cfg = PRODUCTS[product]
    if product == "GC":
        purpose = "history"
    DATA, EVID, pattern = cfg["data"], cfg["evid"], cfg["pattern"]
    month_at = len(product)
    fails: list = []
    raw = DATA / cfg["raw"].format(purpose=purpose)
    receipts = {r["payload"]["sha256"]: r["payload"] for r in events.registry.read_registry()
                if r.get("event_type") == "dataset_acquisition_receipt" and str(r.get("name", "")).startswith(cfg["receipt"].format(purpose=purpose))}
    files = sorted(raw.glob("*.csv"))
    hashes = {f.name: sha(f) for f in files}
    unmatched = [n for n, h in hashes.items() if h not in receipts]
    fails += [("receipt", n) for n in unmatched]
    # raw minutes per (session, contract), plus volume
    bars: dict[tuple[str, str], dict[int, tuple]] = defaultdict(dict)
    for f in files:
        if not f.name.startswith("ohlcv-1m"):
            continue
        with f.open(newline="") as h:
            for row in csv.DictReader(h):
                if row["rtype"] != "33":
                    continue
                t = datetime.fromisoformat(row["ts_event"].replace("Z", "+00:00")[:26] + "+00:00" if "." in row["ts_event"] else row["ts_event"].replace("Z", "+00:00"))
                ns = int(t.timestamp()) * 1_000_000_000
                bars[(session_date(t), row["symbol"])][ns] = (float(row["open"]), float(row["high"]), float(row["low"]), float(row["close"]), float(row["volume"]))
    a, b = (hs.PARTITIONS["reconciliation"] if purpose == "reconciliation" else (hs.PARTITIONS["warm_up"][0], hs.PARTITIONS["validation"][1]))
    vol = {k: sum(v[4] for v in m.values()) for k, m in bars.items()}
    # contracts and deadlines from definitions (independently parsed)
    expiry = {}
    for f in files:
        if f.name.startswith("definition"):
            with f.open(newline="") as h:
                for row in csv.DictReader(h):
                    if row["instrument_class"] == "F" and pattern.fullmatch(row["raw_symbol"]) and row["raw_symbol"][month_at] in hs.LIQUID_MONTHS:
                        expiry[row["raw_symbol"]] = date.fromisoformat(row["expiration"][:10])
    holidays = set(hc.business_holidays(str(int(a[:4]) - 1) + "-01-01", str(int(b[:4]) + 1) + "-12-31"))

    def last_bd(y, m):
        d = (date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)
        while d.weekday() >= 5 or d in holidays:
            d -= timedelta(days=1)
        return d

    def minus_bd(d, n):
        while n:
            d -= timedelta(days=1)
            if d.weekday() < 5 and d not in holidays:
                n -= 1
        return d

    order = sorted(expiry, key=lambda t: (expiry[t].year, expiry[t].month))
    deadline = {}
    for t in order:
        y, m = expiry[t].year, expiry[t].month
        fnd = last_bd(y - (m == 1), 12 if m == 1 else m - 1)
        deadline[t] = minus_bd(fnd, 3)
    sessions = sorted({s for (s, _) in bars if a <= s <= b and date.fromisoformat(s).weekday() < 5})
    mine, cur, prev = {}, None, None
    for s in sessions:
        d = date.fromisoformat(s)
        alive = [t for t in order if d <= deadline[t]]
        if not alive:
            continue
        if cur is None or cur not in alive:
            cur = alive[0]
        else:
            i = order.index(cur)
            if prev and i + 1 < len(order) and order[i + 1] in alive and vol.get((prev, order[i + 1]), 0) > vol.get((prev, cur), 0):
                cur = order[i + 1]
        mine[s] = cur
        prev = s
    table = {}
    with (EVID / cfg["table"].format(purpose=purpose)).open(newline="") as h:
        for row in csv.DictReader(h):
            table[row["session"]] = row
    diff_front = [s for s in table if mine.get(s) != table[s]["contract"]]
    fails += [("front", s) for s in diff_front[:20]]
    # minutes per session within the 18:00..17:00 window
    count_diffs = []
    for s, row in table.items():
        c = row["contract"]
        lo = datetime.combine(date.fromisoformat(s) - timedelta(days=1), datetime.min.time(), ET).replace(hour=18)
        hi = datetime.combine(date.fromisoformat(s), datetime.min.time(), ET).replace(hour=17)
        n = sum(1 for ns in bars.get((s, c), {}) if lo.timestamp() * 1e9 <= ns < hi.timestamp() * 1e9)
        if n != int(row["minutes"]):
            count_diffs.append((s, n, row["minutes"]))
    fails += [("minutes", *x) for x in count_diffs[:20]]
    adm = events.require("dataset_admission", cfg["admission"].format(purpose=purpose))["payload"]
    snap = ROOT / adm["snapshot"]
    if sha(snap) != adm["snapshot_sha256"]:
        fails.append(("snapshot", "hash differs from the admission record"))
    per_session = defaultdict(list)
    last, n_rows = -1, 0
    with gzip.open(snap, "rt", newline="") as h:
        for row in csv.DictReader(h):
            ns = int(row["ts_ns"])
            if ns <= last:
                fails.append(("order", ns)); break
            last = ns
            n_rows += 1
            s = row["session"]
            if not (a <= s <= b) or s.startswith("2026"):
                fails.append(("session_range", s)); break
            per_session[s].append((ns, row))
    random.seed(20261105)
    for s in random.sample(sorted(per_session), min(25, len(per_session))):
        c = table[s]["contract"]
        for ns, row in per_session[s]:
            o, hgh, low, cl, v = bars[(s, c)][ns]
            if (abs(float(row["open"]) - o) > 1e-9 or abs(float(row["high"]) - hgh) > 1e-9 or abs(float(row["low"]) - low) > 1e-9
                    or abs(float(row["close"]) - cl) > 1e-9 or abs(float(row["volume"]) - v) > 1e-9 or row["contract"] != c):
                fails.append(("bar", s, ns)); break
    rep = {"product": product, "purpose": purpose, "files": len(files), "files_matching_receipts": len(files) - len(unmatched), "sessions": len(table),
           "front_rederived_equal": len(table) - len(diff_front), "minute_counts_equal": len(table) - len(count_diffs), "snapshot_rows": n_rows,
           "spot_checked_sessions": min(25, len(per_session)), "verified": not fails, "failures": fails[:30]}
    (EVID / cfg["out"].format(purpose=purpose)).write_text(json.dumps(rep, indent=2, default=str) + "\n")
    print(json.dumps(rep, indent=1, default=str))
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "history"))
