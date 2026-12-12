"""Shared acquisition layer for new historical data providers. It is not a second research engine: it fetches and
receipts raw provider files, and admitted outputs feed the existing catalog and replay code.

Rules every adapter inherits:
1. Permission gate. The adapter's `TERMS` must be PERMITTED (dated, with the source URL), or nothing is fetched.
2. Protected windows (`protected.assert_permitted`). Each chunk's dates are checked before its request.
3. Disk guard. The estimated size must leave `reserve_bytes` free (default 6 GiB: the paper health gate warns
   below 5 GiB and a backup needs about 0.7 GiB). There is also a per-run `max_bytes` budget.
4. Rate limit and retry. At least `min_interval_s` between requests. 429 and 5xx retry with exponential backoff,
   honouring Retry-After. Other errors stop the run.
5. Atomic, immutable raw files. Download to `.part`, check with the adapter's `check` (complete, parseable, right
   instrument), sha256, rename, then chmod 0444. A raw file is never rewritten.
6. Idempotent resume. A chunk whose receipt exists and whose file still hashes to it is skipped. A receipt whose
   file is missing or altered stops the run (corruption), and nothing is re-downloaded over it.
7. Receipts. One JSON per chunk next to the raw file: request, UTC retrieval time, HTTP status, ETag/Last-Modified,
   bytes, sha256, rows and first/last timestamps from `check`, and the adapter version. A run summary is
   appended to `ACQUISITION_LOG.jsonl`.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Protocol

from src.data_acquisition import protected

ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = ROOT / "data" / "historical"
RESERVE_BYTES = 6 * 1024 ** 3
MAX_BYTES = 512 * 1024 ** 2


class Refused(RuntimeError):
    """The acquisition was refused before the affected request. The message says why."""


@dataclass(frozen=True)
class Terms:
    provider: str
    status: str                     # PERMITTED | UNRESOLVED | PROHIBITED
    checked: str                    # ISO date the terms were read
    sources: tuple[str, ...]
    summary: str


@dataclass(frozen=True)
class Chunk:
    key: str                        # stable, filesystem-safe id, unique within the adapter
    url: str
    instrument: str
    start: date
    end: date
    params: dict = field(default_factory=dict)
    est_bytes: int = 0
    suffix: str = ".bin"


class Adapter(Protocol):
    NAME: str
    VERSION: str
    TERMS: Terms
    min_interval_s: float

    def plan(self, instrument: str, start: date, end: date) -> list[Chunk]: ...

    def check(self, raw: bytes, chunk: Chunk) -> dict: ...   # raises ValueError on a partial or wrong file


@dataclass
class Response:
    status: int
    body: bytes
    headers: dict


def http_get(url: str, params: dict, timeout: float = 60.0, headers: dict | None = None) -> Response:
    import requests
    r = requests.get(url, params=params or None, timeout=timeout,
                     headers={"User-Agent": "arca-research-acquisition/1 (private research)", **(headers or {})})
    return Response(r.status_code, r.content, {k.lower(): v for k, v in r.headers.items()})


QUARANTINE = "_quarantine"


def assert_not_quarantined(path: Path) -> None:
    """No discovery, ingestion, validation, admission, replay or backup step may touch a quarantined path. This only
    looks at the path's name: it never opens, lists or stats anything inside the quarantine."""
    if QUARANTINE in Path(path).parts:
        raise Refused(f"{path} is inside a quarantine folder: never read")


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def folder(adapter: Adapter, instrument: str) -> Path:
    return DATA_ROOT / adapter.NAME / instrument.upper()


def _fetch(adapter: Adapter, chunk: Chunk, get: Callable, sleep: Callable, retries: int = 5) -> Response:
    delay = max(adapter.min_interval_s, 1.0)
    secret = getattr(adapter, "request_secrets", None)
    extra = secret() if secret else {}                         # {"params": {...}, "headers": {...}}: never stored
    for attempt in range(retries + 1):
        try:
            if extra:
                resp = get(chunk.url, {**chunk.params, **extra.get("params", {})}, headers=extra.get("headers"))
            else:
                resp = get(chunk.url, chunk.params)
        except Exception as exc:                               # the message could carry the URL and its secrets
            if attempt < retries:                              # transient network errors back off and retry
                sleep(delay)
                delay *= 2
                continue
            raise Refused(f"{chunk.key}: request failed ({type(exc).__name__}) after {retries} retries; resume to retry") from None
        if resp.status == 200:
            return resp
        if resp.status == 429 or 500 <= resp.status < 600:
            if attempt == retries:
                break
            wait = resp.headers.get("retry-after")
            sleep(float(wait) if wait and str(wait).isdigit() else delay)
            delay *= 2
            continue
        raise Refused(f"{chunk.key}: HTTP {resp.status} (not retried)")
    raise Refused(f"{chunk.key}: still HTTP {resp.status} after {retries} retries")


