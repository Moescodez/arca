"""PRE-EARN-DRIFT v1 (Sleeve A): the single gated run of T1, or a synthetic self-test.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/pre_earn_drift_run.py                       # the one real run
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/pre_earn_drift_run.py --synthetic-selftest  # generated data only

One process at a time: before the gate, the run takes an exclusive non-blocking lock on run_v1.lock beside run_v1/
(never inside it) and holds it to the end; a second runner started meanwhile is refused before it reads the registry,
appends anything or reads any data. The operating system releases the lock when the process exits, so a refused or
finished run never blocks a later start, and the lock file means nothing afterwards.

The real run refuses, before reading any bar, unless:
- the frozen spec matches its recorded sha256, and the registry holds, with that spec hash, the owner approval, the T1
  registration, the acquisition registration and exactly one dataset_acquisition_receipt manifest;
- no registry row is named PRE-EARN-DRIFT-v1-RUN-STARTED, no outcome is recorded for T1 and
  reports/research/pre_earn_drift_v1/run_v1/ does not exist (one run only);
- exactly one PRE-EARN-DRIFT-v1-CODE-FREEZE research_decision exists, with this spec hash and a code_sha256 map equal
  to the current sha256 of every file in pre_earn_drift.CODE_FILES;
- the Python and NumPy versions equal those the CODE-FREEZE recorded (NumPy does not promise the same random streams
  for controls, twins and the bootstrap across versions); a freeze without them refuses; the platform is report-only;
- a PRE-EARN-DRIFT-v1-ADMISSION-PASSED decision exists for the receipt manifest whose engine, admission-code and
  calendar hashes equal both the CODE-FREEZE pins and the current files, and the CODE-FREEZE names it;
- MANIFEST.json matches the receipt, and every raw file matches its manifest hash, with no unlisted file;
- protected.assert_permitted allows US stocks over the spec window.

Then, in this order (red-team B1): it appends the research_decision PRE-EARN-DRIFT-v1-RUN-STARTED (its event id is
keyed on the spec hash alone, so a second start can never be appended; if the append is refused it stops before reading
any data), creates run_v1/ and its RUN_STARTED.json mirror, loads the data, computes the primary T1 result, writes
EVENT_LEDGER.csv, CONTROLS_TWINS_SUMMARY.json and RESULT.json atomically, and only then computes the report-only
sensitivities into SENSITIVITIES.json and prints the RESULT headline. Any exception after the start event (including
KeyboardInterrupt, and Terminated, which SIGTERM or SIGHUP raise while the lock is held) writes RUN_FAILED.json (stage,
exception class, a message with every decimal number masked) and is re-raised: the run is consumed and nothing retries.
SIGKILL cannot be caught. Launch the real run in its own session (setsid; in Python subprocess.Popen with
start_new_session=True, stdin from /dev/null, stdout and stderr to a private log under reports/research/pre_earn_drift_v1/
but never inside run_v1/), so a signal aimed at the launching shell's process group cannot reach it, and never as a
foreground call with a timeout. A SIGHUP already ignored (nohup) stays ignored. RUN_FAILED.json goes into run_v1/ only if this process created that
folder; otherwise the record is written beside it as RUN_FAILED_<pid>.json, and the stage and exception class go to
stderr. Raw (not control-netted) returns appear in no output for entries from 2026-01-03, nor for holds (the event's
or a control's) ending on or after it, and the ledger's price levels (prev_close, shares_at_400) are blank on the same
condition (index-information rule, I33, I37 and I42). Report-only blocks inside the primary evaluation (sizing,
control cleanliness, possible renames) cannot stop it (I40). It records no outcome: the main session does after the
evidence review.
--synthetic-selftest generates a dataset in the acquisition layout in a temporary folder and runs the same loader,
engine and writers there, bypassing the gates and the registry.
"""
from __future__ import annotations

