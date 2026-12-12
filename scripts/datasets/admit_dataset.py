#!/usr/bin/env python3
"""Admit an independently validated dataset as EXPLORATORY context: a derived, normalized table with knowledge
times, an ADMISSION.json, and a `dataset_admission` registry event. The raw files are never changed.

    .venv/bin/python scripts/datasets/admit_dataset.py cftc_cot COT-GC
    .venv/bin/python scripts/datasets/admit_dataset.py us_treasury UST-PAR-NOMINAL

Refuses unless VALIDATION.json passed, and was written after every receipt it covers.

Knowledge times:
- **CFTC.** Each Tuesday "as of" week is normally published that Friday at 15:30 ET (`release_assumed_et`).
  `available_conservative_et` is the following Monday at 15:30 ET, which covers the usual one-day holiday delays.
  Weeks inside the two shutdown catch-ups (2018-12-18..2019-01-29 and 2025-09-30..2025-11-18) have no
  conservative time and are flagged, because their actual publication dates were not checked.
- **Treasury.** A date's curve is treated as known at 09:00 ET on the next weekday. Treasury's posting time is
  undocumented, and its inputs are taken at about 15:30 ET.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import sys
import xml.etree.ElementTree as ET
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.data_acquisition import core  # noqa: E402

ET_ZONE = ZoneInfo("America/New_York")
SHUTDOWNS = [(date(2018, 12, 18), date(2019, 1, 29)), (date(2025, 9, 30), date(2025, 11, 18))]
M = "{http://schemas.microsoft.com/ado/2007/08/dataservices/metadata}"


def at_et(d: date, hh: int, mm: int) -> str:
    return datetime.combine(d, time(hh, mm), tzinfo=ET_ZONE).isoformat()


def next_weekday(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def cot_tables(folder: Path) -> dict[str, list[dict]]:
    tables: dict[str, list[dict]] = {}
    for rec_path in sorted((folder / "raw").glob("*.receipt.json")):
        rec = json.loads(rec_path.read_text())
        report = "_".join(rec["key"].split("_")[1:3])
        for r in csv.DictReader(io.StringIO((folder / "raw" / f"{rec['key']}.csv").read_text())):
            as_of = date.fromisoformat(r["report_date_as_yyyy_mm_dd"][:10])
            shutdown = any(a <= as_of <= b for a, b in SHUTDOWNS)
            tables.setdefault(report, []).append({
                "as_of": as_of.isoformat(), "release_assumed_et": at_et(as_of + timedelta(days=3), 15, 30),
                "available_conservative_et": None if shutdown else at_et(as_of + timedelta(days=6), 15, 30),
                "knowledge_flag": "SHUTDOWN_CATCHUP_RELEASE_UNVERIFIED" if shutdown else "",
                "snapshot_retrieved_at": rec["retrieved_at"], **{k: v for k, v in r.items()}})
    return {k: sorted(v, key=lambda x: x["as_of"]) for k, v in tables.items()}


def treasury_table(folder: Path) -> list[dict]:
    rows = []
    for rec_path in sorted((folder / "raw").glob("*.receipt.json")):
        rec = json.loads(rec_path.read_text())
        root = ET.fromstring((folder / "raw" / f"{rec['key']}.xml").read_bytes())
        for props in root.iter(f"{M}properties"):
            row = {c.tag.split("}", 1)[1]: (c.text or "").strip() for c in props}
            d = date.fromisoformat(row["NEW_DATE"][:10])
            rates = {k: row[k] for k in sorted(row) if k.startswith(("BC_", "TC_")) and k != "BC_30YEARDISPLAY"}
            rows.append({"date": d.isoformat(), "available_conservative_et": at_et(next_weekday(d), 9, 0),
                         "snapshot_retrieved_at": rec["retrieved_at"], **rates})
    return sorted(rows, key=lambda x: x["date"])


CAPABILITIES = {
    "cftc_cot": {"ohlc": False, "exchange_volume": False, "exchange_trades": False, "quotes": False, "depth": False,
                 "kind": "weekly positions (context)"},
    "us_treasury": {"ohlc": False, "exchange_volume": False, "exchange_trades": False, "quotes": False, "depth": False,
                    "kind": "daily model par yields (context)"},
    "massive_fx": {"ohlc": True, "exchange_volume": False, "exchange_trades": False, "quotes": False, "depth": False,
                   "kind": "1-minute indicative bars built from quoted bid/ask (basis undocumented); v and n count quotes"},
}


def fx_table(folder: Path) -> list[dict]:
    rows = []
    for rec_path in sorted((folder / "raw").glob("*.receipt.json")):
        rec = json.loads(rec_path.read_text())
        session = rec["key"].split("_", 1)[1]
        for r in json.loads((folder / "raw" / f"{rec['key']}.json").read_text()).get("results") or []:
            close_ms = r["t"] + 60_000
            rows.append({"session": session, "ts_ms": r["t"],
                         "et_wall": datetime.fromtimestamp(r["t"] / 1000, ET_ZONE).isoformat(),
                         "open": repr(r["o"]), "high": repr(r["h"]), "low": repr(r["l"]), "close": repr(r["c"]),
                         "vw": repr(r.get("vw")), "quote_count_v": r.get("v"), "quote_count_n": r.get("n"),
                         "known_in_replay_at_ms": close_ms, "snapshot_retrieved_at": rec["retrieved_at"]})
    return sorted(rows, key=lambda x: x["ts_ms"])


def gz_csv_bytes(rows: list[dict]) -> bytes:
    cols = list(dict.fromkeys(k for r in rows for k in r))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return gzip.compress(buf.getvalue().encode(), mtime=0)              # mtime 0: identical bytes on every rebuild


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def write_gz_csv(path: Path, rows: list[dict]) -> str:
    data = gz_csv_bytes(rows)
    write_atomic(path, data)
    return hashlib.sha256(data).hexdigest()


def refuse_superseded_version(folder: Path, admission_id: str) -> None:
    """Before anything is written: an id already registered may only be re-run while it is the current admission.
    Re-admitting an older version would overwrite the derived table and ADMISSION.json, then fail at the registry."""
    from src.backtest.gold.registry_events import find
    current = json.loads((folder / "ADMISSION.json").read_text())["id"] if (folder / "ADMISSION.json").exists() else None
    if find("dataset_admission", admission_id) and current != admission_id:
        raise SystemExit(f"refused: {admission_id} is already registered and the current admission is {current}; "
                         "pass the next version number (admit_dataset.py ADAPTER INSTRUMENT VERSION)")


def main() -> int:
    adapter_name, instrument = sys.argv[1], sys.argv[2]
    version = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    folder = core.DATA_ROOT / adapter_name / instrument
    core.assert_not_quarantined(folder)
    val = json.loads((folder / "VALIDATION.json").read_text()) if (folder / "VALIDATION.json").exists() else {}
    receipts = [json.loads(p.read_text()) for p in (folder / "raw").glob("*.receipt.json")]
    if not val.get("ok"):
        raise SystemExit("refused: no passing VALIDATION.json (run scripts/datasets/verify_dataset.py first)")
    if max(r["retrieved_at"] for r in receipts) > val["validated_at"]:
        raise SystemExit("refused: files were acquired after the last validation; validate again")
    refuse_superseded_version(folder, f"DATA-{adapter_name.upper()}-{instrument}-v{version}")
    derived, pending = {}, {}                  # built in memory; written only after the registry accepts the admission

    def stage(name: str, rows: list[dict], first: str, last: str) -> None:
        pending[name] = gz_csv_bytes(rows)
        derived[name] = (hashlib.sha256(pending[name]).hexdigest(), len(rows), first, last)
    if adapter_name == "cftc_cot":
        for report, rows in cot_tables(folder).items():
            stage(f"derived/{report}.csv.gz", rows, rows[0]["as_of"], rows[-1]["as_of"])
        granularity, provider = "weekly (Tuesday as-of)", "CFTC Commitments of Traders"
        limits = ("Positions, not prices. Corrections overwrite earlier data (no vintages): this snapshot is dated by its "
                  "receipts. Pre-2009 disaggregated and pre-2010 TFF history was backfilled, so it was not public at the time")
    elif adapter_name == "massive_fx":
        rows = fx_table(folder)
        stage(f"derived/{instrument}_1m.csv.gz", rows, rows[0]["session"], rows[-1]["session"])
        granularity, provider = "1 minute (indicative, quote-based)", "Massive Currencies (C:XAUUSD)"
        limits = ("Spot, not futures: never substitute for GC or MGC. Prices come from quotes with an undocumented "
                  "bid/ask basis: no spread, no depth, no exchange volume. v and n count quotes. The provider never "
                  "sends an 18:00 ET bar, so a full session is 1,379 of 1,380 minutes. Prices keep the provider's float "
                  "representation (e.g. 2644.3999999999996) unchanged. On Currencies Basic, bars were end-of-day data: "
                  "a replay may treat a bar as known at its close, but real-time availability at the time is not "
                  "claimed. Sessions are those of the registered plans (DATA-MASSIVE_FX-XAUUSD-*-PLAN-v*); days the "
                  "provider returned empty are kept as empty receipts and contribute no rows")
    else:
        rows = treasury_table(folder)
        stage(f"derived/{instrument}.csv.gz", rows, rows[0]["date"], rows[-1]["date"])
        granularity, provider = "daily (business days)", "US Treasury daily par yield curve"
        limits = ("Par yields from Treasury's curve model (method changed to monotone convex on 2021-12-06; no "
                  "restatement). No 30-year rate 2002-02-18..2006-02-09")
    raw_digest = hashlib.sha256("".join(sorted(r["sha256"] for r in receipts)).encode()).hexdigest()
    first, last = min(v[2] for v in derived.values()), max(v[3] for v in derived.values())
    admission = {"id": f"DATA-{adapter_name.upper()}-{instrument}-v{version}", "instrument": instrument, "provider": provider,
                 "granularity": granularity, "start": first, "end": last, "role": "EXPLORATORY_SPOT_INDICATIVE" if adapter_name == "massive_fx" else "EXPLORATORY_CONTEXT",
                 "path": str(folder.relative_to(ROOT) if folder.is_relative_to(ROOT) else folder), "raw_files": len(receipts), "raw_receipts_digest": raw_digest,
                 "derived": {k: {"sha256": v[0], "rows": v[1], "first": v[2], "last": v[3]} for k, v in derived.items()},
                 "validation": {"file": "VALIDATION.json", "validated_at": val["validated_at"], "problem_count": val["problem_count"]},
                 "licence": ("Massive Market Data Terms (2026-11-03): personal, non-business use; no redistribution"
                             if adapter_name == "massive_fx" else "US government work (public domain); see the adapter's TERMS"),
                 "limitations": limits, "capabilities": CAPABILITIES[adapter_name],
                 "execution_quality": ("indicative spot bars: replay and exploratory study only; not for execution, "
                                       "spread, depth or volume-based backtests" if adapter_name == "massive_fx"
                                       else "context only: not tradable prices, not for execution backtests"),
                 "admitted_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    # The registry first: a changed payload under a registered id (a re-validation, new rows) is refused here,
    # before any derived table or ADMISSION.json is touched. A re-run with identical content is accepted unchanged.
    from src.backtest.gold.registry_events import record
    try:
        record("dataset_admission", admission["id"], {k: v for k, v in admission.items() if k != "admitted_at"},
               source="scripts/datasets/admit_dataset.py")
    except RuntimeError as exc:
        raise SystemExit(f"refused: {exc}; nothing was written") from None
    for name, data in pending.items():
        write_atomic(folder / name, data)
    if (folder / "ADMISSION.json").exists():                     # the earlier version stays on disk beside the registry
        old = json.loads((folder / "ADMISSION.json").read_text())
        if old["id"] != admission["id"]:
            write_atomic(folder / f"ADMISSION_{old['id'].rsplit('-', 1)[1]}.json", (json.dumps(old, indent=1) + "\n").encode())
        elif old.get("admitted_at"):
            admission["admitted_at"] = old["admitted_at"]        # a re-run keeps the original admission time
    write_atomic(folder / "ADMISSION.json", (json.dumps(admission, indent=1) + "\n").encode())
    print(json.dumps({k: admission[k] for k in ("id", "start", "end", "raw_files")} |
                     {"derived": {k: v["rows"] for k, v in admission["derived"].items()}}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
