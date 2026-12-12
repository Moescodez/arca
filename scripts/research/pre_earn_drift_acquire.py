"""PRE-EARN-DRIFT v1: snapshot Massive stock bars and reference data, and SEC EDGAR 8-K data. Download only.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/pre_earn_drift_acquire.py --plan   # gates only, no request
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/pre_earn_drift_acquire.py          # resumable download

Refuses before any request unless:
- the frozen spec exists and its sha256 matches the recorded file;
- the registry holds, with that spec hash: the owner-approval decision, the T1 registration and the dataset
  acquisition registration;
- `protected.assert_permitted` allows US stocks over the spec's window (nothing after its last session is requested).

Stops, without caching the bad day, if the pinned first session is not served, if any NYSE session returns fewer than
5,000 tickers, or if a weekday outside the holiday list is empty. EDGAR filings dated after the last session, and
current-state metadata, are stripped before writing. It computes no return and prints no price. Files go to
data/research/pre_earn_drift_v1/raw/ (gitignored) with a sha256 manifest, and one dataset_acquisition_receipt is
appended to the registry when the snapshot is complete. Keys and the SEC identity come from .env, never printed.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import http.client
import json
import re
import shutil
import sys
import time
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.data_acquisition import protected  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402
from src.research.pre_earn_calendar import sessions  # noqa: E402

DOC = ROOT / "docs" / "research" / "pre_earn"
SPEC = DOC / "SPEC_PRE_EARN_DRIFT_v1.json"
SHA = DOC / "SPEC_PRE_EARN_DRIFT_v1.sha256"
OUT = ROOT / "data" / "research" / "pre_earn_drift_v1" / "raw"
TRIAL = "PRE-EARN-DRIFT-v1-T1-ALL"
APPROVAL = "PRE-EARN-DRIFT-v1-OWNER-APPROVAL"
ACQ = "DATA-MASSIVE-EDGAR-PRE-EARN-DRIFT-v1"
EDGAR_FROM = "2023-09-01"
BASE = "https://api.massive.com"
MIN_FREE_GB = 5.0
MIN_TICKERS = 5000
MASSIVE_INTERVAL_S = 12.5      # the plan allows about 5 requests a minute (429 seen 2026-12-02 at 4 parallel-free calls)
_last_massive = 0.0
KEEP_SUBMISSION_FIELDS = ("cik", "sic", "sicDescription", "entityType", "stateOfIncorporation", "fiscalYearEnd")
CONTENT_RANGE = re.compile(r"bytes (\d+)-(\d+)/(\d+)")


def sha_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def gate(rows: list[dict] | None = None) -> tuple[str, date, date]:
    """Return (spec hash, first session, last session) or stop before any request."""
    if not SPEC.exists() or not SHA.exists():
        raise SystemExit("refused: the spec is not frozen (run pre_earn_drift_freeze.py --write after owner approval)")
    digest = sha_file(SPEC)
    if digest != SHA.read_text().split()[0]:
        raise SystemExit("refused: spec hash differs from the recorded sha256")
    spec = json.loads(SPEC.read_text())
    rows = registry.read_registry() if rows is None else rows
    approval = [r for r in rows if r.get("event_type") == "research_decision" and r.get("name") == APPROVAL
                and r.get("spec_sha256") == digest]
    if not approval:
        raise SystemExit(f"refused: no {APPROVAL} with this spec hash")
    regs = [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == TRIAL]
    if not regs or any(r.get("spec_sha256") != digest for r in regs):
        raise SystemExit(f"refused: {TRIAL} is not registered with this spec hash")
    acq = [r for r in rows if r.get("event_type") == "dataset_acquisition_registration" and r.get("name") == ACQ
           and r.get("payload", {}).get("spec_sha256") == digest]
    if not acq:
        raise SystemExit(f"refused: {ACQ} is not registered with this spec hash")
    first = date.fromisoformat(spec["data"]["first_session"])
    last = date.fromisoformat(spec["data"]["last_session"])
    protected.assert_permitted("US-STOCKS", first, last)
    return digest, first, last


def disk_ok() -> None:
    free = shutil.disk_usage(str(ROOT)).free / 1e9
    if free < MIN_FREE_GB:
        raise SystemExit(f"stopped: {free:.1f} GB free, below {MIN_FREE_GB} GB")


def write_gz(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".partial")
    with gzip.open(tmp, "wt", encoding="utf-8") as handle:
        json.dump(payload, handle, separators=(",", ":"))
    tmp.replace(path)


def check_session(payload: dict, day: date) -> None:
    count = int(payload.get("resultsCount") or 0)
    if count < MIN_TICKERS:
        raise SystemExit(f"stopped: {day} returned {count} tickers (< {MIN_TICKERS}); not cached. Check the plan or "
                         "the holiday list")


def mget(client, url: str, params: dict) -> dict:
    """Massive GET paced to the plan's per-minute limit; a limit error waits a full minute and retries."""
    global _last_massive
    for attempt in range(6):
        wait = _last_massive + MASSIVE_INTERVAL_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_massive = time.monotonic()
        try:
            return client.get(url, params)
        except RuntimeError as exc:
            if "per-minute" not in str(exc) or attempt == 5:
                raise
            time.sleep(65)
    raise RuntimeError("unreachable")


