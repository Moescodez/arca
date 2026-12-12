"""ALPHA-SCAN v2 (Sleeve A): the single gated run of ALPHA-SCAN-v2-AS03-NEWS8K-LONG, or a synthetic self-test.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/alpha_scan_v2_run.py                       # the one real run
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/alpha_scan_v2_run.py --synthetic-selftest  # generated data only

One process at a time: before the gate the run takes an exclusive non-blocking lock on run_v1.lock beside run_v1/ (never
inside it) and holds it to the end; a second runner is refused before it reads the registry or any data.

The real run refuses, before reading any bar, unless:
- SPEC_ALPHA_SCAN_v2.json matches its recorded sha256, and the registry holds ALPHA-SCAN-v2-OWNER-APPROVAL and the
  trial registration with that spec hash;
- no ALPHA-SCAN-v2-RUN-STARTED row, no outcome or disposition for the trial and no run_v1/ folder exist;
- exactly one ALPHA-SCAN-v2-CODE-FREEZE exists, for this spec hash, with a code_sha256 map equal to the current sha256 of
  every alpha_scan_v2.CODE_FILES entry, and the Python and NumPy versions equal those it recorded;
- the PRE-EARN spec matches its sha256, exactly one acquisition-receipt manifest exists for it, and the frozen spec's
  data binding, window, alpha and parameters agree with it and with the engine;
- an ALPHA-SCAN-v2-ADMISSION-PASSED exists for that manifest whose code map equals both the freeze pins and the current
  files, and the freeze and the frozen spec both name it; it was recorded under the running Python and NumPy versions
  and carries the admitted n and entry-block counts;
- protected.assert_permitted allows US stocks over 2024-12-09..2026-06-30, and every raw file matches the manifest.

Then it appends ALPHA-SCAN-v2-RUN-STARTED (event id keyed on the spec hash alone, so a second start cannot be
appended) before loading any data, creates run_v1/ with its RUN_STARTED.json mirror, loads the snapshot, rebuilds the
event set and stops (stage event_set_check) before any forward return unless it equals the admitted n and entry-block
counts, runs the study once and writes EVENT_LEDGER.csv, TWIN_LEDGER.csv, CALENDAR_DAILY.csv and RESULT.json (last). Every artefact is
scanned before it is written (D1: no raw or price column, no row dated on or after 2026-01-03), and the folder is
scanned again into OUTPUT_SCAN.json. Any exception after the start writes RUN_FAILED.json (stage, exception class, a
message with every decimal masked) and is re-raised: the run is consumed and nothing retries. It records no outcome;
the disposition comes later, on the owner's approval. Launch the real run in its own session (setsid; stdin from
/dev/null; output to a private log outside run_v1/), never as a foreground call with a timeout.

--synthetic-selftest generates a market in the acquisition layout in a temporary folder and runs the same loader,
study, writers and scanner there, bypassing the gates and the registry.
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

from src.research import alpha_scan_v2 as engine  # noqa: E402
from src.research import pre_earn_drift as pe  # noqa: E402
from src.research import pre_earn_drift_gates as gates  # noqa: E402
from src.research.pre_earn_calendar import sessions  # noqa: E402

CODE_ROOT = ROOT
DOC = ROOT / "docs" / "research" / "alpha_scan"
SPEC = DOC / "SPEC_ALPHA_SCAN_v2.json"
SHA = DOC / "SPEC_ALPHA_SCAN_v2.sha256"
PE_SPEC = ROOT / "docs" / "research" / "pre_earn" / "SPEC_PRE_EARN_DRIFT_v1.json"
PE_SHA = ROOT / "docs" / "research" / "pre_earn" / "SPEC_PRE_EARN_DRIFT_v1.sha256"
DATA = ROOT / "data" / "research" / "pre_earn_drift_v1"
RAW = DATA / "raw"
MANIFEST = DATA / "MANIFEST.json"
OUT = ROOT / "reports" / "research" / "alpha_scan_v2" / "run_v1"
TRIAL = engine.TRIAL
MIN_TICKERS = pe.MIN_TICKERS        # >= 5,000 tickers per session (tests lower it for small synthetic markets)
MESSAGE_CHARS = 300
RUNTIME_KEYS = ("python_version", "numpy_version")      # enforced against the CODE-FREEZE; platform is report-only
sha_file = gates.sha_file


class OutputScanError(RuntimeError):
    """An artefact failed the D1 output scan; it was not written."""


def lock_path() -> Path:
    return OUT.with_name(f"{OUT.name}.lock")


class Terminated(BaseException):
    """SIGTERM or SIGHUP while the run holds its lock, raised so the failure record is written."""


def _ignore_termination() -> None:
    for s in (signal.SIGTERM, signal.SIGHUP):
        with contextlib.suppress(Exception):
            signal.signal(s, signal.SIG_IGN)


def _raise_terminated(signum, _frame):
    _ignore_termination()
    raise Terminated(signal.Signals(signum).name)


@contextlib.contextmanager
def termination_raises():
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


def _finite(value):
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(v) for v in value]
    if isinstance(value, (float, np.floating)) and not np.isfinite(value):
        return None
    return value


def _dump(value) -> str:
    return json.dumps(_finite(value), indent=1, default=_json_default, allow_nan=False) + "\n"


def _csv(rows: list[dict], columns) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(columns))
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.partial")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def scanned_write(path: Path, text: str) -> None:
    """Write only an artefact that passes the D1 scan (no raw or price key, no row dated in the scope)."""
    problems = engine.scan_text(path.name, text)
    if problems:
        raise OutputScanError(f"{path.name} failed the D1 output scan ({len(problems)} problems); not written")
    atomic_write(path, text)


# ------------------------------------------------------------------------------------------------ gates


def gate(rows: list[dict] | None = None) -> dict:
    """All checks before any bar is read; returns the verified run context or raises SystemExit."""
    digest, spec = gates.frozen_spec(SPEC, SHA)
    if OUT.exists():
        raise SystemExit(f"refused: {OUT.name}/ exists; the study runs once")
    if rows is None:
        from src.research import experiment_registry as registry
        rows = registry.read_registry()
    if engine.named(rows, engine.RUN_STARTED, None):
        raise SystemExit(f"refused: a {engine.RUN_STARTED} row exists; the study runs once")
    engine.require_registrations(rows, digest)
    if [r for r in rows if r.get("event_type") in ("experiment_outcome", "experiment_disposition")
            and r.get("strategy_id") == TRIAL]:
        raise SystemExit(f"refused: an outcome is already recorded for {TRIAL}")
    freezes = engine.named(rows, engine.CODE_FREEZE)
    if not freezes:
        raise SystemExit(f"refused: no {engine.CODE_FREEZE} research_decision")
    if len(freezes) != 1:
        raise SystemExit(f"refused: {len(freezes)} {engine.CODE_FREEZE} decisions; expected exactly one")
    payload = freezes[0].get("payload") or {}
    if payload.get("spec_sha256") != digest or freezes[0].get("spec_sha256") != digest:
        raise SystemExit(f"refused: {engine.CODE_FREEZE} was recorded for another spec hash")
    current = engine.code_sha256(CODE_ROOT)
    pinned = payload.get("code_sha256") or {}
    if pinned != current:
        changed = sorted(k for k in set(pinned) | set(current) if pinned.get(k) != current.get(k))
        raise SystemExit(f"refused: code differs from {engine.CODE_FREEZE}: {changed}")
    now = gates.runtime()
    for key in RUNTIME_KEYS:
        if payload.get(key) is None or payload.get(key) != now[key]:
            raise SystemExit(f"refused: {key} differs from {engine.CODE_FREEZE} (frozen {payload.get(key)!r}, "
                             f"now {now[key]!r})")
    pe_digest, _ = gates.frozen_spec(PE_SPEC, PE_SHA)
    manifest_sha = gates.receipt_manifest(rows, pe_digest)
    engine.check_spec(spec, pe_digest, manifest_sha)
    admission = engine.matching_admission(rows, manifest_sha, pinned, current)
    if admission is None:
        raise SystemExit(f"refused: no {engine.ADMISSION_PASSED} for the receipt manifest whose code map equals the "
                         f"{engine.CODE_FREEZE} pins and the current files")
    if payload.get("admission_event_id") != admission.get("event_id"):
        raise SystemExit(f"refused: {engine.CODE_FREEZE} names another admission event than the matching "
                         f"{engine.ADMISSION_PASSED}")
    if (spec.get("admission") or {}).get("event_id") != admission.get("event_id"):
        raise SystemExit(f"refused: the frozen spec names another admission event than the matching "
                         f"{engine.ADMISSION_PASSED}")
    adm = admission.get("payload") or {}
    for key in RUNTIME_KEYS:
        if adm.get(key) is None or adm.get(key) != now[key]:
            raise SystemExit(f"refused: {key} differs from {engine.ADMISSION_PASSED} (admitted {adm.get(key)!r}, "
                             f"now {now[key]!r})")
    if not isinstance(adm.get("n"), int) or not isinstance(adm.get("block_counts"), list):
        raise SystemExit(f"refused: {engine.ADMISSION_PASSED} carries no admitted n and block counts")
    from src.data_acquisition import protected
    protected.assert_permitted("US-STOCKS", engine.FIRST, engine.LAST)
    files = gates.verify_manifest(ROOT, RAW, MANIFEST, manifest_sha, pe_digest)
    n_run, n_reg = engine.registration_counts(rows)
    sr_var = (spec.get("statistics") or {}).get("dsr_sr_var")
    return {"spec_sha256": digest, "spec": spec, "files": files, "manifest_sha256": manifest_sha,
            "pre_earn_spec_sha256": pe_digest, "code_sha256": current,
            "code_freeze_event_id": freezes[0].get("event_id"), "admission_event_id": admission.get("event_id"),
            "n_trials_run": n_run, "n_trials_registration": n_reg,
            "expected_events": (adm["n"], [int(x) for x in adm["block_counts"]]),
            "sr_var": float(sr_var) if sr_var is not None else None}


def run_started_event(ctx: dict, started_utc: str) -> dict:
    payload = {"spec_sha256": ctx["spec_sha256"], "trial": TRIAL, "sleeve": "A",
               "code_freeze_event_id": ctx["code_freeze_event_id"],
               "admission_event_id": ctx["admission_event_id"], "manifest_sha256": ctx["manifest_sha256"],
               **gates.runtime(), "started_utc": started_utc}
    return {"event_id": gates.canonical_sha({"event": "research_decision", "name": engine.RUN_STARTED,
                                             "spec": ctx["spec_sha256"]}),
            "event_type": "research_decision", "name": engine.RUN_STARTED, "strategy_id": engine.STUDY,
            "spec_sha256": ctx["spec_sha256"], "recorded_at": started_utc, "status": "RUN_STARTED",
            "payload": payload, "payload_sha256": gates.canonical_sha(payload),
            "source": "scripts/research/alpha_scan_v2_run.py", "broker_execution_enabled": False}


# ------------------------------------------------------------------------------------------------ outputs


def write_outputs(out: dict, run_dir: Path, provenance: dict) -> dict:
    """The ledgers, then RESULT.json; each scanned before it is written. Then the whole folder is scanned again."""
    run_dir.mkdir(parents=True, exist_ok=True)
    scanned_write(run_dir / "EVENT_LEDGER.csv", _csv(out["ledger"], engine.LEDGER_COLUMNS))
    scanned_write(run_dir / "TWIN_LEDGER.csv", _csv(out["twin_ledger"], engine.TWIN_COLUMNS))
    scanned_write(run_dir / "CALENDAR_DAILY.csv", _csv(out["calendar_rows"], engine.CALENDAR_COLUMNS))
    scanned_write(run_dir / "RESULT.json", _dump({**provenance, **out["result"]}))
    check = engine.scan_dir(run_dir)
    atomic_write(run_dir / "OUTPUT_SCAN.json", _dump(check))
    if not check["pass"]:
        raise OutputScanError(f"the run folder failed the D1 output scan ({len(check['problems'])} problems)")
    return check


def write_failure(path: Path, stage: str, exc: BaseException) -> None:
    record = {"stage": stage, "exception_class": type(exc).__name__, "message": gates.safe_message(exc, MESSAGE_CHARS),
              "message_note": f"every decimal number masked; at most {MESSAGE_CHARS} characters",
              "failed_utc": _now(), "consumed": "the single run is consumed; nothing retries automatically"}
    try:
        atomic_write(path, json.dumps(record, indent=1) + "\n")
    except Exception as write_error:
        print(f"{path.name} could not be written ({type(write_error).__name__})", file=sys.stderr)


def run(rows: list[dict] | None = None) -> int:
    lock = lock_path()
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("refused: another alpha_scan_v2_run is in progress; nothing was read or recorded") from None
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
        raise SystemExit(f"refused: {engine.RUN_STARTED} was not appended (one exists for this spec); no data was read")
    stage, created = "create_output", False
    try:
        provenance = {"spec_sha256": ctx["spec_sha256"], "manifest_sha256": ctx["manifest_sha256"],
                      "pre_earn_spec_sha256": ctx["pre_earn_spec_sha256"], "code_sha256": ctx["code_sha256"],
                      "code_freeze_event_id": ctx["code_freeze_event_id"],
                      "admission_event_id": ctx["admission_event_id"], "run_started_event_id": event["event_id"],
                      **gates.runtime(), "started_utc": started, "synthetic": False,
                      "data_label": "PRE-EARN snapshot (receipt row 2322), reused, exploratory; 2026-H1 under D1"}
        OUT.mkdir(parents=True, exist_ok=False)
        created = True
        scanned_write(OUT / "RUN_STARTED.json", _dump({**provenance, "registry_event": event}))
        stage = "load_data"
        bundle = engine.load_raw_dir(RAW, engine.FIRST, engine.LAST, files=ctx["files"], min_tickers=MIN_TICKERS)
        stage = "evaluation"          # study() checks the event set first and raises EventSetMismatch before any return
        out = engine.study(bundle, n_trials_run=ctx["n_trials_run"], n_trials_registration=ctx["n_trials_registration"],
                           sr_var=ctx["sr_var"], expected_events=ctx["expected_events"])
        stage = "write_outputs"
        write_outputs(out, OUT, {**provenance, "written_utc": _now()})
        stage = "print_headline"
        print(_dump(out["result"]["headline"]))
    except BaseException as exc:
        _ignore_termination()
        if isinstance(exc, engine.EventSetMismatch):
            stage = "event_set_check"
        if created:
            write_failure(OUT / "RUN_FAILED.json", stage, exc)
        else:
            beside = OUT.with_name(f"RUN_FAILED_{os.getpid()}.json")
            write_failure(beside, stage, exc)
            with contextlib.suppress(Exception):
                print(f"run failed at stage {stage} ({type(exc).__name__}); the failure record is {beside.name}",
                      file=sys.stderr)
        raise
    return 0


# ------------------------------------------------------------------------------------------------ synthetic market

NEWS_ITEMS = ("8.01", "7.01,9.01", "1.01", "5.02", "8.01,9.01", "2.03", "5.07", "1.01,9.01")
NEWS_TIMES = ((8, 0), (12, 0), (15, 49), (15, 50), (16, 30), (18, 0))
SICS = ("3674", "3672", "7372", "7370", "2834", "2836", "5812", "4911")


def ticker_names(n: int) -> list[str]:
    """Bare synthetic tickers (W + three letters), none in a protected family."""
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    out = []
    for a in letters:
        for b in letters:
            for c in letters:
                name = "W" + a + b + c
                if name.upper() not in engine.protected.INSTRUMENT_FAMILY:
                    out.append(name)
                if len(out) == n:
                    return out
    return out


def _utc_text(day: date, hour: int, minute: int) -> str:
    return datetime.fromtimestamp(pe.et_ms(day, hour, minute) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def synthetic_raw(*, n_firms: int = 420, drift_bps: float = 0.0, seed: int = 7, first: date = engine.FIRST,
                  last: date = engine.LAST, news_per_firm: int = 8) -> dict:
    """Generated payloads in the acquisition layout. Each firm files quarterly item 2.02 8-Ks (91-day cycle, so last
    year's report date + 364 is this year's) and `news_per_firm` news 8-Ks at random times (15:49, 15:50, after the
    close, weekends, a missing acceptance time, old and missing report dates, item 4.02, offering and merger forms).
    A news 8-K moves the stock on its d0 (+5..10% with probability 0.55, -5..10% with 0.30, else noise); `drift_bps`
    is added over (d0+1, d0+21] after each positive jump. Includes ES (a protected-family root, excluded by CIK), a SIC
    6770 SPAC, a bank with 424B2s, a split, dividends, gaps, delistings, a late listing, a dual class, an ETF, a
    sub-$5 stock and an illiquid one."""
    rng = np.random.default_rng(seed)
    days = sessions(first, last)
    S = len(days)
    pos = {d: i for i, d in enumerate(days)}
    full = sessions(date(2023, 9, 1), last)
    cal = pe.Calendar(first, last)

    def on_or_after(d: date) -> date | None:
        i = bisect.bisect_left(full, d)
        return full[i] if i < len(full) else None

    def d0_of(acc_ms: int) -> int:
        return int(engine.map_sessions(np.array([acc_ms]), cal.close_ms, engine.EVENT_CUTOFF_MS)[0]) - cal.off

    month_first = sorted({min(d for d in days if (d.year, d.month) == (x.year, x.month)) for x in days})
    market = rng.normal(0.0003, 0.008, S)
    grouped = [[] for _ in range(S)]
    reference = {sd: [] for sd in month_first}
    splits, dividends, subs = [], [], {}
    stamp = [pe.et_ms(d, 0, 0) for d in days]
    names = ticker_names(n_firms)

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
        cik, ticker = 800000 + i, ("ES" if i == 0 else names[i])
        exch = "XNAS" if i % 2 else "XNYS"
        sic = "6770" if i == 3 else ("6022" if i % 25 == 1 else SICS[i % len(SICS)])
        price0 = 3.0 if i % 37 == 5 else float(rng.uniform(15, 120))
        dv = 2e6 if i % 41 == 7 else float(rng.choice([150e6, 50e6, 12e6]))
        sigma, beta = float(rng.uniform(0.010, 0.022)), float(rng.uniform(0.8, 1.2))
        after_close = i % 2 == 0
        extra, div = np.zeros(S), np.zeros(S)
        filings = []          # (form, items, report date text, acceptance text, filing date)
        base = date(2023, 9, 4) + timedelta(days=int(rng.integers(0, 91)))
        k = 0
        while True:
            rd = on_or_after(base + timedelta(days=91 * k))
            k += 1
            if rd is None:
                break
            hh, mm = (16, 5) if after_close else (7, 30)
            filings.append(("8-K", "2.02,9.01", rd.isoformat(), _utc_text(rd, hh, mm), rd))
            q = on_or_after(rd + timedelta(days=5))
            if q:
                filings.append(("10-Q", "", rd.isoformat(), _utc_text(q, 17, 0), q))
            if rd in pos:
                react = pos[rd] + (1 if after_close else 0)
                if react < S:
                    extra[react] += rng.normal(0, 0.04)
            if i % 4 == 0:
                ex = on_or_after(rd + timedelta(days=20))
                if ex in pos:
                    div[pos[ex]] += 0.2
                    dividends.append({"ticker": ticker, "ex_dividend_date": ex.isoformat(), "cash_amount": 0.2,
                                      "dividend_type": "CD", "currency": "USD", "frequency": 4,
                                      "declaration_date": (ex - timedelta(days=12)).isoformat()})
            if i % 25 == 1 and rd in pos:                       # a bank's structured-note 424B2s: neither news nor deal
                filings.append(("424B2", "", "", _utc_text(rd, 10, 0), rd))
        for _ in range(news_per_firm):
            t = int(rng.integers(24, S - 1))
            day, (hh, mm) = days[t], NEWS_TIMES[int(rng.integers(len(NEWS_TIMES)))]
            if rng.random() < 0.05:                           # a weekend acceptance rolls to Monday
                day, (hh, mm) = day + timedelta(days=5 - day.weekday()), (10, 0)
            if rng.random() < 0.03:                           # no acceptanceDateTime: 17:30 ET on the filing date
                acc_text, acc_ms = "", pe.et_ms(day, 17, 30)
            else:
                acc_text, acc_ms = _utc_text(day, hh, mm), pe.et_ms(day, hh, mm)
            d0 = d0_of(acc_ms)
            if d0 >= S:
                continue
            u = rng.random()
            rep = "" if u < 0.04 else (days[max(d0 - 3, 0)].isoformat() if u < 0.10 else day.isoformat())
            items = "4.02" if rng.random() < 0.03 else NEWS_ITEMS[int(rng.integers(len(NEWS_ITEMS)))]
            filings.append(("8-K", items, rep, acc_text, day))
            v = rng.random()
            jump = (float(rng.uniform(0.05, 0.10)) if v < 0.55 else
                    (-float(rng.uniform(0.05, 0.10)) if v < 0.85 else float(rng.normal(0, 0.01))))
            extra[d0] += jump
            if jump > 0.03 and drift_bps:
                extra[d0 + 2:min(d0 + 22, S)] += drift_bps / 20 / 1e4
            if rng.random() < 0.04:
                filings.append(("424B5", "", "", _utc_text(days[t], 8, 30), days[t]))
            if rng.random() < 0.04 and i % 31 == 2:
                filings.append(("424B2", "", "", _utc_text(days[t], 8, 45), days[t]))
            if "1.01" in items and rng.random() < 0.3:
                m = days[max(t - 10, 0)]
                filings.append(("PREM14A", "", "", _utc_text(m, 9, 0), m))
            if rng.random() < 0.05:
                a = on_or_after(day + timedelta(days=3))
                if a:
                    filings.append(("8-K/A", items, rep, _utc_text(a, 9, 0), a))
            if rng.random() < 0.2:
                filings.append(("4", "", "", _utc_text(days[t], 18, 30), days[t]))
        r = beta * market + sigma * rng.normal(0, 1, S) + extra
        close = np.empty(S)
        prev = price0
        split_t = S // 2 if i == 9 else -1
        for t in range(S):
            prev = max(prev * (1 + r[t]) - div[t], 0.5)
            if t == split_t:
                prev /= 2
            close[t] = prev
        if split_t >= 0:
            splits.append({"ticker": ticker, "execution_date": days[split_t].isoformat(), "split_from": 1, "split_to": 2})
        start = 100 if i == 25 else 0
        end = int(rng.integers(S // 3, S - 5)) if i % 61 == 17 else S
        alive = np.zeros(S, bool)
        alive[start:end] = True
        if i % 53 == 13:
            alive &= rng.random(S) > 0.04                     # sporadic missing bars (halts and gaps)
        add_bars(ticker, close, dv, alive, sigma)
        ref = {"ticker": ticker, "type": "CS", "primary_exchange": exch, "cik": str(cik) if i % 3 else f"{cik:010d}",
               "active": True, "composite_figi": f"BBG{cik:09d}", "share_class_figi": f"BBS{cik:09d}"}
        for sd in month_first:
            if start <= pos[sd] < end:
                reference[sd].append(dict(ref))
        if i == 21:
            add_bars(ticker + ".B", close * 1.01, dv / 10, alive, sigma)
            for sd in month_first:
                reference[sd].append({**ref, "ticker": ticker + ".B", "share_class_figi": f"BBT{cik:09d}"})
        cols = {"accessionNumber": [], "filingDate": [], "reportDate": [], "acceptanceDateTime": [], "form": [],
                "items": []}
        older = {key: [] for key in cols}
        for n, (form, items, rep, acc, fdate) in enumerate(sorted(filings, key=lambda x: x[4], reverse=True)):
            if fdate > last:
                continue
            target = older if (i % 13 == 2 and fdate < date(2024, 6, 1)) else cols
            for key, val in (("accessionNumber", f"{cik:010d}-{n:06d}"), ("filingDate", fdate.isoformat()),
                             ("reportDate", rep), ("acceptanceDateTime", acc), ("form", form), ("items", items)):
                target[key].append(val)
        subs[cik] = {"cik": f"{cik:010d}", "sic": sic, "sicDescription": "synthetic", "entityType": "operating",
                     "recent": cols, "older": [older] if older["form"] else []}
    etf = np.cumprod(1 + market) * 50
    add_bars("WETF", etf, 500e6, np.ones(S, bool), 0.008)
    for sd in month_first:
        reference[sd].append({"ticker": "WETF", "type": "ETF", "primary_exchange": "XNAS", "cik": "", "active": True})
    payloads = {d: {"status": "OK", "resultsCount": len(grouped[t]), "adjusted": False,
                    "requested_session": d.isoformat(), "results": grouped[t]} for t, d in enumerate(days)}
    return {"first": first, "last": last, "grouped": payloads, "reference": reference, "splits": splits,
            "dividends": dividends, "submissions": subs}


def bundle_from_raw(raw: dict, last: date | None = None) -> engine.Bundle:
    """The engine's bundle from in-memory payloads, optionally cut at `last` (bars and snapshots only; EDGAR whole)."""
    last = last or raw["last"]
    return engine.build_bundle(first=raw["first"], last=last,
                               grouped=sorted((d, p) for d, p in raw["grouped"].items() if d <= last),
                               reference={d: v for d, v in raw["reference"].items() if d <= last},
                               splits=raw["splits"], dividends=raw["dividends"],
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


def expected_events_of(bundle: engine.Bundle) -> tuple[int, list[int]]:
    """Synthetic self-test only: the event set from a counts-only scan of the same bundle (the real run takes it from
    the admission decision)."""
    ev = engine.Scan(bundle, counts_only=True).events()
    return len(ev["long"]), [int(x) for x in ev["block_counts"]]


def selftest(work: Path, *, n_firms: int = 420, drift_bps: float = 300.0, seed: int = 7,
             draws: int = engine.BOOT_DRAWS) -> dict:
    """Full pipeline on generated data in `work` (raw files, loader, study, writers, scanner). No gate, no real data."""
    raw = synthetic_raw(n_firms=n_firms, drift_bps=drift_bps, seed=seed)
    write_raw(raw, work / "raw")
    bundle = engine.load_raw_dir(work / "raw", raw["first"], raw["last"], min_tickers=1)
    out = engine.study(bundle, n_trials_run=1, n_trials_registration=1, draws=draws,
                       expected_events=expected_events_of(bundle))
    check = write_outputs(out, work / "run_v1", {"synthetic": True, "drift_bps": drift_bps, "seed": seed,
                                                 "firms": n_firms})
    out["output_scan"] = check
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--synthetic-selftest", action="store_true", help="generated data in a temporary folder; no gate")
    ap.add_argument("--drift-bps", type=float, default=300.0)
    ap.add_argument("--firms", type=int, default=420)
    args = ap.parse_args()
    if args.synthetic_selftest:
        with tempfile.TemporaryDirectory() as tmp:
            out = selftest(Path(tmp), n_firms=args.firms, drift_bps=args.drift_bps)
        print(_dump({"SYNTHETIC_SELFTEST": True, "drift_bps": args.drift_bps, **out["result"]["headline"],
                     "output_scan_pass": out["output_scan"]["pass"]}))
        return 0
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