def acquire(adapter: Adapter, instrument: str, start: date, end: date, *, out: Path | None = None,
            get: Callable = http_get, sleep: Callable = time.sleep, usage: Callable = shutil.disk_usage,
            reserve_bytes: int = RESERVE_BYTES, max_bytes: int = MAX_BYTES, dry_run: bool = False,
            progress: Callable | None = None) -> dict:
    if adapter.TERMS.status != "PERMITTED":
        raise Refused(f"{adapter.NAME}: terms are {adapter.TERMS.status} ({adapter.TERMS.summary}); nothing fetched")
    try:
        protected.assert_permitted(instrument, start, end)
    except protected.ProtectedWindow as exc:
        raise Refused(str(exc)) from exc
    chunks = adapter.plan(instrument, start, end)
    for c in chunks:                                            # every chunk re-checked on its own dates
        try:
            protected.assert_permitted(c.instrument, c.start, c.end)
        except protected.ProtectedWindow as exc:
            raise Refused(f"chunk {c.key}: {exc}") from exc
    out = Path(out or folder(adapter, instrument))
    assert_not_quarantined(out)
    pending, done, corrupt = [], [], []
    for c in chunks:
        raw, rec = out / "raw" / f"{c.key}{c.suffix}", out / "raw" / f"{c.key}.receipt.json"
        if rec.exists():
            receipt = json.loads(rec.read_text())
            if raw.exists() and sha256(raw.read_bytes()) == receipt["sha256"]:
                done.append(c.key)
            else:
                corrupt.append(c.key)
        else:
            pending.append(c)
    if corrupt:
        raise Refused(f"receipted files missing or altered: {corrupt}; nothing re-downloaded over them")
    estimate = sum(c.est_bytes for c in pending)
    free = usage(out if out.exists() else DATA_ROOT if DATA_ROOT.exists() else ROOT).free
    summary = {"adapter": adapter.NAME, "version": adapter.VERSION, "instrument": instrument, "start": str(start),
               "end": str(end), "chunks": len(chunks), "already_done": len(done), "pending": len(pending),
               "estimated_bytes": estimate, "free_bytes": free, "terms": asdict(adapter.TERMS)}
    if estimate > max_bytes:
        raise Refused(f"estimated {estimate / 1e6:.0f} MB exceeds this run's budget of {max_bytes / 1e6:.0f} MB")
    if free - estimate < reserve_bytes:
        raise Refused(f"estimated {estimate / 1e6:.0f} MB would leave {(free - estimate) / 1024 ** 3:.1f} GiB free, "
                      f"under the {reserve_bytes / 1024 ** 3:.0f} GiB reserve")
    if dry_run:
        return {**summary, "dry_run": True}
    (out / "raw").mkdir(parents=True, exist_ok=True)
    fetched, got = [], 0
    for i, c in enumerate(pending):
        if i:
            sleep(adapter.min_interval_s)
        resp = _fetch(adapter, c, get, sleep)
        got += len(resp.body)
        if got > max_bytes:
            raise Refused(f"run budget of {max_bytes / 1e6:.0f} MB reached at {c.key}; resume to continue")
        if usage(out).free - len(resp.body) < reserve_bytes:
            raise Refused(f"disk reserve reached at {c.key}; nothing more written")
        try:
            facts = adapter.check(resp.body, c)
        except ValueError as exc:
            raise Refused(f"{c.key}: downloaded file failed its check ({exc}); not stored") from exc
        first, last = facts.get("first"), facts.get("last")      # rows outside the request are never stored
        if (first and str(first)[:10] < c.start.isoformat()) or (last and str(last)[:10] > c.end.isoformat()):
            raise Refused(f"{c.key}: provider returned rows {first}..{last} outside the requested "
                          f"{c.start}..{c.end}; not stored")
        raw, rec = out / "raw" / f"{c.key}{c.suffix}", out / "raw" / f"{c.key}.receipt.json"
        part = raw.with_name(raw.name + ".part")
        part.write_bytes(resp.body)
        digest = sha256(part.read_bytes())
        if digest != sha256(resp.body):
            part.unlink()
            raise Refused(f"{c.key}: written bytes differ from the response")
        os.replace(part, raw)
        os.chmod(raw, 0o444)
        receipt = {"key": c.key, "url": c.url, "params": c.params, "instrument": c.instrument,
                   "start": str(c.start), "end": str(c.end),
                   "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "http_status": resp.status,
                   "etag": resp.headers.get("etag"), "last_modified": resp.headers.get("last-modified"),
                   "bytes": len(resp.body), "sha256": digest, "adapter": adapter.NAME, "adapter_version": adapter.VERSION,
                   **facts}
        tmp = rec.with_name(rec.name + ".tmp")
        tmp.write_text(json.dumps(receipt, indent=1, default=str) + "\n")
        os.replace(tmp, rec)
        os.chmod(rec, 0o444)
        fetched.append(c.key)
        if progress:
            progress(f"{len(done) + len(fetched)}/{len(chunks)} {c.key} {facts.get('rows', '?')} rows "
                     f"{len(resp.body) / 1e3:.0f} KB")
    summary.update(fetched=fetched, fetched_bytes=got, finished_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    with (out / "ACQUISITION_LOG.jsonl").open("a") as log:
        log.write(json.dumps(summary, default=str) + "\n")
    return summary


def receipts(out: Path) -> list[dict]:
    assert_not_quarantined(out)
    return [json.loads(p.read_text()) for p in sorted((Path(out) / "raw").glob("*.receipt.json"))]