import argparse
import bisect
import contextlib
import csv
import fcntl
import gzip
import io
import json
import os
import signal
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import pre_earn_drift as engine  # noqa: E402
from src.research import pre_earn_drift_gates as gates  # noqa: E402
from src.research.pre_earn_calendar import sessions  # noqa: E402

CODE_ROOT = ROOT
DOC = ROOT / "docs" / "research" / "pre_earn"
SPEC = DOC / "SPEC_PRE_EARN_DRIFT_v1.json"
SHA = DOC / "SPEC_PRE_EARN_DRIFT_v1.sha256"
DATA = ROOT / "data" / "research" / "pre_earn_drift_v1"
RAW = DATA / "raw"
MANIFEST = DATA / "MANIFEST.json"
OUT = ROOT / "reports" / "research" / "pre_earn_drift_v1" / "run_v1"
TRIAL = engine.TRIAL
APPROVAL = gates.APPROVAL
ACQ = gates.ACQ
CODE_FREEZE = gates.CODE_FREEZE
ADMISSION_PASSED = gates.ADMISSION_PASSED
RUN_STARTED = gates.RUN_STARTED
MIN_TICKERS = engine.MIN_TICKERS     # spec: >= 5,000 tickers per session (tests lower it for small synthetic markets)
DEFAULT_MDE_BPS = 49.7
MESSAGE_CHARS = 300
RUNTIME_KEYS = ("python_version", "numpy_version")      # enforced against the CODE-FREEZE; platform is report-only
sha_file = gates.sha_file


def lock_path() -> Path:
    """The single-process lock: run_v1.lock beside OUT, never inside it, so gate()'s OUT.exists() check is unchanged."""
    return OUT.with_name(f"{OUT.name}.lock")


class Terminated(BaseException):
    """SIGTERM or SIGHUP while the run holds its lock. Python's default handling of these signals ends the process with
    no exception, which would consume the run without a failure record; raised instead, it reaches the same except path
    as KeyboardInterrupt. SIGKILL cannot be caught."""


def _ignore_termination() -> None:
    for s in (signal.SIGTERM, signal.SIGHUP):
        with contextlib.suppress(Exception):
            signal.signal(s, signal.SIG_IGN)


def _raise_terminated(signum, _frame):
    _ignore_termination()                         # a repeated signal cannot interrupt the failure record
    raise Terminated(signal.Signals(signum).name)


@contextlib.contextmanager
def termination_raises():
    """SIGTERM and SIGHUP raise Terminated inside the block. A signal already ignored stays ignored (SIGHUP under
    nohup), so a detached run survives a closed terminal. The previous handlers return on exit."""
    saved = {}
    for s in (signal.SIGTERM, signal.SIGHUP):
        current = signal.getsignal(s)
        if current == signal.SIG_IGN:
            continue
        saved[s] = current
        signal.signal(s, _raise_terminated)
    try:
        yield
    finally:
        for s, handler in saved.items():
            signal.signal(s, handler)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json_default(value):
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return None if not np.isfinite(value) else float(value)
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"not serialisable: {type(value).__name__}")


def frozen_mde(spec: dict) -> float:
    option = spec.get("data", {}).get("index_option", "release")
    return float(spec["power_G3"]["summary"][f"{option}/T1"]["mde_bps_sigma5_rho0.01"])


# ------------------------------------------------------------------------------------------------ gates


def verify_manifest(expected_sha: str, digest: str) -> list[Path]:
    """Every raw file hashed against the manifest that the receipt pins. Prints nothing from the data."""
    return gates.verify_manifest(ROOT, RAW, MANIFEST, expected_sha, digest)


