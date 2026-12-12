"""PRE-EARN-DRIFT v1 (Sleeve A): the outcome-blind admission pass over the verified snapshot, run before the CODE-FREEZE.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/pre_earn_drift_admission.py            # checks + report only
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/pre_earn_drift_admission.py --record   # main session only

Why (red-team B2): a data-format failure after the RUN-STARTED marker would consume the single run, so the snapshot's
format, coverage and EDGAR time reading are checked first, while a documented loader fix is still possible before the
freeze. A DataError after a passed admission still consumes the run.

Refuses before opening any data file unless: the spec matches its recorded sha256; the owner approval, the T1
registration and the acquisition registration carry that hash; exactly one acquisition-receipt manifest exists,
MANIFEST.json matches it, every raw file matches its manifest hash and none is unlisted; protected.assert_permitted
allows US stocks over the spec window; and no PRE-EARN-DRIFT-v1-CODE-FREEZE or PRE-EARN-DRIFT-v1-RUN-STARTED row
exists (the admission pass precedes the freeze).

Reads, as the red-team admission ruling permits, and reports counts only:
- grouped daily bars: the session inventory; per session the adjusted and requested_session fields and the row count;
  per row the presence and type of T, c, h, l, v and t, and whether t falls in the file's session date by the loader's
  rule (no row may fall outside; fixed 2026-12-02 before any data was seen);
- reference snapshots: their dates, CS rows on XNYS/XNAS/XASE and the share with a CIK;
- splits and dividends: row counts and field presence (report-only);
- EDGAR: files against the reference CIK list, item 2.02 counts and the acceptance-hour profile (F2, below);
- the loader: build_dataset once, keeping only pass or fail (DataError class and message) and diagnostic counts.
No price, return, ratio of prices, dollar volume, median, quantile, sigma or ATR is computed or shown, no event or
eligibility list is built, and no ticker is written to the report or printed.

F2 criteria (fixed 2026-12-02, before any data was seen): over all item 2.02 8-Ks with an acceptanceDateTime from
2023-09-01 00:00 ET to the end of the spec's last session, read as UTC and converted to America/New_York (DST-aware),
the shares of ET clock time morning [06:00, 10:00), evening [16:00, 18:00) and shifted [01:00, 06:00) + [11:00, 14:00)
must give morning + evening >= 0.60, morning >= 0.10, evening >= 0.10 and shifted <= 0.25. Eastern times labelled 'Z'
would read 4-5 hours early and land in the shifted windows.

Writes reports/research/pre_earn_drift_v1/admission_v1/ADMISSION.json (no timestamp inside, so identical inputs give an
identical file). --record appends research_decision PRE-EARN-DRIFT-v1-ADMISSION-PASSED only if every check passes. Its
event id is keyed on the spec, manifest, engine, admission-code and calendar hashes (the calendar joins D-B2's key to
match the pins the code freeze and the runner require; I39), so a re-admission after a documented loader or calendar
fix appends a new decision, and recording an unchanged admission again writes nothing.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.data_acquisition import protected  # noqa: E402
from src.research import pre_earn_drift as drift  # noqa: E402
from src.research import pre_earn_drift_gates as gates  # noqa: E402
from src.research.pre_earn_calendar import sessions  # noqa: E402

CODE_ROOT = ROOT
DOC = ROOT / "docs" / "research" / "pre_earn"
SPEC = DOC / "SPEC_PRE_EARN_DRIFT_v1.json"
SHA = DOC / "SPEC_PRE_EARN_DRIFT_v1.sha256"
DATA = ROOT / "data" / "research" / "pre_earn_drift_v1"
RAW = DATA / "raw"
MANIFEST = DATA / "MANIFEST.json"
OUT = ROOT / "reports" / "research" / "pre_earn_drift_v1" / "admission_v1"
REPORT_NAME = "ADMISSION.json"
ADMISSION_PASSED = gates.ADMISSION_PASSED
ADMISSION_VERSION = "v1"
MIN_TICKERS = drift.MIN_TICKERS      # spec: >= 5,000 tickers per session (tests lower it for small synthetic markets)
MESSAGE_CHARS = 300
FOLDERS = ("grouped_daily", "reference_tickers", "splits", "dividends", "edgar_submissions")
BAR_KEYS = ("T", "c", "h", "l", "v", "t")
SPLIT_FIELDS = ("ticker", "execution_date", "split_from", "split_to")
DIVIDEND_FIELDS = ("ticker", "ex_dividend_date", "cash_amount", "currency", "dividend_type")
_CIK_FILE = re.compile(r"^CIK(\d{10})\.json\.gz$")
# F2 windows in minutes after 00:00 ET and the pass marks, fixed before any data was seen (main-session decision D-B2)
MORNING = ((6 * 60, 10 * 60),)
EVENING = ((16 * 60, 18 * 60),)
SHIFTED = ((1 * 60, 6 * 60), (11 * 60, 14 * 60))
MIN_MORNING_PLUS_EVENING, MIN_MORNING, MIN_EVENING, MAX_SHIFTED = 0.60, 0.10, 0.10, 0.25
# Bar stamps (round-3 red team, fixed 2026-12-02 before any data was seen): requested_session is our own label, so each
# row's vendor t is the only evidence that a file holds its session's bars. The window is the loader's own rule
# (build_dataset): [00:00, +24 h) ET or [00:00, +24 h) UTC of the file's session date. Tolerance: zero rows.
MAX_ROWS_STAMPED_OFF_SESSION = 0
DAY_MS = 86_400_000
OUTCOME_BLIND = ("counts only: no price, return, ratio of prices, dollar volume, median, quantile, sigma or ATR is "
                 "computed or shown; no event or eligibility list is built; no ticker appears")


# ------------------------------------------------------------------------------------------------ gate


def gate(rows: list[dict] | None = None) -> dict:
    """Every check before a data file is opened; returns the verified context or raises SystemExit."""
    digest, spec = gates.frozen_spec(SPEC, SHA)
    if rows is None:
        from src.research import experiment_registry as registry
        rows = registry.read_registry()
    for name in (gates.CODE_FREEZE, gates.RUN_STARTED):
        if gates.named(rows, name, None):
            raise SystemExit(f"refused: a {name} row exists; the admission pass precedes the code freeze and the run")
    gates.require_registrations(rows, digest)
    manifest_sha = gates.receipt_manifest(rows, digest)
    first = date.fromisoformat(spec["data"]["first_session"])
    last = date.fromisoformat(spec["data"]["last_session"])
    protected.assert_permitted("US-STOCKS", first, last)
    files = gates.verify_manifest(ROOT, RAW, MANIFEST, manifest_sha, digest)
    code = {key: gates.sha_file(CODE_ROOT / path) for key, path in gates.ADMISSION_PINS.items()}
    return {"spec_sha256": digest, "first": first, "last": last, "files": files, "manifest_sha256": manifest_sha,
            "code": code, "rows": rows}


# ------------------------------------------------------------------------------------------------ checks (counts only)


def _read_gz(path: Path) -> dict:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return json.load(handle)


def _share(part: float, whole: float):
    return round(part / whole, 4) if whole else None


def _typed(key: str, value) -> bool:
    if key == "T":
        return isinstance(value, str) and bool(value)
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def session_windows(day_text: str) -> tuple[int, int] | None:
    """The epoch-ms starts of the session date at 00:00 ET and at 00:00 UTC; None if the file name is not a date."""
    try:
        d = date.fromisoformat(day_text)
    except ValueError:
        return None
    return drift.et_ms(d, 0, 0), int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()) * 1000


def stamped_off_session(stamp, windows: tuple[int, int]) -> bool:
    lo_et, lo_utc = windows
    return not (lo_et <= stamp < lo_et + DAY_MS or lo_utc <= stamp < lo_utc + DAY_MS)


def check_grouped(paths: list[Path], days: list[date], min_rows: int) -> dict:
    """Session inventory, adjusted / requested_session labels, row counts, per-row key presence and type, and whether
    each row's vendor timestamp t falls in its file's session date (counts only)."""
    want = {d.isoformat() for d in days}
    by_day: dict = defaultdict(list)
    for p in paths:
        by_day[p.name.split(".")[0]].append(p)
    missing = sorted(want - set(by_day))
    fails: Counter = Counter()
    absent: Counter = Counter()
    wrong: Counter = Counter()
    off_by_session: Counter = Counter()
    sizes = []
    for day in sorted(by_day):
        windows = session_windows(day)       # None only for a file name that is not a date (fails as off-calendar)
        for p in by_day[day]:
            payload = _read_gz(p)
            if payload.get("adjusted") is not False:
                fails["not_unadjusted"] += 1
            if payload.get("requested_session") != day:
                fails["requested_session_mismatch"] += 1
            results = payload.get("results")
            if not isinstance(results, list):
                fails["results_not_a_list"] += 1
                results = []
            sizes.append(len(results))
            if len(results) < min_rows:
                fails["sessions_below_min_rows"] += 1
            for r in results:
                if not isinstance(r, dict):
                    fails["rows_not_objects"] += 1
                    continue
                for key in BAR_KEYS:
                    if key not in r:
                        absent[key] += 1
                    elif not _typed(key, r[key]):
                        wrong[key] += 1
                if windows and _typed("t", r.get("t")) and stamped_off_session(r["t"], windows):
                    off_by_session[day] += 1
            del payload, results
    off_calendar = len(set(by_day) - want)
    twice = sum(1 for v in by_day.values() if len(v) > 1)
    off_rows = sum(off_by_session.values())
    ok = not (missing or off_calendar or twice or sum(fails.values()) or sum(absent.values()) or sum(wrong.values())
              or off_rows > MAX_ROWS_STAMPED_OFF_SESSION)
    return {"pass": bool(ok), "sessions_expected": len(want), "session_files": len(paths),
            "missing_sessions": len(missing), "first_missing_session": missing[0] if missing else None,
            "files_off_calendar": off_calendar, "sessions_served_twice": twice,
            **{k: fails[k] for k in ("not_unadjusted", "requested_session_mismatch", "results_not_a_list",
                                     "sessions_below_min_rows", "rows_not_objects")},
            "min_rows_required": min_rows, "rows_total": sum(sizes), "rows_min": min(sizes) if sizes else None,
            "rows_max": max(sizes) if sizes else None, "rows_missing_key": {k: absent[k] for k in BAR_KEYS},
            "rows_wrong_type": {k: wrong[k] for k in BAR_KEYS},
            "types_required": "T non-empty string; c, h, l, v and t numbers (not booleans)",
            "rows_stamped_off_session": off_rows, "sessions_with_rows_stamped_off_session": len(off_by_session),
            "max_rows_stamped_off_session": MAX_ROWS_STAMPED_OFF_SESSION,
            "stamp_rule": "t in [00:00, +24 h) ET or [00:00, +24 h) UTC of the file's session date (the loader's rule)"}


def check_reference(paths: list[Path], days: list[date]) -> tuple[dict, set[str]]:
    """Snapshot dates against the first session of each month; CS rows on XNYS/XNAS/XASE and the share with a CIK.
    Also returns the acquisition's EDGAR CIK list (CS rows with a CIK, zero-padded), which is never written out."""
    firsts: dict = {}
    for d in days:
        firsts.setdefault((d.year, d.month), d.isoformat())
    expected = set(firsts.values())
    by_snapshot: dict = defaultdict(list)
    for p in paths:
        by_snapshot[p.parent.name].append(p)
    ciks: set[str] = set()
    table = {}
    for snap in sorted(by_snapshot):
        n_rows = cs = cs_cik = cs3 = cs3_cik = 0
        for p in sorted(by_snapshot[snap]):
            for r in _read_gz(p).get("results") or []:
                n_rows += 1
                if r.get("type") != "CS":
                    continue
                has_cik = bool(str(r.get("cik") or "").strip())
                cs += 1
                cs_cik += has_cik
                if r.get("cik"):
                    ciks.add(str(r["cik"]).zfill(10))
                if r.get("primary_exchange") in drift.ALLOWED_EXCHANGES:
                    cs3 += 1
                    cs3_cik += has_cik
        table[snap] = {"pages": len(by_snapshot[snap]), "rows": n_rows, "cs_rows": cs, "cs_rows_with_cik": cs_cik,
                       "cs_rows_xnys_xnas_xase": cs3, "cs_rows_xnys_xnas_xase_with_cik": cs3_cik,
                       "share_xnys_xnas_xase_with_cik": _share(cs3_cik, cs3)}
    missing, extra = sorted(expected - set(by_snapshot)), sorted(set(by_snapshot) - expected)
    return ({"pass": not missing and not extra, "snapshots_expected": len(expected), "snapshots_found": len(by_snapshot),
             "missing_snapshots": missing, "unexpected_snapshots": extra, "by_snapshot": table}, ciks)