def massive_grouped(client, day: date) -> None:
    path = OUT / "grouped_daily" / f"{day}.json.gz"
    if path.exists():
        return
    payload = mget(client, f"{BASE}/v2/aggs/grouped/locale/us/market/stocks/{day}", {"adjusted": "false", "include_otc": "false"})
    check_session(payload, day)
    payload["requested_session"] = day.isoformat()
    write_gz(path, payload)


def massive_paged(client, url: str, params: dict, dest: Path) -> None:
    if (dest / "COMPLETE").exists():
        return
    page, next_url, query = 0, url, dict(params)
    while next_url:
        disk_ok()
        payload = mget(client, next_url, query)
        page += 1
        write_gz(dest / f"page_{page:04d}.json.gz", payload)
        next_url, query = payload.get("next_url"), {}
    (dest / "COMPLETE").write_text(f"{page} pages\n")


def sec_identity() -> str:
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith("SEC_EDGAR_USER_AGENT="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("SEC_EDGAR_USER_AGENT missing in .env")


def read_available(response) -> bytes:
    """Read a body to its end and return what arrived. A transfer cut off early comes back short: http.client returns b""
    at a premature end when reading in pieces, or raises IncompleteRead. Callers compare with the declared length."""
    parts = []
    try:
        while chunk := response.read(1 << 16):
            parts.append(chunk)
    except http.client.IncompleteRead as exc:
        parts.append(exc.partial)
    return b"".join(parts)


def sec_get(ua: str, url: str) -> dict:
    """GET an SEC JSON file as gzip, and finish a cut-off transfer with byte ranges.

    On 2026-12-02 this machine's network proxy cut SEC replies off part-way: uncompressed (chunked) replies over ~140 KB on
    most tries, and gzip replies of ~300 KB on some (CIK0000886982 failed six whole-file tries in a row; 1 of 2 probes
    arrived whole). data.sec.gov serves byte ranges of the gzip file (206 with Content-Range), so the rest of a cut-off
    transfer is requested from where it stopped. gzip's CRC-32 and length trailer, then the JSON parse, check the joined
    bytes, and any mismatch fetches the whole file again. The decoded JSON is the same as an uncut download's."""
    for attempt in range(6):
        try:
            body, total, ranges = b"", 0, 0
            while True:
                headers = {"User-Agent": ua, "Accept-Encoding": "gzip"}
                if body:
                    ranges += 1
                    if ranges > 30:
                        raise ValueError("30 range requests did not finish the transfer")
                    headers["Range"] = f"bytes={len(body)}-"
                    time.sleep(0.2)
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as response:
                    encoding = response.headers.get("Content-Encoding")
                    if not body:
                        length = response.headers.get("Content-Length")
                        if encoding != "gzip" or length is None:   # no declared length: the parse checks completeness
                            raw = read_available(response)
                            return json.loads(gzip.decompress(raw) if encoding == "gzip" else raw)
                        total = int(length)
                        body = read_available(response)
                    else:
                        got = CONTENT_RANGE.fullmatch(response.headers.get("Content-Range") or "")
                        if response.status != 206 or encoding != "gzip" or not got:
                            raise ValueError(f"range not served: status {response.status}, encoding {encoding}")
                        if int(got[1]) != len(body) or int(got[3]) != total:
                            raise ValueError(f"range reply for another offset or file: {got[0]}")
                        before = len(body)
                        body += read_available(response)
                        if len(body) == before:
                            raise ValueError("range reply carried no bytes")
                if len(body) >= total:
                    break
                print(f"SEC transfer cut at {len(body)}/{total} bytes: {url.rsplit('/', 1)[-1]}; requesting the rest",
                      flush=True)
            if len(body) != total:
                raise ValueError(f"{len(body)} bytes for a {total}-byte file")
            return json.loads(gzip.decompress(body))   # raises if the CRC-32 or length trailer does not match
        except Exception:  # noqa: BLE001 - retry transport and integrity errors, then fail loudly
            if attempt == 5:
                raise
            time.sleep(min(5 * 2 ** attempt, 120))
    raise RuntimeError("unreachable")


def strip_filings(block: dict, last: date) -> dict:
    """Keep only filings dated on or before `last` (columnar EDGAR arrays); drop later ones."""
    dates = block.get("filingDate", [])
    keep = [i for i, d in enumerate(dates) if d <= last.isoformat()]
    return {k: [v[i] for i in keep] for k, v in block.items() if isinstance(v, list) and len(v) == len(dates)}


def strip_submissions(main: dict, extra: list[dict], last: date) -> dict:
    return {**{k: main.get(k) for k in KEEP_SUBMISSION_FIELDS},
            "recent": strip_filings(main.get("filings", {}).get("recent", {}), last),
            "older": [strip_filings(x, last) for x in extra]}


def edgar_submissions(ua: str, cik: str, last: date) -> None:
    path = OUT / "edgar_submissions" / f"CIK{cik}.json.gz"
    if path.exists():
        return
    main = sec_get(ua, f"https://data.sec.gov/submissions/CIK{cik}.json")
    time.sleep(0.2)
    extra = []
    recent_dates = main.get("filings", {}).get("recent", {}).get("filingDate", [])
    if recent_dates and min(recent_dates) > EDGAR_FROM:
        for f in main.get("filings", {}).get("files", []):
            if f.get("filingTo", "9999") >= EDGAR_FROM:
                extra.append(sec_get(ua, f"https://data.sec.gov/submissions/{f['name']}"))
                time.sleep(0.2)
    write_gz(path, strip_submissions(main, extra, last))


def ciks_from_reference() -> list[str]:
    ciks = set()
    for page in sorted((OUT / "reference_tickers").rglob("page_*.json.gz")):
        with gzip.open(page, "rt") as handle:
            for row in json.load(handle).get("results", []):
                if row.get("type") == "CS" and row.get("cik"):
                    ciks.add(str(row["cik"]).zfill(10))
    return sorted(ciks)


STAGES = ("reference", "grouped", "splits", "dividends", "edgar", "manifest")


def incomplete(days: list[date], ciks: list[str]) -> list[str]:
    """Everything the manifest needs; an empty list means the snapshot is complete."""
    gaps = [f"grouped {d}" for d in days if not (OUT / "grouped_daily" / f"{d}.json.gz").exists()]
    months = sorted({d.replace(day=1) for d in days})
    for m in months:
        first_day = next(d for d in days if d >= m)
        if not (OUT / "reference_tickers" / first_day.isoformat() / "COMPLETE").exists():
            gaps.append(f"reference {first_day}")
    gaps += [f"{name} pages" for name in ("splits", "dividends") if not (OUT / name / "COMPLETE").exists()]
    gaps += [f"edgar {c}" for c in ciks if not (OUT / "edgar_submissions" / f"CIK{c}.json.gz").exists()]
    return gaps


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true", help="run the gates and print the plan; send no request")
    ap.add_argument("--stages", default=",".join(STAGES),
                    help="comma list of " + ",".join(STAGES) + ". Massive stages must not run in two processes at once "
                         "(per-minute limit); edgar may run beside them once reference is complete")
    args = ap.parse_args()
    stages = [x.strip() for x in args.stages.split(",") if x.strip()]
    if set(stages) - set(STAGES):
        raise SystemExit(f"unknown stage(s): {sorted(set(stages) - set(STAGES))}")
    digest, first, last = gate()
    # The snapshot closes with its receipt. A second manifest would carry another created_utc, so another sha256 and a
    # second receipt, and a file downloaded afterwards would be unlisted; either makes the admission, the freeze and the
    # run refuse. So no stage runs once the receipt exists.
    if any(r.get("event_type") == "dataset_acquisition_receipt" and r.get("name") == f"{ACQ}-RECEIPT"
           for r in registry.read_registry()):
        raise SystemExit(f"refused: {ACQ}-RECEIPT already exists; the snapshot is closed. Nothing was requested or "
                         "written")
    disk_ok()
    days = sessions(first, last)
    print(json.dumps({"spec_sha256": digest, "first_session": first.isoformat(), "last_session": last.isoformat(),
                      "nyse_sessions": len(days), "stages": stages, "out": str(OUT.relative_to(ROOT))}, indent=1))
    if args.plan:
        print("plan only: no request sent")
        return 0
    client = None
    if set(stages) & {"reference", "grouped", "splits", "dividends"}:
        from src.backtest.equity_orb15_data import MassiveStocksClient  # reads the key from .env; never printed
        client = MassiveStocksClient()
    if "reference" in stages:
        for m in sorted({d.replace(day=1) for d in days}):
            day = next(d for d in days if d >= m)
            massive_paged(client, f"{BASE}/v3/reference/tickers", {"market": "stocks", "date": day.isoformat(), "limit": 1000},
                          OUT / "reference_tickers" / day.isoformat())
        print("reference tickers complete", flush=True)
    if "grouped" in stages:
        for i, day in enumerate(days, 1):
            disk_ok()
            try:
                massive_grouped(client, day)
            except RuntimeError as exc:
                if day == first:
                    raise SystemExit(f"stopped: Massive does not serve the pinned first session {first}; v2 needed") from exc
                raise
            if i % 50 == 0:
                print(f"grouped daily {i}/{len(days)}", flush=True)
    if "splits" in stages:
        massive_paged(client, f"{BASE}/v3/reference/splits",
                      {"execution_date.gte": first.isoformat(), "execution_date.lte": last.isoformat(), "limit": 1000},
                      OUT / "splits")
    if "dividends" in stages:
        massive_paged(client, f"{BASE}/v3/reference/dividends",
                      {"ex_dividend_date.gte": first.isoformat(), "ex_dividend_date.lte": last.isoformat(), "limit": 1000},
                      OUT / "dividends")
    if "edgar" in stages:
        ua = sec_identity()
        ciks = ciks_from_reference()
        if not ciks:
            raise SystemExit("no CIKs: run the reference stage first")
        for i, cik in enumerate(ciks, 1):
            disk_ok()
            edgar_submissions(ua, cik, last)
            if i % 250 == 0:
                print(f"EDGAR submissions {i}/{len(ciks)}", flush=True)
    if "manifest" not in stages:
        return 0
    ciks = ciks_from_reference()
    gaps = incomplete(days, ciks)
    if gaps:
        raise SystemExit(f"snapshot incomplete ({len(gaps)} items, e.g. {gaps[:3]}); no manifest or receipt written")
    files = {str(p.relative_to(ROOT)): sha_file(p) for p in sorted(OUT.rglob("*.json.gz"))}
    manifest = {"spec_sha256": digest, "first_session": first.isoformat(), "last_session": last.isoformat(),
                "sessions": len(days), "ciks": len(ciks), "files": len(files),
                "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "sha256": files}
    (OUT.parent / "MANIFEST.json").write_text(json.dumps(manifest, indent=1))
    manifest_sha = sha_file(OUT.parent / "MANIFEST.json")
    payload = {"acquisition": ACQ, "spec_sha256": digest, "first_session": first.isoformat(),
               "last_session": last.isoformat(), "sessions": len(days), "ciks": len(ciks), "files": len(files),
               "manifest_sha256": manifest_sha, "prices_read": False}
    registry.append_event({
        "event_id": hashlib.sha256(json.dumps({"event": "dataset_acquisition_receipt", "name": ACQ, "m": manifest_sha}).encode()).hexdigest(),
        "event_type": "dataset_acquisition_receipt", "name": f"{ACQ}-RECEIPT", "instrument": "US common stocks; SEC 8-K",
        "recorded_at": datetime.now(timezone.utc).isoformat(), "payload": payload,
        "payload_sha256": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
        "source": "scripts/research/pre_earn_drift_acquire.py", "broker_execution_enabled": False})
    print(f"snapshot complete: {len(days)} sessions {first}..{last}, {len(ciks)} CIKs, {len(files)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
