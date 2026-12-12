"""Admission-bound session iterator: stream an admitted dataset's checksummed source into replay sessions.

It reuses the canonical admission (`research_workbench.binding()` / DEVELOPMENT_BINDING.json): the binding names the
admitted source file, its sha256, the admission receipt and the ordered admitted sessions. The iterator
1. checks the protected windows and quarantine, the admission receipt hash and the source hash before yielding anything;
2. reads the gzip CSV line by line and keeps one session (at most 390 rows) in memory;
3. applies the admission's own selection rule (reports/futures/trade_first/micro_extension_v1/acquire.py `admit_frame`):
   the 09:30-15:59 ET bars of each admitted session date, columns in snapshot order plus `instrument`.
No dataset is loaded whole, converted or copied. Equality with the admitted snapshot is proven per session by
`scripts/research/verify_admitted_stream.py`, not assumed.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import os
import stat
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
ET = ZoneInfo("America/New_York")
SOURCE_COLUMNS = ("timestamp_utc", "ticker", "session_end_date", "open", "high", "low", "close", "volume", "selected_contract", "roll_event")
MAX_LINE = 4096


class AdmissionStreamError(ValueError):
    pass


def _sha(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def _safe_path(name: str) -> Path:
    from src.data_acquisition.core import assert_not_quarantined
    path = (ROOT / name).absolute()
    assert_not_quarantined(path)
    if path.resolve() != path or not path.is_relative_to(ROOT.resolve()):
        raise AdmissionStreamError("Admission paths must be canonical, contained and free of symlinks")
    if path.is_relative_to(ROOT / "data/futures/massive"):
        raise AdmissionStreamError("mixed-partition raw store is never streamed directly")
    return path


def canonical_binding(product: str = "MNQ") -> dict[str, Any]:
    """Metadata-only authority: reuse the frozen workbench receipt, never a caller's seal."""
    from src.backtest import research_workbench as w
    from src.research.bounded_io import read_bounded_regular_file
    if product != "MNQ":
        raise AdmissionStreamError("Only the canonical MNQ development binding is supported")
    def read(path):
        return json.loads(read_bounded_regular_file(path, maximum_bytes=256_000, label="canonical admission", root=ROOT))
    receipt = read(w.NATIVE / "VERIFICATION_RECEIPT.json")
    seals = receipt["frozen_bindings"]
    if "DEVELOPMENT_BINDING.json" not in seals:
        raise AdmissionStreamError("Canonical receipt lacks the development binding seal")
    for name, digest in seals.items():
        path = _safe_path(str((w.STUDY / name).relative_to(ROOT)))
        if w.sha(path) != digest:
            raise AdmissionStreamError("Canonical study binding changed: " + name)
    return read(w.STUDY / "DEVELOPMENT_BINDING.json")[product]


def validate_binding(info: dict[str, Any], product: str) -> tuple[Path, list[str]]:
    """Authenticate metadata and exclusion lists before touching a price file."""
    from src.data_acquisition.protected import assert_permitted
    if product != "MNQ" or info.get("product") != product or info.get("backtest_permitted") is not True or info.get("status") != "ADMITTED_WITH_EXCLUSIONS":
        raise AdmissionStreamError("Development data is not admitted for backtesting")
    days = list(info.get("admitted_sessions", []))
    if not days or len(days) > 20000 or days != sorted(set(days)):
        raise AdmissionStreamError("admitted sessions must be bounded, ordered and unique")
    for day in days:
        assert_permitted(product, date.fromisoformat(day), date.fromisoformat(day))
    if info != canonical_binding(product):
        raise AdmissionStreamError("Binding differs from the canonical sealed development admission")
    warmup, evaluation = info.get("warmup_sessions", []), info.get("evaluation_sessions", [])
    if warmup + evaluation != days or set(warmup) & set(evaluation):
        raise AdmissionStreamError("Warmup and evaluation must preserve the canonical session partition")
    for key in ("source", "admission", "snapshot"):
        _safe_path(info[key])
    return _safe_path(info["source"]), days


def check_binding(info: dict[str, Any], product: str) -> tuple[Path, list[str]]:
    """Verify everything the iterator relies on, before any bar is parsed."""
    source, days = validate_binding(info, product)
    for key in ("source", "source_sha256", "admission", "admission_sha256", "admitted_sessions"):
        if not info.get(key):
            raise AdmissionStreamError(f"binding lacks {key}")
    admission = _safe_path(info["admission"])
    for p in (source, admission):
        if p.is_symlink() or not p.is_file():
            raise AdmissionStreamError(f"{p.name} must be a regular file")
    if _sha(admission) != info["admission_sha256"]:
        raise AdmissionStreamError("admission receipt hash mismatch")
    if _sha(source) != info["source_sha256"]:
        raise AdmissionStreamError("admitted source hash mismatch")
    if _sha(_safe_path(info["snapshot"])) != info["sha256"]:
        raise AdmissionStreamError("canonical snapshot hash mismatch")
    return source, days