def gate(rows: list[dict] | None = None) -> dict:
    """All checks before any bar is read; returns the verified run context or raises SystemExit."""
    digest, spec = gates.frozen_spec(SPEC, SHA)
    if OUT.exists():
        raise SystemExit(f"refused: {OUT.relative_to(ROOT)} exists; the study runs once")
    if rows is None:
        from src.research import experiment_registry as registry
        rows = registry.read_registry()
    if gates.named(rows, RUN_STARTED, None):
        raise SystemExit(f"refused: a {RUN_STARTED} row exists; the study runs once")
    gates.require_registrations(rows, digest)
    if [r for r in rows if r.get("event_type") in ("experiment_outcome", "experiment_disposition")
            and r.get("strategy_id") == TRIAL]:
        raise SystemExit(f"refused: an outcome is already recorded for {TRIAL}")
    freezes = gates.named(rows, CODE_FREEZE)
    if not freezes:
        raise SystemExit(f"refused: no {CODE_FREEZE} research_decision")
    if len(freezes) != 1:
        raise SystemExit(f"refused: {len(freezes)} {CODE_FREEZE} decisions; expected exactly one")
    payload = freezes[0].get("payload") or {}
    if payload.get("spec_sha256") != digest or freezes[0].get("spec_sha256") != digest:
        raise SystemExit(f"refused: {CODE_FREEZE} was recorded for another spec hash")
    current = engine.code_sha256(CODE_ROOT)
    pinned = payload.get("code_sha256") or {}
    if pinned != current:
        changed = sorted(k for k in set(pinned) | set(current) if pinned.get(k) != current.get(k))
        raise SystemExit(f"refused: code differs from {CODE_FREEZE}: {changed}")
    now = gates.runtime()
    for key in RUNTIME_KEYS:             # control, twin and bootstrap draws follow the NumPy recorded at the freeze
        if payload.get(key) is None or payload.get(key) != now[key]:
            raise SystemExit(f"refused: {key} differs from {CODE_FREEZE} (frozen {payload.get(key)!r}, now {now[key]!r})")
    manifest_sha = gates.receipt_manifest(rows, digest)
    admission = gates.matching_admission(rows, digest, manifest_sha, pinned, current)
    if admission is None:
        raise SystemExit(f"refused: no {ADMISSION_PASSED} for the receipt manifest whose engine, admission-code and "
                         f"calendar hashes equal the {CODE_FREEZE} pins and the current files")
    if payload.get("admission_event_id") != admission.get("event_id"):
        raise SystemExit(f"refused: {CODE_FREEZE} names another admission event than the matching {ADMISSION_PASSED}")
    first = date.fromisoformat(spec["data"]["first_session"])
    last = date.fromisoformat(spec["data"]["last_session"])
    from src.data_acquisition import protected
    protected.assert_permitted("US-STOCKS", first, last)
    files = verify_manifest(manifest_sha, digest)
    return {"spec_sha256": digest, "spec": spec, "first": first, "last": last, "files": files,
            "manifest_sha256": sha_file(MANIFEST), "code_sha256": current, "code_freeze_event_id": freezes[0].get("event_id"),
            "admission_event_id": admission.get("event_id")}


def run_started_event(ctx: dict, started_utc: str) -> dict:
    """research_decision RUN_STARTED; its event id depends on the spec hash only, so it can be appended once."""
    payload = {"spec_sha256": ctx["spec_sha256"], "trial": TRIAL, "code_freeze_event_id": ctx["code_freeze_event_id"],
               "admission_event_id": ctx["admission_event_id"], "manifest_sha256": ctx["manifest_sha256"],
               **gates.runtime(), "started_utc": started_utc}
    return {"event_id": gates.canonical_sha({"event": "research_decision", "name": RUN_STARTED,
                                             "spec": ctx["spec_sha256"]}),
            "event_type": "research_decision", "name": RUN_STARTED, "strategy_id": engine.STUDY,
            "spec_sha256": ctx["spec_sha256"], "recorded_at": started_utc, "status": "RUN_STARTED",
            "payload": payload, "payload_sha256": gates.canonical_sha(payload),
            "source": "scripts/research/pre_earn_drift_run.py", "broker_execution_enabled": False}


# ------------------------------------------------------------------------------------------------ outputs


