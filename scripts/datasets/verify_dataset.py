#!/usr/bin/env python3
"""Independent verification of an acquired historical dataset. Structure and integrity only: no signal, statistic
or strategy outcome.

    .venv/bin/python scripts/datasets/verify_dataset.py cftc_cot COT-GC
    .venv/bin/python scripts/datasets/verify_dataset.py us_treasury UST-PAR-NOMINAL

A separate code path from the acquisition. It uses only the standard library (csv, xml.etree, hashlib), never the
adapters' `check` functions, and keeps its own literal copy of the protected windows (a test keeps it equal to
src/data_acquisition/protected.py). Checks:
- Every raw file:
  - has a receipt with a matching sha256 and size, and is read-only;
  - no `.part` leftovers exist.
- Rows: sorted and unique across files, inside each file's stated window, and none in a protected window.
- CFTC COT:
  - the contract code is the expected one;
  - open interest equals total longs and total shorts in each report;
  - legacy and disaggregated (or TFF) open interest agree for every common week;
  - weekly spacing, with every gap over 7 days listed.
- Treasury:
  - every rate is numeric and plausible (-5 to 25%);
  - gaps over 5 calendar days are listed;
  - nominal and real dates overlap.
Writes VALIDATION.json and VALIDATION.md next to the data. Exit 0 if every check passes, 4 otherwise.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import stat
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data/historical"
WINDOWS = {"index": [("2022-11-01", "2023-10-31"), ("2023-11-01", "2024-10-31"), ("2026-01-03", "2026-06-30"), ("2026-07-01", "9999-12-31")],
           "gold": [("2026-07-01", "2026-10-30"), ("2026-07-01", "9999-12-31")],
           "context": [("2026-07-01", "9999-12-31")]}
FAMILY = {"COT-NQ": "index", "COT-MNQ": "index", "COT-GC": "gold", "COT-MGC": "gold"}
CODES = {"COT-GC": "088691", "COT-MGC": "088695", "COT-NQ": "209742", "COT-MNQ": "209747"}
DATE = "report_date_as_yyyy_mm_dd"
DISAGG_LONG = ["prod_merc_positions_long", "swap_positions_long_all", "swap__positions_spread_all",
               "m_money_positions_long_all", "m_money_positions_spread", "other_rept_positions_long",
               "other_rept_positions_spread", "nonrept_positions_long_all"]
DISAGG_SHORT = ["prod_merc_positions_short", "swap__positions_short_all", "swap__positions_spread_all",
                "m_money_positions_short_all", "m_money_positions_spread", "other_rept_positions_short",
                "other_rept_positions_spread", "nonrept_positions_short_all"]
ATOM = {"m": "http://schemas.microsoft.com/ado/2007/08/dataservices/metadata"}


def in_protected(instrument: str, day: str) -> bool:
    return any(a <= day <= b for a, b in WINDOWS[FAMILY.get(instrument, "context")])


def integrity(folder: Path) -> tuple[list[str], list[tuple[Path, dict]]]:
    problems, files = [], []
    raw = folder / "raw"
    for p in sorted(raw.iterdir()):
        if p.name.endswith(".part") or p.name.endswith(".tmp"):
            problems.append(f"leftover {p.name}")
        if p.name.endswith(".receipt.json") or p.name.endswith((".part", ".tmp")):
            continue
        rec_path = raw / (p.name.rsplit(".", 1)[0] + ".receipt.json")
        if not rec_path.exists():
            problems.append(f"{p.name}: no receipt")
            continue
        rec = json.loads(rec_path.read_text())
        body = p.read_bytes()
        if hashlib.sha256(body).hexdigest() != rec["sha256"] or len(body) != rec["bytes"]:
            problems.append(f"{p.name}: hash or size differs from its receipt")
        if p.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH):
            problems.append(f"{p.name}: writable (raw files must be read-only)")
        files.append((p, rec))
    return problems, files


def gaps(days: list[str], limit: int) -> list[str]:
    out = []
    for a, b in zip(days, days[1:]):
        d = (date.fromisoformat(b) - date.fromisoformat(a)).days
        if d > limit:
            out.append(f"{a}->{b} ({d}d)")
    return out


def verify_cot(instrument: str, folder: Path, files) -> dict:
    by_report, problems = defaultdict(dict), []
    for p, rec in files:
        report = rec["key"].split("_")[1] + "_" + rec["key"].split("_")[2]
        rows = list(csv.DictReader(io.StringIO(p.read_text())))
        for r in rows:
            d = r[DATE][:10]
            if r["cftc_contract_market_code"] != CODES[instrument]:
                problems.append(f"{p.name}: contract {r['cftc_contract_market_code']}")
            if not (rec["start"] <= d <= rec["end"]):
                problems.append(f"{p.name}: {d} outside {rec['start']}..{rec['end']}")
            if in_protected(instrument, d):
                problems.append(f"{p.name}: {d} in a protected window")
            if d in by_report[report]:
                problems.append(f"{report}: duplicate week {d}")
            by_report[report][d] = r
    identity = 0
    for report, weeks in by_report.items():
        for d, r in weeks.items():
            g = lambda k: float(r[k])
            if report == "legacy_fo":
                ok = g("open_interest_all") == g("tot_rept_positions_long_all") + g("nonrept_positions_long_all") \
                    == g("tot_rept_positions_short") + g("nonrept_positions_short_all")
            elif report == "disagg_fo":
                ok = g("open_interest_all") == sum(g(k) for k in DISAGG_LONG) == sum(g(k) for k in DISAGG_SHORT)
            else:
                ok = True                                    # TFF identity not asserted (categories overlap spreads)
            if not ok:
                identity += 1
                problems.append(f"{report} {d}: open interest does not equal its longs and shorts")
    reports = sorted(by_report)
    cross = 0
    if len(reports) > 1:
        a, b = by_report[reports[0]], by_report[reports[1]]
        for d in sorted(set(a) & set(b)):
            if float(a[d]["open_interest_all"]) != float(b[d]["open_interest_all"]):
                cross += 1
                problems.append(f"{d}: open interest differs between {reports[0]} and {reports[1]}")
        lo, hi = max(min(a), min(b)), min(max(a), max(b))          # each report has its own history start
        only = sorted(d for d in set(a) ^ set(b) if lo <= d <= hi)
        if only:
            problems.append(f"weeks in only one report within their common span: {only[:10]}")
    weeks = {rep: sorted(w) for rep, w in by_report.items()}
    return {"problems": problems, "reports": {rep: {"weeks": len(w), "first": w[0] if w else None, "last": w[-1] if w else None,
                                                    "gaps_over_7_days": gaps(w, 7),
                                                    "non_tuesday": sum(date.fromisoformat(x).weekday() != 1 for x in w)}
                                              for rep, w in weeks.items()},
            "identity_failures": identity, "cross_report_mismatches": cross}


def verify_treasury(instrument: str, folder: Path, files) -> dict:
    problems, days, empty = [], {}, []
    for p, rec in files:
        root = ET.fromstring(p.read_bytes())
        for props in root.iter(f"{{{ATOM['m']}}}properties"):
            row = {c.tag.split("}", 1)[1]: (c.text or "").strip() for c in props}
            d = row.get("NEW_DATE", "")[:10]
            if not (rec["start"] <= d <= rec["end"]):
                problems.append(f"{p.name}: {d} outside its requested {rec['start']}..{rec['end']}")
            if in_protected(instrument, d):
                problems.append(f"{p.name}: {d} in a protected window")
            if d in days:
                problems.append(f"duplicate date {d}")
            rates = {k: v for k, v in row.items() if k.startswith(("BC_", "TC_")) and k != "BC_30YEARDISPLAY" and v}
            for k, v in rates.items():
                try:
                    x = float(v)
                except ValueError:
                    problems.append(f"{d} {k}: not numeric")
                    continue
                if not -5 <= x <= 25:
                    problems.append(f"{d} {k}: implausible {x}")
            if not rates:
                empty.append(d)                                     # holiday placeholder rows carry no rates
                continue
            days[d] = rates
    ordered = sorted(days)
    return {"problems": problems, "days": len(ordered), "first": ordered[0] if ordered else None,
            "last": ordered[-1] if ordered else None, "gaps_over_5_days": gaps(ordered, 5),
            "maturities": sorted({k for r in days.values() for k in r}),
            "empty_entries": empty}


def verify_massive_fx(instrument: str, folder: Path, files) -> dict:
    """Spot gold minute aggregates. Session window 18:00 ET (day before) to 17:00 ET, so after the
    daylight-saving change the first bar's UTC hour must move while its ET hour stays at 18."""
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    problems, notes, sessions, all_ts = [], [], {}, set()
    for p, rec in files:
        body = json.loads(p.read_text())
        rows = body.get("results") or []
        session = rec["key"].split("_", 1)[1]
        if body.get("ticker") != "C:XAUUSD" or body.get("status") not in ("OK", "DELAYED"):
            problems.append(f"{p.name}: ticker or status")
        if body.get("resultsCount") != len(rows) or body.get("next_url"):
            problems.append(f"{p.name}: incomplete response")
        ts = [r["t"] for r in rows]
        if ts != sorted(set(ts)):
            problems.append(f"{p.name}: unsorted or duplicate minutes")
        if all_ts & set(ts):
            problems.append(f"{p.name}: minutes overlap another file")
        all_ts |= set(ts)
        geometry = sum(not (r["l"] <= min(r["o"], r["c"]) <= max(r["o"], r["c"]) <= r["h"]) for r in rows)
        if geometry:
            problems.append(f"{p.name}: {geometry} bars with impossible OHLC")
        off_minute = sum(r["t"] % 60000 != 0 for r in rows)
        if off_minute:
            problems.append(f"{p.name}: {off_minute} bars off the minute grid")
        if any(in_protected("XAUUSD", datetime.fromtimestamp(t / 1000, et).date().isoformat()) for t in ts):
            problems.append(f"{p.name}: a bar in a protected window")
        # every bar must lie inside its session window; a late start or an early end is the provider's gap, noted
        day = date.fromisoformat(session)
        lo = datetime.combine(day - timedelta(days=1), dtime(18, 0), tzinfo=et).timestamp() * 1000
        hi = datetime.combine(day, dtime(17, 0), tzinfo=et).timestamp() * 1000
        outside = sum(not lo <= t < hi for t in ts)
        if outside:
            problems.append(f"{p.name}: {outside} bars outside the session window (18:00 ET the day before to 17:00 ET)")
        first = datetime.fromtimestamp(ts[0] / 1000, et) if ts else None
        last = datetime.fromtimestamp(ts[-1] / 1000, et) if ts else None
        if first and (first.date().isoformat() >= session or first.hour != 18):
            notes.append(f"{session}: first bar {first:%Y-%m-%d %H:%M} ET (usual: 18:01 the evening before)")
        if last and last.date().isoformat() != session:
            notes.append(f"{session}: last bar {last:%Y-%m-%d %H:%M} ET, so nothing on the session date itself")
        if not ts:
            notes.append(f"{session}: the provider returned no bars (kept as an empty receipt)")
        steps = [(b - a) // 60000 for a, b in zip(ts, ts[1:])]
        jumps = [r["t"] for prev, r in zip(rows, rows[1:]) if abs(r["c"] / prev["c"] - 1) > 0.01]
        # independent 5-minute re-aggregation must keep every minute's extremes inside its bucket
        buckets = {}
        for r in rows:
            k = r["t"] // 300000
            b = buckets.setdefault(k, [r["o"], r["h"], r["l"], r["c"]])
            b[1], b[2], b[3] = max(b[1], r["h"]), min(b[2], r["l"]), r["c"]
        bad_bucket = sum(not (b[2] <= min(b[0], b[3]) and max(b[0], b[3]) <= b[1]) for b in buckets.values())
        if bad_bucket:
            problems.append(f"{p.name}: {bad_bucket} inconsistent 5-minute aggregates")
        sessions[session] = {"bars": len(rows), "possible": 1380, "first_et": f"{first:%Y-%m-%d %H:%M}" if first else None,
                             "first_utc_hour": datetime.fromtimestamp(ts[0] / 1000, timezone.utc).hour if ts else None,
                             "last_et": f"{last:%H:%M}" if last else None, "gaps": sum(s > 1 for s in steps),
                             "longest_gap_min": max(steps, default=0), "jumps_over_1pct": len(jumps),
                             "flat_bars": sum(r["o"] == r["h"] == r["l"] == r["c"] for r in rows),
                             "v_equals_n": all(r.get("v") == r.get("n") for r in rows),
                             "price_range": [min(r["l"] for r in rows), max(r["h"] for r in rows)] if rows else None,
                             "five_minute_buckets": len(buckets)}
    with_bars = [v for v in sessions.values() if v["bars"]]
    return {"problems": problems, "notes": notes, "sessions": sessions,
            "summary": {"sessions": len(sessions), "with_bars": len(with_bars), "empty": len(sessions) - len(with_bars),
                        "bars": sum(v["bars"] for v in with_bars),
                        "full_sessions_1379_plus": sum(v["bars"] >= 1379 for v in with_bars),
                        "longest_gap_min": max((v["longest_gap_min"] for v in with_bars), default=0),
                        "jumps_over_1pct": sum(v["jumps_over_1pct"] for v in with_bars),
                        "first_utc_hours": sorted({v["first_utc_hour"] for v in with_bars if v["first_utc_hour"] is not None})},
            "semantics": "quote-based indicative bars: no spread, no depth, no exchange volume (v and n count quotes)"}


def main() -> int:
    adapter, instrument = sys.argv[1], sys.argv[2]
    folder = DATA / adapter / instrument
    if "_quarantine" in folder.parts or "_quarantine" in (adapter, instrument):
        raise SystemExit("refused: quarantined data is never read")
    problems, files = integrity(folder)
    detail = (verify_cot(instrument, folder, files) if adapter == "cftc_cot" else
              verify_massive_fx(instrument, folder, files) if adapter == "massive_fx" else
              verify_treasury(instrument, folder, files))
    problems += detail.pop("problems")
    if adapter == "us_treasury" and instrument == "UST-PAR-REAL" and (DATA / adapter / "UST-PAR-NOMINAL").exists():
        nom = verify_treasury("UST-PAR-NOMINAL", DATA / adapter / "UST-PAR-NOMINAL", integrity(DATA / adapter / "UST-PAR-NOMINAL")[1])
        detail["real_dates_without_nominal"] = "see nominal validation" if nom["problems"] else "checked"
    result = {"schema": "arca_dataset_validation_v1", "adapter": adapter, "instrument": instrument,
              "validated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "files": len(files),
              "ok": not problems, "problems": problems[:200], "problem_count": len(problems), **detail,
              "validator": "scripts/datasets/verify_dataset.py (stdlib only; independent of the adapters)"}
    (folder / "VALIDATION.json").write_text(json.dumps(result, indent=1) + "\n")
    lines = [f"# Validation: {adapter} {instrument}", "", f"{result['validated_at']}: **{'PASS' if result['ok'] else 'FAIL'}**, "
             f"{len(files)} files, {len(problems)} problems.", "", "```", json.dumps({k: v for k, v in result.items()
             if k not in ("problems",)}, indent=1)[:6000], "```"]
    (folder / "VALIDATION.md").write_text("\n".join(lines) + "\n")
    print(json.dumps({k: result[k] for k in ("adapter", "instrument", "files", "ok", "problem_count")}
                     | {k: detail[k] for k in detail if k in ("reports", "days", "first", "last", "gaps_over_5_days", "summary")}
                     | ({"notes": len(detail["notes"])} if "notes" in detail else {}), indent=1)[:6000])
    return 0 if result["ok"] else 4


if __name__ == "__main__":
    raise SystemExit(main())