def _frame(rows: list[list[str]], idx: dict[str, int], product: str) -> pd.DataFrame:
    utc = pd.to_datetime([r[idx["timestamp_utc"]] for r in rows], utc=True)
    f = pd.DataFrame({k: pd.to_numeric([r[idx[k]] for r in rows]) for k in ("open", "high", "low", "close", "volume")})
    f["open"], f["high"], f["low"], f["close"] = (f[k].astype("float64") for k in ("open", "high", "low", "close"))
    f["session_end_date"] = [r[idx["session_end_date"]] for r in rows]
    f["selected_contract"] = [r[idx["selected_contract"]] for r in rows]
    f["roll_event"] = [r[idx["roll_event"]] == "True" for r in rows]
    f["bar_start_utc"] = utc
    f["bar_start_et"] = utc.tz_convert("America/New_York")
    f["instrument"] = product
    return f


def admitted_sessions(info: dict[str, Any], *, product: str = "MNQ",
                      receipt: dict[str, Any] | None = None) -> Iterator[pd.DataFrame]:
    """Yield one admitted regular session at a time, in admission order. `receipt` (if given) collects counts and hashes."""
    source, days = check_binding(info, product)
    wanted, order = set(days), iter(days)
    expected = next(order, None)
    buf: list[list[str]] = []
    current = None
    rows_out = sessions_out = 0
    session_digest = hashlib.sha256()
    fd = os.open(source, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as raw, gzip.GzipFile(fileobj=raw, mode="rb") as gz:
        before = os.fstat(raw.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise AdmissionStreamError("Source must be a regular file")
        def signature(s):
            return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns
        text = io.TextIOWrapper(gz, encoding="utf-8-sig", newline="")
        header_line = text.readline(MAX_LINE + 1)
        if len(header_line) > MAX_LINE:
            raise AdmissionStreamError("source header too long")
        header = next(csv.reader([header_line], strict=True))
        idx = {k: header.index(k) for k in SOURCE_COLUMNS if k in header}
        if len(idx) != len(SOURCE_COLUMNS) or len(set(header)) != len(header):
            raise AdmissionStreamError("source lacks the admission columns")
        while True:
            line = text.readline(MAX_LINE + 1)
            if len(line) > MAX_LINE:
                raise AdmissionStreamError("source line too long")
            row = next(csv.reader([line], strict=True)) if line else None
            if row is not None and len(row) != len(header):
                raise AdmissionStreamError("Malformed source row")
            day = row[idx["session_end_date"]] if row else None
            if row is not None:
                if day not in wanted:
                    continue
                et = datetime.fromisoformat(row[idx["timestamp_utc"]]).astimezone(ET)
                if datetime.fromisoformat(row[idx["timestamp_utc"]]).tzinfo is None:
                    raise AdmissionStreamError("Explicit timestamp offset required")
                if et.date().isoformat() != day or not 570 <= et.hour * 60 + et.minute <= 959:
                    continue
            if current is not None and day != current:                    # session boundary (or end of file)
                if current != expected:
                    raise AdmissionStreamError(f"session {current} arrived out of admission order (expected {expected})")
                frame = _frame(buf, idx, product)
                if len(frame) != 390 or frame["selected_contract"].nunique() != 1:
                    raise AdmissionStreamError(f"admitted session {current} does not have 390 single-contract bars")
                from src.backtest.replay_engine import MinuteData, LAST_MINUTE
                data = MinuteData(frame)
                if data.gaps or data.minute[-1] != LAST_MINUTE:
                    raise AdmissionStreamError("Missing or degraded admitted minutes")
                session_digest.update(pd.util.hash_pandas_object(frame, index=False).values.tobytes())
                rows_out += len(frame)
                sessions_out += 1
                yield frame
                buf, expected = [], next(order, None)
            if row is None:
                break
            current = day
            if len(buf) >= 390:
                raise AdmissionStreamError("Session exceeds the 390-row memory bound")
            if row[idx["roll_event"]] not in ("True", "False") or row[idx["ticker"]] != row[idx["selected_contract"]]:
                raise AdmissionStreamError("Invalid roll flag or inconsistent contract identity")
            buf.append(row)
        # Detect replacement and in-place changes before a successful receipt can be published.
        if signature(before) != signature(os.fstat(raw.fileno())) or signature(before) != signature(source.stat()):
            raise AdmissionStreamError("Source changed during streaming")
        raw.seek(0)
        digest = hashlib.file_digest(raw, "sha256").hexdigest()
        if digest != info["source_sha256"] or signature(before) != signature(os.fstat(raw.fileno())):
            raise AdmissionStreamError("Source checksum changed during streaming")
    if expected is not None:
        raise AdmissionStreamError(f"source ended before admitted session {expected}")
    if receipt is not None:
        receipt.update({"source": info["source"], "source_sha256": info["source_sha256"], "admission_sha256": info["admission_sha256"],
                        "sessions": sessions_out, "rows": rows_out, "frames_sha256": session_digest.hexdigest()})