def _finite(value):
    """NaN and infinity become null, so the single run never fails at the last step on invalid JSON."""
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(v) for v in value]
    if isinstance(value, (float, np.floating)) and not np.isfinite(value):
        return None
    return value


def _dump(value) -> str:
    return json.dumps(_finite(value), indent=1, default=_json_default, allow_nan=False)


def atomic_write(path: Path, text: str) -> None:
    """Temporary file in the same folder, fsync, then os.replace: a reader sees the old file or the whole new one."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.partial")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def write_primary(out: dict, run_dir: Path, provenance: dict) -> None:
    """EVENT_LEDGER.csv, CONTROLS_TWINS_SUMMARY.json and RESULT.json (last), each written atomically."""
    run_dir.mkdir(parents=True, exist_ok=True)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(engine.LEDGER_COLUMNS))
    writer.writeheader()
    writer.writerows(out["ledger"])
    atomic_write(run_dir / "EVENT_LEDGER.csv", buffer.getvalue())
    atomic_write(run_dir / "CONTROLS_TWINS_SUMMARY.json", _dump({**provenance, **out["controls_twins"]}))
    atomic_write(run_dir / "RESULT.json", _dump({**provenance, **out["result"]}))


def write_sensitivities(sens: dict, run_dir: Path, provenance: dict) -> None:
    atomic_write(run_dir / "SENSITIVITIES.json", _dump({**provenance, **sens}))


def write_failure(path: Path, stage: str, exc: BaseException) -> None:
    """The failure record at `path`, in a folder that already exists (it never creates run_v1/); never raises, so the
    original exception always propagates."""
    record = {"stage": stage, "exception_class": type(exc).__name__, "message": gates.safe_message(exc, MESSAGE_CHARS),
              "message_note": f"every decimal number masked; at most {MESSAGE_CHARS} characters",
              "failed_utc": _now(), "consumed": "the single run is consumed; nothing retries automatically"}
    try:
        atomic_write(path, json.dumps(record, indent=1) + "\n")
    except Exception as write_error:
        print(f"{path.name} could not be written ({type(write_error).__name__})", file=sys.stderr)


def run(rows: list[dict] | None = None) -> int:
    """The single gated run, holding the single-process lock from before the gate to the end."""
    lock = lock_path()
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("refused: another pre_earn_drift_run is in progress; nothing was read or recorded") from None
        try:
            with termination_raises():
                return _run_locked(rows)
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _run_locked(rows: list[dict] | None) -> int:
    ctx = gate(rows)
    from src.research import experiment_registry as registry
    started = _now()
    event = run_started_event(ctx, started)
    if not registry.append_event(event):
        raise SystemExit(f"refused: {RUN_STARTED} was not appended (one exists for this spec); no data was read")
    stage, created = "create_output", False
    try:
        provenance = {"spec_sha256": ctx["spec_sha256"], "manifest_sha256": ctx["manifest_sha256"],
                      "code_sha256": ctx["code_sha256"], "code_freeze_event_id": ctx["code_freeze_event_id"],
                      "admission_event_id": ctx["admission_event_id"], "run_started_event_id": event["event_id"],
                      **gates.runtime(), "started_utc": started, "synthetic": False}
        OUT.mkdir(parents=True, exist_ok=False)
        created = True                   # only a folder this process created receives its RUN_FAILED.json
        # the local mirror: the run provenance and the registry row exactly as appended
        atomic_write(OUT / "RUN_STARTED.json", json.dumps({**provenance, "registry_event": event}, indent=1) + "\n")
        stage = "load_data"
        ds = engine.load_raw_dir(RAW, ctx["first"], ctx["last"], files=ctx["files"], min_tickers=MIN_TICKERS)
        stage = "primary_evaluation"
        primary = engine.primary_study(ds, mde_bps=frozen_mde(ctx["spec"]))
        stage = "write_primary"
        write_primary(primary, OUT, {**provenance, "primary_written_utc": _now()})
        stage = "sensitivities"
        sens = engine.sensitivities(primary.pop("engine"), primary.pop("rows"), engine.BOOT_DRAWS)
        stage = "write_sensitivities"
        write_sensitivities(sens, OUT, {**provenance, "sensitivities_written_utc": _now()})
        stage = "print_headline"
        print(_dump(primary["result"]["headline"]))
    except BaseException as exc:
        _ignore_termination()            # a first SIGTERM or SIGHUP now cannot interrupt the failure record
        if created:
            write_failure(OUT / "RUN_FAILED.json", stage, exc)
        else:                            # run_v1/ is not this process's: leave it untouched, record beside it
            beside = OUT.with_name(f"RUN_FAILED_{os.getpid()}.json")
            write_failure(beside, stage, exc)
            with contextlib.suppress(Exception):
                print(f"run failed at stage {stage} ({type(exc).__name__}); {OUT.name}/ was not created by this "
                      f"process, so the failure record is {beside.name} beside it", file=sys.stderr)
        raise
    return 0


# ------------------------------------------------------------------------------------------------ synthetic data


def _utc_text(day: date, hour: int, minute: int) -> str:
    stamp = engine.et_ms(day, hour, minute) / 1000
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def synthetic_raw(*, n_firms: int = 240, drift_bps: float = 0.0, seed: int = 11, first: date = date(2024, 12, 9),
                  last: date = date(2026, 6, 30), common_2026_bps_per_day: float = 0.0) -> dict:
    """Generated payloads in the acquisition layout. Quarterly 8-K item 2.02 releases (91-day cycle, so last year's
    release + 364 days is this year's); `drift_bps` is added over the 5 sessions before each release. Includes a
    split, dividends, a halt, a delisting, a late listing, a dual class, an ETF, irregular, jittered and illiquid
    firms."""
    rng = np.random.default_rng(seed)
    days = sessions(first, last)
    S = len(days)
    pos = {d: i for i, d in enumerate(days)}
    full = sessions(date(2023, 9, 1), last)

    def on_or_after(d: date) -> date | None:
        i = bisect.bisect_left(full, d)
        return full[i] if i < len(full) else None

    month_first = sorted({min(d for d in days if (d.year, d.month) == (x.year, x.month)) for x in days})
    market = rng.normal(0.0003, 0.008, S)
    if common_2026_bps_per_day:
        market[[i for i, d in enumerate(days) if d >= date(2026, 1, 3)]] += common_2026_bps_per_day / 1e4
    sics = ("3674", "3672", "7372", "7370", "2834", "2836")
    grouped = [[] for _ in range(S)]
    reference = {sd: [] for sd in month_first}
    splits, dividends, subs = [], [], {}
    stamp = [engine.et_ms(d, 0, 0) for d in days]

    def add_bars(ticker: str, close: np.ndarray, dv: float, alive: np.ndarray, sigma: float) -> None:
        prev = close[0]
        for t in range(S):
            c = float(close[t])
            if alive[t]:
                hi = max(prev, c) * (1 + abs(rng.normal(0, sigma / 2)))
                lo = min(prev, c) * (1 - abs(rng.normal(0, sigma / 2)))
                v = round(dv * float(rng.lognormal(0, 0.25)) / c)
                grouped[t].append({"T": ticker, "o": round(prev, 4), "h": round(hi, 4), "l": round(lo, 4),
                                   "c": round(c, 4), "v": v, "vw": round((hi + lo + c) / 3, 4), "t": stamp[t], "n": 900})
            prev = c

    for i in range(n_firms):
        cik, ticker = 700000 + i, f"S{i:03d}"
        exch = "XNAS" if i % 2 else "XNYS"
        sic = sics[i % len(sics)]
        price0 = 3.0 if i % 37 == 5 else float(rng.uniform(15, 120))
        dv = 2e6 if i % 41 == 7 else float(rng.choice([180e6, 60e6, 12e6]))
        sigma, beta = float(rng.uniform(0.010, 0.020)), float(rng.uniform(0.8, 1.2))
        after_close = i % 2 == 0
        jitter = i % 10 == 3
        cycle = 30 if i % 50 == 4 else 91
        base = date(2023, 9, 4) + timedelta(days=int(rng.integers(0, 91)))
        releases, k = [], 0
        while True:
            d = base + timedelta(days=cycle * k + (int(rng.integers(-9, 6)) if jitter else 0))
            k += 1
            rd = on_or_after(d)
            if rd is None:
                break
            if not releases or rd > releases[-1]:
                releases.append(rd)
        start = 100 if i == 25 else 0
        end = 250 if i == 17 else S
        alive = np.zeros(S, bool)
        alive[start:end] = True
        if i == 13:
            alive[150:153] = False
        extra = np.zeros(S)
        div = np.zeros(S)
        filings = []
        for rd in releases:
            hour, minute = (16, 5) if after_close else (7, 30)
            filings.append(("8-K", "2.02,9.01", rd, _utc_text(rd, hour, minute), rd))
            if i % 7 == 1:
                deck = on_or_after(rd + timedelta(days=2))
                if deck:
                    filings.append(("8-K", "2.02,7.01", deck, _utc_text(deck, 8, 0), deck))
            q = on_or_after(rd + timedelta(days=5))
            if q:
                filings.append(("10-Q", "", rd, _utc_text(q, 17, 0), q))
            if i % 11 == 0:
                amend = on_or_after(rd + timedelta(days=20))
                if amend:
                    filings.append(("8-K/A", "2.02", rd, _utc_text(amend, 12, 0), amend))
            if rd in pos:
                ri = pos[rd]
                extra[max(ri - 5, 0):ri] += drift_bps / 5 / 1e4
                react = ri + 1 if after_close else ri
                if react < S:
                    extra[react] += rng.normal(0, 0.04)
            if i % 4 == 0:
                ex = on_or_after(rd + timedelta(days=20))
                if ex in pos:
                    div[pos[ex]] += 0.2
                    dividends.append({"ticker": ticker, "ex_dividend_date": ex.isoformat(), "cash_amount": 0.2,
                                      "dividend_type": "CD", "currency": "USD"})
        r = beta * market + sigma * rng.normal(0, 1, S) + extra
        close = np.empty(S)
        prev = price0
        split_t = S // 2 if i == 9 else -1
        for t in range(S):
            prev = prev * (1 + r[t]) - div[t]
            if t == split_t:
                prev /= 2
            close[t] = prev
        if split_t >= 0:
            splits.append({"ticker": ticker, "execution_date": days[split_t].isoformat(), "split_from": 1, "split_to": 2})
        add_bars(ticker, close, dv, alive, sigma)
        ref = {"ticker": ticker, "type": "CS", "primary_exchange": exch, "cik": str(cik) if i % 3 else f"{cik:010d}",
               "active": True, "composite_figi": f"BBG{cik:09d}", "share_class_figi": f"BBS{cik:09d}"}
        for sd in month_first:
            if start <= pos[sd] < end:
                reference[sd].append(dict(ref))
        if i == 21:
            add_bars(ticker + "B", close * 1.01, dv / 10, alive, sigma)
            for sd in month_first:
                reference[sd].append({**ref, "ticker": ticker + "B", "share_class_figi": f"BBT{cik:09d}"})
        cols = {"accessionNumber": [], "filingDate": [], "reportDate": [], "acceptanceDateTime": [], "form": [],
                "items": []}
        older = {k: [] for k in cols}
        for n, (form, items, rd, acc, fdate) in enumerate(sorted(filings, key=lambda x: x[4], reverse=True)):
            if fdate > last:
                continue
            target = older if (i % 13 == 2 and fdate < date(2024, 6, 1)) else cols
            for key, val in (("accessionNumber", f"{cik:010d}-{n:06d}"), ("filingDate", fdate.isoformat()),
                             ("reportDate", rd.isoformat()), ("acceptanceDateTime", acc), ("form", form),
                             ("items", items)):
                target[key].append(val)
        subs[cik] = {"cik": f"{cik:010d}", "sic": sic, "sicDescription": "synthetic", "entityType": "operating",
                     "stateOfIncorporation": "DE", "fiscalYearEnd": "1231", "recent": cols,
                     "older": [older] if older["form"] else []}
    etf = np.cumprod(1 + market) * 50
    add_bars("ETF1", etf, 500e6, np.ones(S, bool), 0.008)
    for sd in month_first:
        reference[sd].append({"ticker": "ETF1", "type": "ETF", "primary_exchange": "XNAS", "cik": "", "active": True})
    payloads = {d: {"status": "OK", "resultsCount": len(grouped[t]), "adjusted": False,
                    "requested_session": d.isoformat(), "results": grouped[t]} for t, d in enumerate(days)}
    return {"first": first, "last": last, "grouped": payloads, "reference": reference, "splits": splits,
            "dividends": dividends, "submissions": subs}


def dataset_from_raw(raw: dict) -> engine.Dataset:
    return engine.build_dataset(first=raw["first"], last=raw["last"], grouped=sorted(raw["grouped"].items()),
                                reference=raw["reference"], splits=raw["splits"], dividends=raw["dividends"],
                                submissions=sorted(raw["submissions"].items()), min_tickers=1)


def _write_gz(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        json.dump(payload, handle, separators=(",", ":"))


def write_raw(raw: dict, raw_dir: Path) -> None:
    for d, payload in raw["grouped"].items():
        _write_gz(raw_dir / "grouped_daily" / f"{d}.json.gz", payload)
    for sd, rows in raw["reference"].items():
        _write_gz(raw_dir / "reference_tickers" / sd.isoformat() / "page_0001.json.gz", {"results": rows})
    _write_gz(raw_dir / "splits" / "page_0001.json.gz", {"results": raw["splits"]})
    _write_gz(raw_dir / "dividends" / "page_0001.json.gz", {"results": raw["dividends"]})
    for cik, payload in raw["submissions"].items():
        _write_gz(raw_dir / "edgar_submissions" / f"CIK{cik:010d}.json.gz", payload)


def selftest(work: Path, *, n_firms: int = 300, drift_bps: float = 60.0, seed: int = 11,
             draws: int = engine.BOOT_DRAWS, with_sensitivities: bool = True) -> dict:
    """Full pipeline on generated data in `work` (raw files, loader, engine, writer). No gate, no real data."""
    raw = synthetic_raw(n_firms=n_firms, drift_bps=drift_bps, seed=seed)
    write_raw(raw, work / "raw")
    ds = engine.load_raw_dir(work / "raw", raw["first"], raw["last"], min_tickers=1)
    mde = frozen_mde(json.loads(SPEC.read_text())) if SPEC.exists() else DEFAULT_MDE_BPS
    provenance = {"synthetic": True, "drift_bps": drift_bps, "seed": seed, "firms": n_firms}
    out = engine.primary_study(ds, mde_bps=mde, draws=draws)
    write_primary(out, work / "run_v1", provenance)                  # the same order as the real run
    eng, rows = out.pop("engine"), out.pop("rows")
    out["sensitivities"] = engine.sensitivities(eng, rows, draws) if with_sensitivities else None
    if out["sensitivities"] is not None:
        write_sensitivities(out["sensitivities"], work / "run_v1", provenance)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--synthetic-selftest", action="store_true", help="generated data in a temporary folder; no gate")
    ap.add_argument("--drift-bps", type=float, default=60.0)
    ap.add_argument("--firms", type=int, default=300)
    args = ap.parse_args()
    if args.synthetic_selftest:
        with tempfile.TemporaryDirectory() as tmp:
            out = selftest(Path(tmp), n_firms=args.firms, drift_bps=args.drift_bps)
        print(_dump({"SYNTHETIC_SELFTEST": True, "drift_bps": args.drift_bps, **out["result"]["headline"]}))
        return 0
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