def check_actions(paths: list[Path], fields: tuple) -> dict:
    """Row count and field presence of the split or dividend pages (report-only)."""
    n_rows = 0
    absent: Counter = Counter()
    for p in paths:
        for r in _read_gz(p).get("results") or []:
            n_rows += 1
            for f in fields:
                if r.get(f) in (None, ""):
                    absent[f] += 1
    return {"pages": len(paths), "rows": n_rows, "rows_missing_field": {f: absent[f] for f in fields}}


def acceptance_profile(minutes: Counter, without_acceptance: int, without_acceptance_or_filing_date: int = 0) -> dict:
    """F2 on counts of item 2.02 acceptances by minute after 00:00 ET (UTC reading, DST-aware)."""
    n = sum(minutes.values())

    def share(spans) -> float:
        return sum(v for m, v in minutes.items() if any(a <= m < b for a, b in spans)) / n if n else float("nan")

    morning, evening, shifted = share(MORNING), share(EVENING), share(SHIFTED)
    ok = (n > 0 and morning + evening >= MIN_MORNING_PLUS_EVENING and morning >= MIN_MORNING
          and evening >= MIN_EVENING and shifted <= MAX_SHIFTED)
    hours: Counter = Counter()
    for m, v in minutes.items():
        hours[m // 60] += v

    def rounded(x: float):
        return round(x, 4) if n else None

    return {"pass": bool(ok), "filings": n, "filings_without_acceptance_datetime": without_acceptance,
            "filings_without_acceptance_or_filing_date_dropped": without_acceptance_or_filing_date,
            "shares": {"morning_06_10": rounded(morning), "evening_16_18": rounded(evening),
                       "morning_plus_evening": rounded(morning + evening),
                       "shifted_01_06_and_11_14": rounded(shifted)},
            "criteria": {"morning_plus_evening_min": MIN_MORNING_PLUS_EVENING, "morning_min": MIN_MORNING,
                         "evening_min": MIN_EVENING, "shifted_max": MAX_SHIFTED,
                         "filings": "item 2.02 8-Ks (not 8-K/A) with an acceptanceDateTime from 2023-09-01 00:00 ET "
                                    "to the end of the last session; ET = the UTC reading converted to New York time"},
            "by_et_hour": {f"{h:02d}": hours[h] for h in range(24)}}


def check_edgar(paths: list[Path], reference_ciks: set[str], last: date) -> tuple[dict, dict]:
    """EDGAR files against the reference CIK list, item 2.02 counts (the loader's own parser) and the F2 profile."""
    files: dict = {}
    odd = 0
    for p in paths:
        m = _CIK_FILE.match(p.name)
        if m:
            files[m.group(1)] = p
        else:
            odd += 1
    counts: Counter = Counter()
    minutes: Counter = Counter()
    errors: Counter = Counter()
    with_item202 = 0
    end = drift.et_ms(last + timedelta(days=1), 0, 0)
    for cik in sorted(files):
        try:
            found, c = drift.item202_filings(_read_gz(files[cik]))
        except Exception as exc:
            errors[type(exc).__name__] += 1
            continue
        counts.update(c)
        with_item202 += bool(found)
        for _, acc, tod, fallback in found:
            if not fallback and acc < end:
                minutes[int(tod)] += 1
    missing, extra = reference_ciks - set(files), set(files) - reference_ciks
    edgar = {"pass": not missing and not errors and not odd, "files": len(files), "unrecognised_file_names": odd,
             "reference_cs_ciks": len(reference_ciks), "reference_ciks_without_file": len(missing),
             "files_not_in_reference_list": len(extra), "unreadable_files_by_error_class": dict(errors),
             "ciks_with_item202": with_item202, "item202_counts": dict(sorted(counts.items()))}
    return edgar, acceptance_profile(minutes, counts["acceptance_from_filing_date"],
                                     counts["no_acceptance_no_filing_date"])


def check_loader(files: list[Path], first: date, last: date) -> dict:
    """build_dataset once, through the runner's loader; keeps pass or fail and diagnostic counts only."""
    try:
        ds = drift.load_raw_dir(RAW, first, last, files=files, min_tickers=MIN_TICKERS)
    except drift.DataError as exc:
        return {"pass": False, "error_class": "DataError", "error_message": gates.safe_message(exc, MESSAGE_CHARS)}
    except Exception as exc:
        return {"pass": False, "error_class": type(exc).__name__, "error_message": None,
                "note": "message withheld: not a DataError"}
    out = {"pass": True, "error_class": None, "error_message": None, "sessions": int(ds.close.shape[0]),
           "tickers": len(ds.tickers), "ciks_in_reference_panel": int(np.unique(ds.cik[ds.cik > 0]).size),
           "ciks_with_edgar_file": len(ds.sic), "ciks_with_item202": len(ds.filings),
           "diagnostics": {k: int(v) for k, v in sorted(ds.diagnostics.items())}}
    del ds
    return out


def admit(ctx: dict) -> dict:
    """Run every check over the verified files; the report holds counts and pass or fail only."""
    files, first, last = ctx["files"], ctx["first"], ctx["last"]
    groups: dict = defaultdict(list)
    for p in files:
        groups[p.relative_to(RAW).parts[0]].append(p)
    days = sessions(first, last)
    reference, ciks = check_reference(groups["reference_tickers"], days)
    edgar, profile = check_edgar(groups["edgar_submissions"], ciks, last)
    checks = {
        "raw_folders": {"pass": set(groups) <= set(FOLDERS), "unexpected_folders": len(set(groups) - set(FOLDERS))},
        "grouped_daily": check_grouped(groups["grouped_daily"], days, MIN_TICKERS),
        "reference_snapshots": reference,
        "splits_dividends_report_only": {"splits": check_actions(groups["splits"], SPLIT_FIELDS),
                                         "dividends": check_actions(groups["dividends"], DIVIDEND_FIELDS)},
        "edgar_submissions": edgar,
        "acceptance_hours_F2": profile,
        "loader_build_dataset": check_loader(files, first, last),
    }
    failed = [name for name, c in checks.items() if c.get("pass") is False]
    return {"study": gates.STUDY, "admission": ADMISSION_VERSION, "spec_sha256": ctx["spec_sha256"],
            "manifest_sha256": ctx["manifest_sha256"], **ctx["code"], **gates.runtime(),
            "first_session": first.isoformat(), "last_session": last.isoformat(), "files": len(files),
            "outcome_blind": OUTCOME_BLIND, "checks": checks, "failed_checks": failed, "passed": not failed}


# ------------------------------------------------------------------------------------------------ outputs and record


def write_report(report: dict) -> tuple[Path, str]:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / REPORT_NAME
    tmp = path.with_name(f".{REPORT_NAME}.{os.getpid()}.partial")
    tmp.write_text(json.dumps(report, indent=1, allow_nan=False) + "\n")
    os.replace(tmp, path)
    return path, gates.sha_file(path)


def summary(report: dict) -> str:
    """Pass or fail per check; nothing else from the report is printed."""
    marks = {name: ("pass" if c["pass"] else "FAIL") if "pass" in c else "report_only"
             for name, c in report["checks"].items()}
    return json.dumps({"passed": report["passed"], "checks": marks}, indent=1)


def event_id(ctx: dict) -> str:
    """Keyed on every ADMISSION_PINS hash (I39): a calendar change gives a new id, so its re-admission is appended."""
    return gates.canonical_sha({"event": "research_decision", "name": ADMISSION_PASSED, "spec": ctx["spec_sha256"],
                                "manifest": ctx["manifest_sha256"], "engine": ctx["code"]["engine_sha256"],
                                "admission": ctx["code"]["admission_code_sha256"],
                                "calendar": ctx["code"]["calendar_sha256"]})


def admission_event(ctx: dict, report: dict, report_sha: str) -> dict:
    runtime = gates.runtime()
    payload = {"spec_sha256": ctx["spec_sha256"], "manifest_sha256": ctx["manifest_sha256"],
               "admission_code_sha256": ctx["code"]["admission_code_sha256"],
               "engine_sha256": ctx["code"]["engine_sha256"], "calendar_sha256": ctx["code"]["calendar_sha256"],
               "report_sha256": report_sha, "acceptance_shares": report["checks"]["acceptance_hours_F2"]["shares"],
               "python_version": runtime["python_version"], "numpy_version": runtime["numpy_version"],
               "platform": runtime["platform"]}
    return {"event_id": event_id(ctx), "event_type": "research_decision", "name": ADMISSION_PASSED,
            "strategy_id": gates.STUDY, "spec_sha256": ctx["spec_sha256"],
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "status": "ADMISSION_PASSED",
            "payload": payload, "payload_sha256": gates.canonical_sha(payload),
            "source": "scripts/research/pre_earn_drift_admission.py", "broker_execution_enabled": False}


def record(rows: list[dict] | None = None) -> int:
    from src.research import experiment_registry as registry
    ctx = gate(rows)
    if any(r.get("event_id") == event_id(ctx) for r in ctx["rows"]):
        print(ADMISSION_PASSED, "already recorded for this spec, manifest, engine, admission code and calendar; "
                                "nothing written")
        return 0
    report = admit(ctx)
    path, report_sha = write_report(report)
    print(summary(report))
    if not report["passed"]:
        raise SystemExit(f"not recorded: the admission failed ({', '.join(report['failed_checks'])}); see "
                         f"{path.relative_to(ROOT)}")
    if not registry.append_event(admission_event(ctx, report, report_sha)):
        raise SystemExit(f"{ADMISSION_PASSED} was not written")
    print(ADMISSION_PASSED, "recorded")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", action="store_true",
                    help="append ADMISSION-PASSED if every check passes (main session only)")
    args = ap.parse_args()
    if args.record:
        return record()
    ctx = gate()
    report = admit(ctx)
    path, report_sha = write_report(report)
    print(summary(report))
    print(f"report: {path.relative_to(ROOT)} sha256 {report_sha}; nothing recorded")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
