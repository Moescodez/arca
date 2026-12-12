"""Durable, event-sourced paper-trading journal (M2). Offline only: no network, broker or market data.

Every state change is one event appended to a JSON-lines file:
- each row carries `seq` (1, 2, 3, ...), the previous row's checksum and its own SHA-256, so any edit, deletion,
  reorder or splice is detected on read;
- appends hold an exclusive `flock` on `<journal>.lock`, write one complete line with `os.write`, then `fsync`;
- an event is validated against the replayed state *before* it is written, so an invalid transition never
  reaches the file (`LedgerError`);
- a final line without a newline (a crash mid-write) makes reading and appending fail closed (`JournalTornTail`)
  until `quarantine_torn_tail()` is called explicitly, which moves the fragment to a sidecar file;
- state is never stored separately: `replay()` rebuilds it from the journal, so recovery is a replay.

Event times are supplied by the caller (`at_ms`), never read from the wall clock, so replays are deterministic.
"""
from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
import time
from pathlib import Path

from src.paper_execution import ledger

LOCK_TIMEOUT_S = 10.0


class JournalCorrupt(RuntimeError):
    """The chain, sequence or encoding is broken. Nothing may be appended."""


class JournalTornTail(JournalCorrupt):
    """The last line is incomplete (a crash mid-write). Quarantine it explicitly before continuing."""


def _checksum(row: dict) -> str:
    body = {k: v for k, v in row.items() if k != "checksum"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _durable_sync(fd: int) -> None:
    """On macOS plain fsync only reaches the drive's cache; F_FULLFSYNC asks the drive to persist it too."""
    if hasattr(fcntl, "F_FULLFSYNC"):
        try:
            fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
            return
        except OSError:
            pass                                            # filesystems without full-sync support
    os.fsync(fd)


def _encode(row: dict) -> bytes:
    return (json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode()


class Journal:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        self._size = -1                     # file size the cache below was built from
        self._rows: list[dict] = []
        self._state = ledger.empty()

    # ---- reading -------------------------------------------------------------------------------------------
    def _load(self) -> None:
        data = self.path.read_bytes() if self.path.exists() else b""
        if data and not data.endswith(b"\n"):
            raise JournalTornTail(f"{self.path} ends without a newline: a write was interrupted")
        rows, state, previous = [], ledger.empty(), "0" * 64
        for number, line in enumerate(data.splitlines(), start=1):
            try:
                row = json.loads(line)
            except ValueError as exc:
                raise JournalCorrupt(f"line {number} is not valid JSON") from exc
            if row.get("seq") != number:
                raise JournalCorrupt(f"line {number} has seq {row.get('seq')}")
            if row.get("previous") != previous or _checksum(row) != row.get("checksum"):
                raise JournalCorrupt(f"line {number} breaks the checksum chain")
            try:
                state = ledger.apply_in_place(state, row["event"])  # a failure discards the whole load
            except ledger.LedgerError as exc:
                raise JournalCorrupt(f"line {number} is an invalid transition: {exc}") from exc
            rows.append(row)
            previous = row["checksum"]
        self._rows, self._state, self._size = rows, state, len(data)

    def _refresh(self) -> None:
        size = self.path.stat().st_size if self.path.exists() else 0
        if size != self._size:
            self._load()                                    # another writer appended, or first read
        elif size:
            with open(self.path, "rb") as f:
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    raise JournalTornTail(f"{self.path} ends without a newline")

    def rows(self) -> list[dict]:
        self._refresh()
        return copy.deepcopy(self._rows)

    def state(self) -> dict:
        self._refresh()
        return copy.deepcopy(self._state)

    def rows_view(self) -> list[dict]:
        """The rows without a copy, for hot read paths. Read-only by contract, like `view`."""
        self._refresh()
        return self._rows

    def view(self) -> dict:
        """The current state without a copy, for hot read paths. Read-only by contract: callers must not mutate it.
        It stays a valid snapshot after later appends, because an append builds a new state and never edits this one."""
        self._refresh()
        return self._state

    def tip(self) -> tuple[int, str]:
        """(rows, checksum of the last row): changes with every append, so it keys caches of derived results."""
        self._refresh()
        return (len(self._rows), self._rows[-1]["checksum"]) if self._rows else (0, "0" * 64)

    def last_at_ms(self) -> int:
        self._refresh()
        return self._rows[-1]["at_ms"] if self._rows else 0

    def last_external_seq(self, prefix: str) -> int:
        """Highest n among event ids `<prefix><n>` (external events are journalled in order): a delivery cursor."""
        self._refresh()
        for row in reversed(self._rows):
            if row["event_id"].startswith(prefix):
                return int(row["event_id"][len(prefix):])
        return 0

    # ---- writing -------------------------------------------------------------------------------------------
    def _locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.lock_path, "a+")
        deadline = time.monotonic() + LOCK_TIMEOUT_S
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return handle
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    handle.close()
                    raise TimeoutError("journal lock not acquired; nothing written")
                time.sleep(0.01)

    def append(self, event_id: str, event: dict, *, at_ms: int) -> int:
        """Validate and durably append one event. Returns its seq. Re-sending an identical event is a no-op."""
        if not event_id or type(at_ms) is not int or at_ms < 0:
            raise ValueError("event_id and a non-negative integer at_ms are required")
        handle = self._locked()
        try:
            self._refresh()
            for row in self._rows:
                if row["event_id"] == event_id:
                    if row["event"] != event or row["at_ms"] != at_ms:
                        raise ledger.LedgerError(f"event_id {event_id} already used for a different event")
                    return row["seq"]                       # idempotent retry: nothing new is written
            if self._rows and at_ms < self._rows[-1]["at_ms"]:
                raise ledger.LedgerError("at_ms earlier than the previous event")
            new_state = ledger.apply(self._state, event)    # raises LedgerError: nothing is written
            row = {"seq": len(self._rows) + 1, "event_id": event_id, "at_ms": at_ms, "event": event,
                   "previous": self._rows[-1]["checksum"] if self._rows else "0" * 64}
            row["checksum"] = _checksum(row)
            line = _encode(row)
            created = not self.path.exists()
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                written = os.write(fd, line)
                if written != len(line):
                    raise OSError(f"short write ({written} of {len(line)} bytes)")
                _durable_sync(fd)
            finally:
                os.close(fd)
            if created:                                     # make the new directory entry durable too
                dir_fd = os.open(self.path.parent, os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            self._rows.append(row)
            self._state, self._size = new_state, self._size + len(line) if self._size >= 0 else len(line)
            return row["seq"]
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
            handle.close()

    def quarantine_torn_tail(self) -> Path | None:
        """Explicit recovery: move an incomplete last line to `<journal>.torn.<n>` and keep the valid prefix."""
        handle = self._locked()
        try:
            data = self.path.read_bytes() if self.path.exists() else b""
            if not data or data.endswith(b"\n"):
                return None
            cut = data.rfind(b"\n") + 1
            n = 1
            while (side := self.path.with_name(f"{self.path.name}.torn.{n}")).exists():
                n += 1
            side.write_bytes(data[cut:])
            with open(self.path, "r+b") as f:
                f.truncate(cut)
                f.flush()
                os.fsync(f.fileno())
            self._size = -1
            self._load()                                    # the remaining prefix must still verify
            return side
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
            handle.close()


def replay(path: Path) -> dict:
    """Rebuild state from the journal alone (recovery after a restart)."""
    return Journal(path).state()
