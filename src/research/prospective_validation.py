"""Prospective shadow-validation records for frozen research strategies.

Version 2 binds a registration to the canonical strategy identity, a sealed
daily snapshot ending on the last fully completed US-equity session, and a
predeclared shadow-acceptance policy. Registrations and ledgers are local and
tamper evident; they are not independently immutable and never grant trading
authority.

The original v1 manifest/ledger format remains readable and auditable. It is
deliberately ineligible for automated observation because it did not bind the
canonical implementation identity, a complete acceptance policy, or an exact
post-registration session boundary.
"""

from __future__ import annotations

import calendar
import csv
import fcntl
import hashlib
import json
import math
import os
import re
import io
import secrets
import stat
from datetime import date, datetime, time as wall_time, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo

from src.research.reliability_evidence import canonical_sha256, strategy_identity
from src.research.reliability_gate import ReliabilityThresholds
from src.research.bounded_io import read_bounded_regular_file


ROOT = Path(__file__).resolve().parents[2]
PROSPECTIVE_ROOT = ROOT / "data" / "research" / "prospective"
MANIFEST_ROOT = PROSPECTIVE_ROOT / "manifests"
LEDGER_ROOT = PROSPECTIVE_ROOT / "ledgers"

SCHEMA_VERSION_V1 = "prospective_validation_v1"
SCHEMA_VERSION_V2 = "prospective_validation_v2"
SCHEMA_VERSION = SCHEMA_VERSION_V2
SUPPORTED_SCHEMA_VERSIONS = frozenset({SCHEMA_VERSION_V1, SCHEMA_VERSION_V2})
SESSION_POLICY_VERSION = "xnys_recurring_sessions_v1"
SHADOW_POLICY_VERSION = "shadow_acceptance_policy_v2"
ET = ZoneInfo("America/New_York")
REGULAR_OPEN = wall_time(9, 30)
REGULAR_CLOSE = wall_time(16, 0)

EVENT_TYPES = {
    "registration",
    "decision",
    "abstain",
    "outage",
    "entry",
    "mark",
    "exit",
    "review",
}
TRADE_EVENT_TYPES = frozenset({"decision", "entry", "mark", "exit"})
LINKED_TRADE_EVENT_TYPES = frozenset({"entry", "mark", "exit"})
_SYMBOL = re.compile(r"[A-Z][A-Z0-9.-]{0,9}")
_HEX_64 = re.compile(r"[0-9a-f]{64}")
_TRADE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}")
MAX_MANIFEST_BYTES = 10_000_000
MAX_LEDGER_BYTES = 20_000_000
MAX_LEDGER_EVENT_BYTES = 1_000_000
MAX_SNAPSHOT_BYTES = 20_000_000
MAX_IMPLEMENTATION_BYTES = 30_000_000
MAX_MANIFEST_FILES = 512
MAX_DIRECTORY_ENTRIES = 2048
_V2_MANIFEST_REQUIRED_KEYS = {
    "schema_version",
    "stage",
    "ticker",
    "created_at",
    "observation_not_before",
    "last_fully_completed_baseline_session",
    "first_eligible_session",
    "session_calendar",
    "strategy_version",
    "strategy_sha256",
    "strategy_identity",
    "configuration_sha256",
    "configuration",
    "shadow_acceptance_policy_sha256",
    "shadow_acceptance_policy",
    "source_backtest",
    "selection_reason",
    "selection_bias_warning",
    "historically_qualified_at_registration",
    "status",
    "research_only",
    "broker_access",
    "order_authority",
    "backfill_allowed",
    "local_hash_chain_is_independently_immutable",
    "manifest_sha256",
}
_V2_MANIFEST_OPTIONAL_KEYS = {
    "supersedes_manifest_sha256",
    "supersession_reason",
}
_UNSAFE_AUTHORITY_KEYS = {
    "brokeraccess",
    "evaluationaccountauthorized",
    "externalanchorverified",
    "independentlyimmutable",
    "livetradingauthorized",
    "maycontrolbrokerorevaluationaccounts",
    "mayplaceorders",
    "orderauthority",
    "promotionauthorized",
}


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _hash(value: Any) -> str:
    return canonical_sha256(value)


def _aware_datetime(value: datetime | date | str, field: str) -> datetime:
    if isinstance(value, datetime):
        stamp = value
    elif isinstance(value, date):
        stamp = datetime.combine(value, datetime.min.time(), tzinfo=timezone.utc)
    else:
        try:
            stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{field} must be an ISO-8601 timestamp") from exc
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return stamp.astimezone(timezone.utc)


def _iso(value: datetime | date | str, field: str) -> str:
    return _aware_datetime(value, field).replace(microsecond=0).isoformat()


def _ticker(value: Any) -> str:
    symbol = str(value or "").strip().upper()
    if not _SYMBOL.fullmatch(symbol):
        raise ValueError("ticker must be a stock or ETF symbol")
    return symbol


def _unique_json_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def _strict_json_loads(payload: bytes | str) -> Any:
    value = json.loads(
        payload,
        parse_constant=lambda constant: (_ for _ in ()).throw(
            ValueError(f"invalid JSON constant: {constant}")
        ),
        object_pairs_hook=_unique_json_pairs,
    )
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, float) and not math.isfinite(item):
            raise ValueError("non-finite JSON number")
        if isinstance(item, Mapping):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return value


def _read_object(path: Path) -> dict[str, Any]:
    try:
        directory_descriptor, absolute = _open_parent_directory_nofollow(
            path, create=False
        )
    except OSError as exc:
        raise ValueError(f"prospective manifest {Path(path).name} is missing or unreadable") from exc
    descriptor: int | None = None
    try:
        try:
            descriptor = os.open(
                absolute.name,
                os.O_RDONLY
                | getattr(os, "O_NONBLOCK", 0)
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_CLOEXEC", 0),
                dir_fd=directory_descriptor,
            )
        except OSError as exc:
            raise ValueError(
                f"prospective manifest {absolute.name} is missing or unreadable"
            ) from exc
        payload, _ = _read_bounded_descriptor(
            descriptor,
            maximum_bytes=MAX_MANIFEST_BYTES,
            label=f"prospective manifest {absolute.name}",
        )
    finally:
        if descriptor is not None:
            os.close(descriptor)
        os.close(directory_descriptor)
    value = _strict_json_loads(payload)
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return value


def _open_parent_directory_nofollow(
    path: Path,
    *,
    create: bool,
) -> tuple[int, Path]:
    """Open a lexical parent from the filesystem root without following links."""
    absolute = Path(os.path.abspath(path.expanduser()))
    if not absolute.name:
        raise ValueError("a final file name is required")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    current = os.open(absolute.anchor or os.sep, flags)
    try:
        parts = absolute.parent.parts
        start = 1 if parts and parts[0] == absolute.anchor else 0
        for part in parts[start:]:
            parent = current
            try:
                current = os.open(part, flags, dir_fd=parent)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, 0o700, dir_fd=parent)
                    os.fsync(parent)
                except FileExistsError:
                    pass
                current = os.open(part, flags, dir_fd=parent)
            os.close(parent)
        return current, absolute
    except BaseException:
        os.close(current)
        raise


def _require_same_lexical_parent(
    path: Path,
    expected: os.stat_result,
) -> None:
    descriptor, _ = _open_parent_directory_nofollow(path, create=False)
    try:
        observed = os.fstat(descriptor)
        if observed.st_dev != expected.st_dev or observed.st_ino != expected.st_ino:
            raise OSError("destination parent changed during operation")
    finally:
        os.close(descriptor)


def _write_once(path: Path, payload: Mapping[str, Any]) -> None:
    encoded = (
        json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode("utf-8")
    if len(encoded) > MAX_MANIFEST_BYTES:
        raise ValueError("prospective manifest exceeds the size budget")
    directory_descriptor, absolute_path = _open_parent_directory_nofollow(
        path, create=True
    )
    file_name = absolute_path.name
    directory_identity = os.fstat(directory_descriptor)
    temporary_name: str | None = None
    temporary_identity: tuple[int, int] | None = None
    published_identity: tuple[int, int] | None = None
    published = False
    completed = False
    try:
        try:
            existing = os.stat(
                file_name,
                dir_fd=directory_descriptor,
                follow_symlinks=False,
            )
        except FileNotFoundError:
            existing = None
        if existing is not None:
            raise FileExistsError(absolute_path)
        descriptor: int | None = None
        for _ in range(16):
            candidate = f".{file_name}.{secrets.token_hex(12)}.tmp"
            try:
                descriptor = os.open(
                    candidate,
                    os.O_WRONLY
                    | os.O_CREAT
                    | os.O_EXCL
                    | getattr(os, "O_NOFOLLOW", 0)
                    | getattr(os, "O_CLOEXEC", 0),
                    0o600,
                    dir_fd=directory_descriptor,
                )
            except FileExistsError:
                continue
            temporary_name = candidate
            break
        if descriptor is None or temporary_name is None:
            raise OSError("could not allocate a temporary prospective manifest")
        created_stat = os.fstat(descriptor)
        temporary_identity = (created_stat.st_dev, created_stat.st_ino)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
            written = os.fstat(stream.fileno())
            if (
                (written.st_dev, written.st_ino) != temporary_identity
                or not stat.S_ISREG(written.st_mode)
                or written.st_size != len(encoded)
            ):
                raise OSError("temporary prospective manifest changed during write")
        verification_descriptor = os.open(
            temporary_name,
            os.O_RDONLY
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0),
            dir_fd=directory_descriptor,
        )
        try:
            observed, observed_stat = _read_bounded_descriptor(
                verification_descriptor,
                maximum_bytes=len(encoded),
                label="temporary prospective manifest",
            )
        finally:
            os.close(verification_descriptor)
        if (
            observed != encoded
            or (observed_stat.st_dev, observed_stat.st_ino) != temporary_identity
        ):
            raise OSError("temporary prospective manifest content changed")
        os.link(
            temporary_name,
            file_name,
            src_dir_fd=directory_descriptor,
            dst_dir_fd=directory_descriptor,
            follow_symlinks=False,
        )
        published = True
        published_identity = temporary_identity
        linked = os.stat(
            file_name,
            dir_fd=directory_descriptor,
            follow_symlinks=False,
        )
        if (
            (linked.st_dev, linked.st_ino) != published_identity
            or not stat.S_ISREG(linked.st_mode)
            or linked.st_size != len(encoded)
        ):
            raise OSError("published prospective manifest changed")
        os.fsync(directory_descriptor)
        current_temp = os.stat(
            temporary_name,
            dir_fd=directory_descriptor,
            follow_symlinks=False,
        )
        if (current_temp.st_dev, current_temp.st_ino) != temporary_identity:
            raise OSError("temporary prospective manifest was replaced")
        os.unlink(temporary_name, dir_fd=directory_descriptor)
        temporary_name = None
        os.fsync(directory_descriptor)
        final = os.stat(
            file_name,
            dir_fd=directory_descriptor,
            follow_symlinks=False,
        )
        if (
            (final.st_dev, final.st_ino) != published_identity
            or not stat.S_ISREG(final.st_mode)
            or final.st_size != len(encoded)
        ):
            raise OSError("published prospective manifest changed before completion")
        verification_descriptor = os.open(
            file_name,
            os.O_RDONLY
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0),
            dir_fd=directory_descriptor,
        )
        try:
            observed, observed_stat = _read_bounded_descriptor(
                verification_descriptor,
                maximum_bytes=len(encoded),
                label="published prospective manifest",
            )
        finally:
            os.close(verification_descriptor)
        if (
            observed != encoded
            or (observed_stat.st_dev, observed_stat.st_ino) != published_identity
        ):
            raise OSError("published prospective manifest content changed")
        _require_same_lexical_parent(absolute_path, directory_identity)
        completed = True
    except BaseException as original_error:
        cleanup_error: OSError | None = None
        if published and not completed:
            try:
                current = os.stat(
                    file_name,
                    dir_fd=directory_descriptor,
                    follow_symlinks=False,
                )
                if (current.st_dev, current.st_ino) == published_identity:
                    os.unlink(file_name, dir_fd=directory_descriptor)
                else:
                    cleanup_error = OSError(
                        "published prospective manifest was replaced during cleanup"
                    )
            except FileNotFoundError:
                pass
            except OSError as exc:
                cleanup_error = exc
        if temporary_name is not None:
            try:
                current = os.stat(
                    temporary_name,
                    dir_fd=directory_descriptor,
                    follow_symlinks=False,
                )
                if (current.st_dev, current.st_ino) == temporary_identity:
                    os.unlink(temporary_name, dir_fd=directory_descriptor)
                else:
                    cleanup_error = OSError(
                        "temporary prospective manifest was replaced during cleanup"
                    )
            except FileNotFoundError:
                pass
            except OSError as exc:
                cleanup_error = exc
        try:
            os.fsync(directory_descriptor)
        except OSError as exc:
            cleanup_error = exc
        if cleanup_error is not None:
            raise OSError(
                "prospective manifest publication failed and cleanup could not be confirmed"
            ) from cleanup_error
        raise original_error
    finally:
        os.close(directory_descriptor)


def _nth_weekday(year: int, month: int, weekday: int, occurrence: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (occurrence - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    last = date(year, month, calendar.monthrange(year, month)[1])
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed_fixed(day: date) -> date:
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def _easter_sunday(year: int) -> date:
    """Gregorian Easter, used only to derive the recurring Good Friday close."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def _recurring_market_holidays(year: int) -> set[date]:
    """Recurring full-day XNYS holidays; unexpected closures fail stale/closed."""
    holidays = {
        _observed_fixed(date(year, 1, 1)),
        _nth_weekday(year, 1, calendar.MONDAY, 3),
        _nth_weekday(year, 2, calendar.MONDAY, 3),
        _easter_sunday(year) - timedelta(days=2),
        _last_weekday(year, 5, calendar.MONDAY),
        _observed_fixed(date(year, 7, 4)),
        _nth_weekday(year, 9, calendar.MONDAY, 1),
        _nth_weekday(year, 11, calendar.THURSDAY, 4),
        _observed_fixed(date(year, 12, 25)),
    }
    if year >= 2022:
        holidays.add(_observed_fixed(date(year, 6, 19)))
    # A next-year New Year's Day can be observed on December 31.
    holidays.add(_observed_fixed(date(year + 1, 1, 1)))
    return {day for day in holidays if day.year == year}


def _is_market_session(day: date) -> bool:
    return day.weekday() < 5 and day not in _recurring_market_holidays(day.year)


def _session_open(day: date) -> datetime:
    return datetime.combine(day, REGULAR_OPEN, tzinfo=ET).astimezone(timezone.utc)


def _session_close(day: date) -> datetime:
    # Waiting for the standard close on early-close days is conservative and
    # avoids accepting a partial bar without a verified exchange-calendar feed.
    return datetime.combine(day, REGULAR_CLOSE, tzinfo=ET).astimezone(timezone.utc)


def _market_sessions_between(first: date, last: date) -> list[date]:
    """Return scheduled sessions in an inclusive, bounded date range."""
    if last < first:
        return []
    sessions: list[date] = []
    current = first
    while current <= last:
        if _is_market_session(current):
            sessions.append(current)
        current += timedelta(days=1)
    return sessions


def _event_session(row: Mapping[str, Any]) -> date | None:
    """Return an explicitly bound observation session, never infer one."""
    raw = row.get("session_date") or row.get("source_bar_date")
    if not raw:
        return None
    try:
        session = date.fromisoformat(str(raw))
    except ValueError:
        return None
    return session if _is_market_session(session) else None


def _session_coverage(
    manifest: Mapping[str, Any],
    rows: list[Mapping[str, Any]],
) -> dict[str, Any]:
    """Summarize only sessions explicitly memorialized in the local ledger.

    Coverage ends at the latest recorded session rather than wall-clock today.
    This prevents an audit read from manufacturing an outage while still making
    any skipped sessions between write-once observations visible.
    """
    first = manifest.get("first_eligible_session")
    if not isinstance(first, Mapping) or not first.get("session_date"):
        return {
            "first_eligible_session": None,
            "through_session": None,
            "scheduled_session_count": 0,
            "recorded_session_count": 0,
            "successful_observation_session_count": 0,
            "outage_session_count": 0,
            "missing_session_count": 0,
            "missing_sessions": [],
            "operational_completeness": None,
        }
    first_day = date.fromisoformat(str(first["session_date"]))
    covered = {
        session
        for row in rows
        if row.get("event_type") in {"decision", "abstain", "outage"}
        if (session := _event_session(row)) is not None
        and session >= first_day
    }
    if not covered:
        return {
            "first_eligible_session": first_day.isoformat(),
            "through_session": None,
            "scheduled_session_count": 0,
            "recorded_session_count": 0,
            "successful_observation_session_count": 0,
            "outage_session_count": 0,
            "missing_session_count": 0,
            "missing_sessions": [],
            "operational_completeness": None,
        }
    through = max(covered)
    scheduled = _market_sessions_between(first_day, through)
    missing = [session for session in scheduled if session not in covered]
    successful = {
        session
        for row in rows
        if row.get("event_type") in {"decision", "abstain"}
        if (session := _event_session(row)) is not None
        and first_day <= session <= through
    }
    outages = {
        session
        for row in rows
        if row.get("event_type") == "outage"
        if (session := _event_session(row)) is not None
        and first_day <= session <= through
    }
    return {
        "first_eligible_session": first_day.isoformat(),
        "through_session": through.isoformat(),
        "scheduled_session_count": len(scheduled),
        "recorded_session_count": len(covered),
        "successful_observation_session_count": len(successful),
        "outage_session_count": len(outages),
        "missing_session_count": len(missing),
        "missing_sessions": [session.isoformat() for session in missing],
        # The frozen v2 policy explicitly says source outages count against
        # completeness.  They remain recorded for auditability but cannot be
        # treated as a successful observation.
        "operational_completeness": round(len(successful) / len(scheduled), 6)
        if scheduled
        else None,
    }


def _previous_session(day: date) -> date:
    candidate = day - timedelta(days=1)
    while not _is_market_session(candidate):
        candidate -= timedelta(days=1)
    return candidate


def _last_fully_completed_session(registered_at: datetime) -> date:
    local_day = registered_at.astimezone(ET).date()
    candidate = local_day
    while not _is_market_session(candidate) or _session_close(candidate) > registered_at:
        candidate = _previous_session(candidate)
    return candidate


def _first_session_open_after(registered_at: datetime) -> tuple[date, datetime]:
    candidate = registered_at.astimezone(ET).date()
    while True:
        if _is_market_session(candidate):
            opens_at = _session_open(candidate)
            if opens_at > registered_at:
                return candidate, opens_at
        candidate += timedelta(days=1)


def _parse_snapshot_session(value: Any) -> date:
    text = str(value or "").strip()
    if not text:
        raise ValueError("sealed input snapshot contains an empty session timestamp")
    try:
        return date.fromisoformat(text)
    except ValueError:
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
        except ValueError as exc:
            raise ValueError(
                "sealed input snapshot contains an invalid session timestamp"
            ) from exc


def _snapshot_final_session(payload: bytes) -> date:
    try:
        decoded = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("sealed input snapshot is not UTF-8 CSV") from exc
    with io.StringIO(decoded, newline="") as stream:
        reader = csv.DictReader(stream)
        fields = list(reader.fieldnames or [])
        if not fields:
            raise ValueError("sealed input snapshot has no CSV header")
        date_field = next(
            (
                field
                for field in fields
                if str(field).strip().lower() in {"date", "datetime", "timestamp"}
            ),
            fields[0],
        )
        sessions = [_parse_snapshot_session(row.get(date_field)) for row in reader]
    if not sessions:
        raise ValueError("sealed input snapshot has no rows")
    if any(current <= previous for previous, current in zip(sessions, sessions[1:])):
        raise ValueError("sealed daily input sessions must be strictly increasing")
    if not _is_market_session(sessions[-1]):
        raise ValueError("sealed input snapshot final row is not a scheduled market session")
    return sessions[-1]


def _source_snapshot(
    saved: Mapping[str, Any],
    ticker: str,
    root: Path,
    *,
    expected_final_session: date,
) -> dict[str, Any]:
    snapshot = saved.get("input_snapshot")
    if not isinstance(snapshot, Mapping):
        raise ValueError("saved backtest has no sealed input snapshot")
    expected = str(snapshot.get("sha256") or "").lower()
    if not _HEX_64.fullmatch(expected):
        raise ValueError("saved input snapshot has no valid SHA-256")
    raw_path = snapshot.get("path")
    if not raw_path:
        raise ValueError("saved input snapshot has no path")
    path = Path(os.path.abspath(Path(str(raw_path)).expanduser()))
    allowed = (root / "reports" / "backtests" / ticker / "inputs").resolve()
    if not path.is_relative_to(allowed):
        raise ValueError("saved input snapshot is outside the ticker input directory")
    snapshot_bytes = read_bounded_regular_file(
        path,
        root=allowed,
        maximum_bytes=MAX_SNAPSHOT_BYTES,
        label="saved input snapshot",
    )
    observed = hashlib.sha256(snapshot_bytes).hexdigest()
    if observed != expected:
        raise ValueError("saved input snapshot checksum mismatch")
    final_session = _snapshot_final_session(snapshot_bytes)
    if final_session != expected_final_session:
        relation = "partial/future" if final_session > expected_final_session else "stale"
        raise ValueError(
            "sealed input snapshot final session must exactly equal the last fully completed "
            f"pre-registration session ({expected_final_session.isoformat()}); "
            f"observed {final_session.isoformat()} ({relation})"
        )
    return {
        "sha256": expected,
        "size_bytes": len(snapshot_bytes),
        "format": "csv",
        "path_scope": "sealed_ticker_input",
        "index_timezone": snapshot.get("index_timezone"),
        "hash_scheme": snapshot.get("data_hash_scheme"),
        "final_session": final_session.isoformat(),
    }


def _implementation_binding_issues(
    identity_manifest: Mapping[str, Any],
    *,
    root: Path,
) -> list[str]:
    """Compare the frozen implementation manifest with current local bytes.

    The saved backtest's hashes are claims until the referenced source files are
    checked.  Keeping this check generic also lets isolated tests use a minimal
    dependency set while production artifacts bind the full declared set.
    """
    frozen = identity_manifest.get("implementation_hashes")
    if (
        identity_manifest.get("implementation_hashes_complete") is not True
        or not isinstance(frozen, Mapping)
        or not frozen
    ):
        return ["implementation_hash_manifest_incomplete"]
    base = root.resolve()
    issues: list[str] = []
    for relative, expected in sorted(frozen.items()):
        name = str(relative or "").strip()
        digest = str(expected or "").strip().lower()
        if not name or not _HEX_64.fullmatch(digest):
            issues.append(f"invalid_implementation_hash:{name or '[missing]'}")
            continue
        path = Path(os.path.abspath(base / name))
        if not path.is_relative_to(base):
            issues.append(f"implementation_path_outside_root:{name}")
            continue
        try:
            source_bytes = read_bounded_regular_file(
                path,
                root=base,
                maximum_bytes=MAX_IMPLEMENTATION_BYTES,
                label=f"implementation source {name}",
            )
        except ValueError:
            issues.append(f"implementation_source_missing_or_unsafe:{name}")
            continue
        observed = hashlib.sha256(source_bytes).hexdigest()
        if observed != digest:
            issues.append(f"implementation_source_drift:{name}")
    return issues


def _current_strategy_binding_issues(
    manifest: Mapping[str, Any],
    *,
    root: Path,
) -> list[str]:
    """Verify current code and canonical rules still match an active v2."""
    identity = manifest.get("strategy_identity")
    identity_manifest = identity.get("manifest") if isinstance(identity, Mapping) else None
    if not isinstance(identity_manifest, Mapping):
        return ["strategy_identity_manifest_missing"]
    issues = _implementation_binding_issues(identity_manifest, root=root)
    ticker = str(manifest.get("ticker") or "")
    artifact = root / "data" / "research" / "companies" / ticker / "strategy_backtests.json"
    try:
        current = _read_object(artifact)
        version, digest, _ = strategy_identity(current)
    except (OSError, TypeError, ValueError):
        issues.append("canonical_strategy_artifact_unavailable")
        return sorted(set(issues))
    if version != manifest.get("strategy_version") or digest != manifest.get("strategy_sha256"):
        issues.append("canonical_strategy_identity_drift")
    return sorted(set(issues))


def _number(value: Any, field: str, *, minimum: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite number")
    result = float(value)
    if not math.isfinite(result) or result < minimum:
        raise ValueError(f"{field} must be a finite number >= {minimum:g}")
    return result


def _shadow_acceptance_policy(
    configuration: Mapping[str, Any],
    thresholds: ReliabilityThresholds,
) -> dict[str, Any]:
    if str(configuration.get("entry_rule") or "").strip().lower() != "next_open":
        raise ValueError("prospective v2 requires a frozen next_open entry rule")
    base_cost = _number(
        configuration.get("cost_bps_per_side"),
        "configuration.cost_bps_per_side",
    )
    return {
        "policy_version": SHADOW_POLICY_VERSION,
        "reliability_policy_version": thresholds.policy_version,
        "stage": "prospective_shadow_research",
        "acceptance_gates": {
            "min_calendar_days": thresholds.min_shadow_calendar_days,
            "min_trading_sessions": thresholds.min_shadow_trading_sessions,
            "min_closed_observations": thresholds.min_shadow_observations,
            "net_expectancy_r": {"operator": ">", "value": 0.0},
            "max_drawdown_pct": thresholds.max_shadow_drawdown_pct,
            "min_profit_factor": thresholds.min_shadow_profit_factor,
            "max_degradation_vs_holdout_pct": thresholds.max_shadow_degradation_pct,
            "min_operational_completeness": thresholds.min_shadow_operational_completeness,
            "calibration_required": True,
            "override_count": 0,
        },
        "integrity": {
            "prospective": True,
            "strategy_frozen": True,
            "strategy_identity_must_match": True,
            "decisions_timestamped_before_entry": True,
            "independently_immutable_ledger_required_for_acceptance": True,
            "ledger_sha256_required": True,
            "starts_after_historical_holdout": True,
            "future_dated_results_forbidden": True,
        },
        "execution": {
            "signal_information_cutoff": "prior_completed_session",
            "entry_rule": "next_open",
            "same_session_close_entry_forbidden": True,
            "same_bar_signal_and_entry_forbidden": True,
            "base_cost_bps_per_side": base_cost,
            "minimum_stress_cost_bps_per_side": thresholds.min_stress_slippage_bps_per_side,
            "cost_application": "every_entry_and_exit",
            "short_borrow_dividend_and_locate_costs_required_for_short": True,
        },
        "registration": {
            "backfill_allowed": False,
            "first_eligible_session_open_must_be_strictly_after_registration": True,
            "sealed_baseline_must_end_on_last_completed_session": True,
        },
        "outage_policy": {
            "missing_or_partial_input_action": "abstain_no_trade",
            "imputation_allowed": False,
            "outage_counts_against_operational_completeness": True,
            "unscheduled_exchange_closure_action": "fail_closed_pending_manual_calendar_review",
        },
        "no_signal_policy": {
            "timestamped_abstention_required": True,
            "counts_as_scheduled_session": True,
            "counts_as_closed_observation": False,
            "synthetic_trade_forbidden": True,
        },
        "regime_policy": {
            "required_regimes": list(thresholds.required_regimes),
            "minimum_observations_per_regime": thresholds.min_samples_per_regime,
            "assignment_timing": "causal_at_decision_time",
            "unknown_regime_action": "abstain_no_trade",
            "future_regime_relabeling_forbidden": True,
            "report_results_by_regime": True,
        },
        "authority": {
            "research_only": True,
            "broker_access": False,
            "evaluation_account_authorized": False,
            "live_trading_authorized": False,
            "human_approval_required_after_all_gates": True,
        },
    }


def build_shadow_manifest(
    ticker: str,
    saved_backtest: Mapping[str, Any],
    *,
    registered_at: datetime | date | str,
    selection_reason: str,
    root: Path = ROOT,
    supersedes_manifest_sha256: str | None = None,
    supersession_reason: str | None = None,
) -> dict[str, Any]:
    """Build a v2 manifest from one sealed, implementation-bound backtest."""
    symbol = _ticker(ticker)
    if str(saved_backtest.get("ticker") or symbol).upper() != symbol:
        raise ValueError("saved backtest ticker does not match registration ticker")
    reason = str(selection_reason or "").strip()
    if len(reason) < 20:
        raise ValueError("selection_reason must document why this candidate was chosen")
    validation = saved_backtest.get("validation")
    if not isinstance(validation, Mapping):
        raise ValueError("saved backtest lacks validation evidence")
    configuration = validation.get("configuration")
    if not isinstance(configuration, Mapping) or not configuration:
        raise ValueError("saved backtest lacks a frozen configuration")
    if list(configuration.get("tickers") or []) != [symbol]:
        raise ValueError("frozen configuration must contain exactly the registered ticker")
    if list(configuration.get("timeframes") or []) != ["1d"]:
        raise ValueError("prospective v2 observer currently requires exactly one daily timeframe")

    strategy_version, strategy_sha256, identity_manifest = strategy_identity(saved_backtest)
    if not strategy_version:
        raise ValueError("saved backtest has no complete canonical strategy identity")
    if identity_manifest.get("implementation_hashes_complete") is not True:
        raise ValueError("prospective v2 requires complete frozen implementation hashes")
    implementation_issues = _implementation_binding_issues(identity_manifest, root=root)
    if implementation_issues:
        raise ValueError(
            "prospective v2 implementation binding failed: " + ", ".join(implementation_issues)
        )

    registration = _aware_datetime(registered_at, "registered_at")
    created_at = _iso(registration, "registered_at")
    baseline_session = _last_fully_completed_session(registration)
    first_session, first_open = _first_session_open_after(registration)
    snapshot = _source_snapshot(
        saved_backtest,
        symbol,
        root,
        expected_final_session=baseline_session,
    )
    policy = _shadow_acceptance_policy(configuration, ReliabilityThresholds())
    policy_sha256 = _hash(policy)
    config_hash = _hash(configuration)
    source_backtest = {
        "sha256": _hash(saved_backtest),
        "methodology_version": saved_backtest.get("methodology_version"),
        "validation_status": saved_backtest.get("validation_status"),
        "promotion_eligible": bool(validation.get("promotion_eligible", False)),
        "sample_size": saved_backtest.get("sample_size"),
        "data_hash": validation.get("data_hash"),
        "sealed_input": snapshot,
    }
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION_V2,
        "stage": "prospective_shadow_candidate",
        "ticker": symbol,
        "created_at": created_at,
        "observation_not_before": first_open.replace(microsecond=0).isoformat(),
        "last_fully_completed_baseline_session": baseline_session.isoformat(),
        "first_eligible_session": {
            "session_date": first_session.isoformat(),
            "opens_at": first_open.replace(microsecond=0).isoformat(),
            "eligibility_rule": "regular_session_open_strictly_after_registration",
        },
        "session_calendar": {
            "market": "XNYS",
            "timezone": "America/New_York",
            "regular_open": "09:30:00",
            "regular_close": "16:00:00",
            "policy_version": SESSION_POLICY_VERSION,
            "coverage": "recurring_full_day_holidays",
            "early_or_unscheduled_closure_handling": "conservative_fail_closed",
        },
        "strategy_version": strategy_version,
        "strategy_sha256": strategy_sha256,
        "strategy_identity": {
            "version": strategy_version,
            "sha256": strategy_sha256,
            "manifest": identity_manifest,
        },
        "configuration_sha256": config_hash,
        "configuration": dict(configuration),
        "shadow_acceptance_policy_sha256": policy_sha256,
        "shadow_acceptance_policy": policy,
        "source_backtest": source_backtest,
        "selection_reason": reason,
        "selection_bias_warning": (
            "Candidate selection used already-observed historical evidence. New observations "
            "must remain separate and may not be backfilled before the first eligible session."
        ),
        "historically_qualified_at_registration": bool(
            validation.get("promotion_eligible", False)
        ),
        "status": (
            "registered_for_prospective_observation"
            if validation.get("promotion_eligible")
            else "registered_but_historical_gates_failed"
        ),
        "research_only": True,
        "broker_access": False,
        "order_authority": False,
        "backfill_allowed": False,
        "local_hash_chain_is_independently_immutable": False,
    }
    if supersedes_manifest_sha256 is not None:
        predecessor = str(supersedes_manifest_sha256).strip().lower()
        supersession = str(supersession_reason or "").strip()
        if not _HEX_64.fullmatch(predecessor):
            raise ValueError("supersedes_manifest_sha256 must be a valid SHA-256")
        if len(supersession) < 20:
            raise ValueError("supersession_reason must explain the replacement (20+ characters)")
        payload["supersedes_manifest_sha256"] = predecessor
        payload["supersession_reason"] = supersession
    elif supersession_reason:
        raise ValueError("supersession_reason requires supersedes_manifest_sha256")
    payload["manifest_sha256"] = _hash(payload)
    return payload


def _manifest_paths(base: Path) -> list[Path]:
    directory = base / "manifests"
    try:
        with os.scandir(directory) as entries:
            names: list[str] = []
            entry_count = 0
            for entry in entries:
                entry_count += 1
                if entry_count > MAX_DIRECTORY_ENTRIES:
                    raise ValueError(
                        "prospective manifest directory exceeds the entry budget"
                    )
                if entry.name.endswith(".json"):
                    names.append(entry.name)
            names.sort()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise ValueError("prospective manifest directory is unreadable") from exc
    if len(names) > MAX_MANIFEST_FILES:
        raise ValueError("prospective manifest count exceeds the safety budget")
    return [directory / name for name in names]


def _manifest_by_sha(base: Path, digest: str) -> tuple[Path, dict[str, Any]]:
    matches: list[tuple[Path, dict[str, Any]]] = []
    for path in _manifest_paths(base):
        try:
            manifest = _load_manifest(path)
        except (OSError, ValueError):
            continue
        if manifest.get("manifest_sha256") == digest:
            matches.append((path, manifest))
    if len(matches) != 1:
        raise ValueError("superseded manifest must identify exactly one valid local manifest")
    return matches[0]


def _active_v2_for_ticker(base: Path, ticker: str) -> list[dict[str, Any]]:
    manifests: list[dict[str, Any]] = []
    for path in _manifest_paths(base):
        try:
            manifest = _load_manifest(path)
        except (OSError, ValueError):
            continue
        if manifest.get("ticker") == ticker:
            manifests.append(manifest)
    superseded = {
        str(item.get("supersedes_manifest_sha256"))
        for item in manifests
        if item.get("supersedes_manifest_sha256")
    }
    return [
        item
        for item in manifests
        if item.get("schema_version") == SCHEMA_VERSION_V2
        and item.get("manifest_sha256") not in superseded
    ]


def register_shadow_candidate(
    ticker: str,
    saved_backtest_path: Path,
    *,
    selection_reason: str,
    root: Path = ROOT,
    prospective_root: Path | None = None,
    supersedes_manifest_sha256: str | None = None,
    supersession_reason: str | None = None,
    _testing_registration_now: datetime | date | str | None = None,
    as_of: datetime | date | str | None = None,
) -> dict[str, Any]:
    """Persist a write-once v2 manifest and registration-only ledger event.

    Production registration uses the system UTC clock. The underscore-prefixed
    clock override is accepted only for isolated non-production roots in tests.
    ``as_of`` is a compatibility hint for the existing CLI and is deliberately
    ignored so a caller cannot backdate registration.
    """
    saved_path = Path(os.path.abspath(saved_backtest_path.expanduser()))
    symbol = _ticker(ticker)
    expected_parent = (root / "data" / "research" / "companies" / symbol).resolve()
    if saved_path.parent != expected_parent or saved_path.name != "strategy_backtests.json":
        raise ValueError("saved_backtest_path must be the ticker's canonical strategy_backtests.json")
    if _testing_registration_now is not None:
        if root.resolve() == ROOT.resolve():
            raise ValueError("testing registration clock is forbidden for the production root")
        if as_of is not None:
            raise ValueError("use only _testing_registration_now in isolated tests")
        registration_now = _aware_datetime(
            _testing_registration_now,
            "_testing_registration_now",
        )
    else:
        # The legacy CLI currently passes datetime.now() through ``as_of``. It
        # remains source-compatible, but this value has no authority.
        del as_of
        registration_now = datetime.now(timezone.utc)

    base = prospective_root or (root / "data" / "research" / "prospective")
    if supersedes_manifest_sha256 is not None:
        _, predecessor = _manifest_by_sha(
            base,
            str(supersedes_manifest_sha256).strip().lower(),
        )
        if predecessor.get("ticker") != symbol:
            raise ValueError("a manifest can supersede only the same ticker")
    active_v2 = _active_v2_for_ticker(base, symbol)
    if active_v2 and str(supersedes_manifest_sha256 or "").lower() not in {
        item["manifest_sha256"] for item in active_v2
    }:
        raise ValueError("an active v2 candidate already exists and must be explicitly superseded")

    manifest = build_shadow_manifest(
        symbol,
        _read_object(saved_path),
        registered_at=registration_now,
        selection_reason=selection_reason,
        root=root,
        supersedes_manifest_sha256=supersedes_manifest_sha256,
        supersession_reason=supersession_reason,
    )
    manifest_dir = base / "manifests"
    ledger_dir = base / "ledgers"
    identity = manifest["manifest_sha256"]
    path = manifest_dir / f"{manifest['ticker']}_{identity}.json"
    if path.exists():
        existing = _read_object(path)
        if existing != manifest:
            raise ValueError("existing manifest content does not match the frozen candidate")
    else:
        _write_once(path, manifest)
    ledger_path = ledger_dir / f"{identity}.jsonl"
    append_shadow_event(
        path,
        {
            "event_id": f"registration:{identity}",
            "event_type": "registration",
            "ticker": manifest["ticker"],
            "observed_at": manifest["created_at"],
            "note": "Prospective clock started; no historical decisions were imported.",
        },
        recorded_at=manifest["created_at"],
        ledger_path=ledger_path,
    )
    return {
        "manifest": manifest,
        "manifest_path": str(path),
        "ledger_path": str(ledger_path),
        "summary": summarize_shadow_candidate(path, ledger_path=ledger_path),
    }


def _normalise_event(
    event: Mapping[str, Any],
    manifest: Mapping[str, Any],
    recorded_at: str,
) -> dict[str, Any]:
    if not isinstance(event, Mapping):
        raise TypeError("event must be a mapping")
    event_type = str(event.get("event_type") or "").strip().lower()
    if event_type not in EVENT_TYPES:
        raise ValueError("unknown prospective event type")
    event_id = str(event.get("event_id") or "").strip()
    if not event_id or len(event_id) > 200:
        raise ValueError("event_id is required and must be at most 200 characters")
    ticker = _ticker(event.get("ticker"))
    if ticker != manifest.get("ticker"):
        raise ValueError("event ticker does not match its manifest")
    observed_at = _iso(event.get("observed_at"), "observed_at")
    observed = _aware_datetime(observed_at, "observed_at")
    if event_type == "registration":
        if observed != _aware_datetime(manifest["created_at"], "created_at"):
            raise ValueError("registration event timestamp must equal manifest creation")
    elif observed < _aware_datetime(
        manifest["observation_not_before"],
        "observation_not_before",
    ):
        raise ValueError("prospective events cannot be backdated before eligibility")
    if observed > _aware_datetime(recorded_at, "recorded_at"):
        raise ValueError("observed_at cannot be later than recorded_at")
    payload = {
        key: value
        for key, value in event.items()
        if key not in {"sequence", "previous_event_sha256", "event_sha256", "recorded_at"}
    }
    payload.update(
        event_id=event_id,
        event_type=event_type,
        ticker=ticker,
        observed_at=observed_at,
        recorded_at=recorded_at,
        manifest_sha256=manifest["manifest_sha256"],
        strategy_version=manifest["strategy_version"],
        research_only=True,
    )
    if event_type == "decision":
        direction = str(payload.get("direction") or "").lower()
        if direction not in {"long", "short"}:
            raise ValueError("decision direction must be long or short")
        for field in ("entry_assumption", "invalidation", "target"):
            value = payload.get(field)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"decision {field} must be a positive finite number")
        entry = float(payload["entry_assumption"])
        stop = float(payload["invalidation"])
        target = float(payload["target"])
        if not (stop < entry < target if direction == "long" else target < entry < stop):
            raise ValueError("decision price geometry is invalid")
    if event_type in {"abstain", "outage"} and not str(payload.get("reason") or "").strip():
        raise ValueError(f"{event_type} events require a reason")
    if event_type == "exit":
        realized_r = payload.get("realized_r")
        if (
            isinstance(realized_r, bool)
            or not isinstance(realized_r, (int, float))
            or not math.isfinite(realized_r)
        ):
            raise ValueError("exit events require finite realized_r")
    if event_type in TRADE_EVENT_TYPES:
        trade_id = str(payload.get("trade_id") or "").strip()
        if not _TRADE_ID.fullmatch(trade_id):
            raise ValueError(
                f"{event_type} trade_id is required and must use safe characters"
            )
        payload["trade_id"] = trade_id
    if event_type in LINKED_TRADE_EVENT_TYPES:
        parent_event_id = str(payload.get("parent_event_id") or "").strip()
        parent_event_sha256 = str(
            payload.get("parent_event_sha256") or ""
        ).strip().lower()
        if not parent_event_id or len(parent_event_id) > 200:
            raise ValueError(
                f"{event_type} parent_event_id is required and must be at most 200 characters"
            )
        if not _HEX_64.fullmatch(parent_event_sha256):
            raise ValueError(
                f"{event_type} parent_event_sha256 must be a valid SHA-256"
            )
        payload["parent_event_id"] = parent_event_id
        payload["parent_event_sha256"] = parent_event_sha256
    return payload


def _verified_trade_id(
    row: Mapping[str, Any],
    *,
    event_type: str,
    position: int,
) -> str:
    """Return a validated lifecycle identity from an already-loaded row."""
    trade_id = str(row.get("trade_id") or "").strip()
    if not _TRADE_ID.fullmatch(trade_id):
        raise ValueError(
            f"invalid or missing trade_id for {event_type} at event {position}"
        )
    return trade_id


def _verified_lifecycle_parent(
    row: Mapping[str, Any],
    *,
    event_type: str,
    position: int,
) -> tuple[str, str]:
    """Return the explicit prior lifecycle event bound by id and digest."""
    parent_event_id = str(row.get("parent_event_id") or "").strip()
    parent_event_sha256 = str(row.get("parent_event_sha256") or "").strip().lower()
    if not parent_event_id or len(parent_event_id) > 200:
        raise ValueError(
            f"invalid or missing parent event id for {event_type} at event {position}"
        )
    if not _HEX_64.fullmatch(parent_event_sha256):
        raise ValueError(
            f"invalid or missing parent event hash for {event_type} at event {position}"
        )
    return parent_event_id, parent_event_sha256


def _validate_v2_manifest(manifest: Mapping[str, Any]) -> None:
    observed_keys = set(manifest)
    optional_keys = observed_keys & _V2_MANIFEST_OPTIONAL_KEYS
    if observed_keys != _V2_MANIFEST_REQUIRED_KEYS | optional_keys:
        raise ValueError("v2 manifest does not match the closed schema")
    if optional_keys not in (set(), _V2_MANIFEST_OPTIONAL_KEYS):
        raise ValueError("v2 supersession fields must appear together")
    historical_qualified = manifest.get("historically_qualified_at_registration")
    expected_status = (
        "registered_for_prospective_observation"
        if historical_qualified is True
        else "registered_but_historical_gates_failed"
    )
    if (
        manifest.get("stage") != "prospective_shadow_candidate"
        or not _SYMBOL.fullmatch(str(manifest.get("ticker") or ""))
        or not isinstance(historical_qualified, bool)
        or manifest.get("status") != expected_status
        or manifest.get("research_only") is not True
        or manifest.get("broker_access") is not False
        or manifest.get("order_authority") is not False
        or manifest.get("backfill_allowed") is not False
        or manifest.get("local_hash_chain_is_independently_immutable") is not False
    ):
        raise ValueError("v2 manifest authority or lifecycle state is unsafe")
    identity = manifest.get("strategy_identity")
    if not isinstance(identity, Mapping) or set(identity) != {
        "version",
        "sha256",
        "manifest",
    }:
        raise ValueError("v2 manifest has no canonical strategy identity")
    identity_manifest = identity.get("manifest")
    if not isinstance(identity_manifest, Mapping):
        raise ValueError("v2 strategy identity manifest is missing")
    digest = _hash(identity_manifest)
    if identity.get("sha256") != digest or manifest.get("strategy_sha256") != digest:
        raise ValueError("v2 strategy identity checksum mismatch")
    methodology = str(identity_manifest.get("methodology_version") or "")
    expected_version = f"{methodology}:{digest}" if methodology else ""
    if (
        identity.get("version") != expected_version
        or manifest.get("strategy_version") != expected_version
    ):
        raise ValueError("v2 strategy version does not match its canonical identity")
    if identity_manifest.get("implementation_hashes_complete") is not True:
        raise ValueError("v2 strategy implementation hashes are incomplete")
    policy = manifest.get("shadow_acceptance_policy")
    if not isinstance(policy, Mapping):
        raise ValueError("v2 shadow acceptance policy is missing")
    if manifest.get("shadow_acceptance_policy_sha256") != _hash(policy):
        raise ValueError("v2 shadow acceptance policy checksum mismatch")
    configuration = manifest.get("configuration")
    if not isinstance(configuration, Mapping):
        raise ValueError("v2 frozen configuration is missing")
    if manifest.get("configuration_sha256") != _hash(configuration):
        raise ValueError("v2 frozen configuration checksum mismatch")
    identity_configuration = identity_manifest.get("configuration")
    if (
        not isinstance(identity_configuration, Mapping)
        or dict(configuration) != dict(identity_configuration)
    ):
        raise ValueError(
            "v2 frozen configuration does not match canonical strategy identity"
        )
    expected_policy = _shadow_acceptance_policy(configuration, ReliabilityThresholds())
    if dict(policy) != expected_policy:
        raise ValueError("v2 shadow acceptance policy does not match canonical thresholds")
    source = manifest.get("source_backtest")
    if not isinstance(source, Mapping) or set(source) != {
        "sha256",
        "methodology_version",
        "validation_status",
        "promotion_eligible",
        "sample_size",
        "data_hash",
        "sealed_input",
    }:
        raise ValueError("v2 source backtest does not match the closed schema")
    sealed = source.get("sealed_input") if isinstance(source, Mapping) else None
    if not isinstance(sealed, Mapping) or set(sealed) != {
        "sha256",
        "size_bytes",
        "format",
        "path_scope",
        "index_timezone",
        "hash_scheme",
        "final_session",
    }:
        raise ValueError("v2 sealed input does not match the closed schema")
    if (
        not _HEX_64.fullmatch(str(source.get("sha256") or ""))
        or not str(source.get("methodology_version") or "").strip()
        or not str(source.get("validation_status") or "").strip()
        or not isinstance(source.get("promotion_eligible"), bool)
        or isinstance(source.get("sample_size"), bool)
        or not isinstance(source.get("sample_size"), int)
        or source.get("sample_size") < 0
        or not _HEX_64.fullmatch(str(source.get("data_hash") or ""))
        or not _HEX_64.fullmatch(str(sealed.get("sha256") or ""))
        or isinstance(sealed.get("size_bytes"), bool)
        or not isinstance(sealed.get("size_bytes"), int)
        or sealed.get("size_bytes") <= 0
        or sealed.get("format") != "csv"
        or sealed.get("path_scope") != "sealed_ticker_input"
        or (
            sealed.get("index_timezone") is not None
            and not isinstance(sealed.get("index_timezone"), str)
        )
        or not str(sealed.get("hash_scheme") or "").strip()
    ):
        raise ValueError("v2 source backtest binding is malformed")
    if historical_qualified is not source.get("promotion_eligible"):
        raise ValueError(
            "v2 historical qualification contradicts source promotion eligibility"
        )
    baseline = str(manifest.get("last_fully_completed_baseline_session") or "")
    if not isinstance(sealed, Mapping) or sealed.get("final_session") != baseline:
        raise ValueError("v2 sealed baseline session mismatch")
    try:
        date.fromisoformat(baseline)
    except ValueError as exc:
        raise ValueError("v2 sealed baseline session is invalid") from exc
    created = _aware_datetime(manifest.get("created_at"), "created_at")
    expected_baseline = _last_fully_completed_session(created)
    if baseline != expected_baseline.isoformat():
        raise ValueError("v2 baseline is not the last fully completed session")
    expected_session, expected_open = _first_session_open_after(created)
    expected_calendar = {
        "market": "XNYS",
        "timezone": "America/New_York",
        "regular_open": "09:30:00",
        "regular_close": "16:00:00",
        "policy_version": SESSION_POLICY_VERSION,
        "coverage": "recurring_full_day_holidays",
        "early_or_unscheduled_closure_handling": "conservative_fail_closed",
    }
    if manifest.get("session_calendar") != expected_calendar:
        raise ValueError("v2 session calendar contract is invalid")
    first = manifest.get("first_eligible_session")
    if not isinstance(first, Mapping) or set(first) != {
        "session_date",
        "opens_at",
        "eligibility_rule",
    }:
        raise ValueError("v2 first eligible session is missing")
    opens_at = _aware_datetime(first.get("opens_at"), "first_eligible_session.opens_at")
    if opens_at != expected_open or first.get("session_date") != expected_session.isoformat():
        raise ValueError("v2 first eligible session was not recomputed from registration")
    if _aware_datetime(manifest.get("observation_not_before"), "observation_not_before") != opens_at:
        raise ValueError("v2 observation boundary does not match first eligible session")
    if (
        first.get("eligibility_rule")
        != "regular_session_open_strictly_after_registration"
        or str(first.get("session_date") or "") != opens_at.date().isoformat()
    ):
        raise ValueError("v2 first eligible session contract is invalid")
    predecessor = manifest.get("supersedes_manifest_sha256")
    if predecessor is not None:
        if not _HEX_64.fullmatch(str(predecessor)):
            raise ValueError("v2 supersession digest is invalid")
        if len(str(manifest.get("supersession_reason") or "").strip()) < 20:
            raise ValueError("v2 supersession reason is missing")


def _load_manifest(path: Path) -> dict[str, Any]:
    manifest = _read_object(path)
    claimed = manifest.pop("manifest_sha256", None)
    observed = _hash(manifest)
    manifest["manifest_sha256"] = claimed
    if claimed != observed:
        raise ValueError("manifest checksum mismatch")
    version = manifest.get("schema_version")
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError("unsupported prospective manifest version")
    if version == SCHEMA_VERSION_V2:
        _validate_v2_manifest(manifest)
    return manifest


def _ledger_payload(path: Path) -> bytes | None:
    directory_descriptor: int | None = None
    descriptor: int | None = None
    try:
        directory_descriptor, absolute = _open_parent_directory_nofollow(
            path, create=False
        )
        descriptor = os.open(
            absolute.name,
            os.O_RDONLY
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0),
            dir_fd=directory_descriptor,
        )
        payload, _ = _read_bounded_descriptor(
            descriptor,
            maximum_bytes=MAX_LEDGER_BYTES,
            label=f"prospective ledger {absolute.name}",
        )
        return payload
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ValueError(
            f"prospective ledger {Path(path).name} is missing or unreadable"
        ) from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if directory_descriptor is not None:
            os.close(directory_descriptor)


def _ledger_rows_from_payload(payload: bytes | None) -> list[dict[str, Any]]:
    if payload is None:
        return []
    rows: list[dict[str, Any]] = []
    for number, raw in enumerate(payload.splitlines(), start=1):
        if not raw.strip():
            raise ValueError(f"invalid ledger JSON on line {number}: blank row")
        try:
            value = _strict_json_loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise ValueError(f"invalid ledger JSON on line {number}") from exc
        if not isinstance(value, dict):
            raise ValueError(f"ledger line {number} must be an object")
        rows.append(value)
    return rows


def _ledger_rows(path: Path) -> list[dict[str, Any]]:
    return _ledger_rows_from_payload(_ledger_payload(path))


def _read_bounded_descriptor(
    descriptor: int,
    *,
    maximum_bytes: int,
    label: str,
) -> tuple[bytes, os.stat_result]:
    before = os.fstat(descriptor)
    if not stat.S_ISREG(before.st_mode):
        raise ValueError(f"{label} is not a regular file")
    if before.st_size > maximum_bytes:
        raise ValueError(f"{label} exceeds the size budget")
    os.lseek(descriptor, 0, os.SEEK_SET)
    chunks: list[bytes] = []
    remaining = maximum_bytes + 1
    while remaining:
        chunk = os.read(descriptor, min(1024 * 1024, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    payload = b"".join(chunks)
    after = os.fstat(descriptor)
    if (
        len(payload) > maximum_bytes
        or len(payload) != before.st_size
        or before.st_dev != after.st_dev
        or before.st_ino != after.st_ino
        or before.st_size != after.st_size
        or before.st_mtime_ns != after.st_mtime_ns
        or before.st_ctime_ns != after.st_ctime_ns
    ):
        raise ValueError(f"{label} changed during read")
    return payload, after


def _contains_unsafe_authority_claim(value: Any) -> bool:
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, Mapping):
            for raw_key, nested in item.items():
                key = re.sub(r"[^a-z0-9]+", "", str(raw_key).lower())
                if key == "researchonly" and nested is not True:
                    return True
                if key in _UNSAFE_AUTHORITY_KEYS and nested is not False:
                    return True
                pending.append(nested)
        elif isinstance(item, list):
            pending.extend(item)
    return False


def append_shadow_event(
    manifest_path: Path,
    event: Mapping[str, Any],
    *,
    recorded_at: datetime | date | str,
    ledger_path: Path | None = None,
) -> dict[str, Any]:
    """Append one idempotent event after validating the entire existing chain."""
    manifest = _load_manifest(manifest_path)
    now = _iso(recorded_at, "recorded_at")
    requested_path = ledger_path or LEDGER_ROOT / f"{manifest['manifest_sha256']}.jsonl"
    directory_descriptor, path = _open_parent_directory_nofollow(
        Path(requested_path), create=True
    )
    directory_identity = os.fstat(directory_descriptor)
    ledger_descriptor: int | None = None
    ledger_identity: tuple[int, int] | None = None
    ledger_was_missing = False
    original_size: int | None = None
    append_started = False
    append_completed = False
    try:
        # The already-open directory inode is stable under rename and cannot be
        # replaced by swapping a named lock file. All ledger writers in this
        # module therefore serialize on the directory itself.
        fcntl.flock(directory_descriptor, fcntl.LOCK_EX)
        ledger_flags = (
            os.O_RDWR
            | os.O_APPEND
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        try:
            ledger_descriptor = os.open(
                path.name,
                ledger_flags,
                dir_fd=directory_descriptor,
            )
        except FileNotFoundError:
            ledger_descriptor = os.open(
                path.name,
                ledger_flags | os.O_CREAT | os.O_EXCL,
                0o600,
                dir_fd=directory_descriptor,
            )
            ledger_was_missing = True
        payload, ledger_stat = _read_bounded_descriptor(
            ledger_descriptor,
            maximum_bytes=MAX_LEDGER_BYTES,
            label="prospective ledger",
        )
        ledger_identity = (ledger_stat.st_dev, ledger_stat.st_ino)
        original_size = ledger_stat.st_size
        rows = _ledger_rows_from_payload(payload)
        _verify_rows(manifest, rows, allow_empty=True)
        normalised = _normalise_event(event, manifest, now)
        duplicate = next(
            (row for row in rows if row.get("event_id") == normalised["event_id"]),
            None,
        )
        if duplicate:
            excluded = {"sequence", "previous_event_sha256", "event_sha256", "recorded_at"}
            comparable = {key: value for key, value in duplicate.items() if key not in excluded}
            requested = {key: value for key, value in normalised.items() if key not in excluded}
            if comparable != requested:
                raise ValueError("event_id already exists with different content")
            _require_same_lexical_parent(path, directory_identity)
            return duplicate
        if rows and _aware_datetime(now, "recorded_at") < _aware_datetime(
            rows[-1]["recorded_at"],
            "recorded_at",
        ):
            raise ValueError("recorded_at cannot move backwards within a ledger")
        chained = {
            **normalised,
            "sequence": len(rows) + 1,
            "previous_event_sha256": rows[-1]["event_sha256"] if rows else "0" * 64,
        }
        chained["event_sha256"] = _hash(chained)
        # Verify the candidate row as part of the complete chain before bytes
        # are appended. This enforces session uniqueness and prevents a caller
        # from retroactively filling an earlier gap with a second observation.
        _verify_rows(manifest, [*rows, chained])
        encoded = _canonical(chained) + b"\n"
        if len(encoded) > MAX_LEDGER_EVENT_BYTES:
            raise ValueError("prospective event exceeds the size budget")
        if len(payload) + len(encoded) > MAX_LEDGER_BYTES:
            raise ValueError("prospective ledger exceeds the size budget")
        current = os.fstat(ledger_descriptor)
        if (
            current.st_dev != ledger_stat.st_dev
            or current.st_ino != ledger_stat.st_ino
            or current.st_size != ledger_stat.st_size
            or current.st_mtime_ns != ledger_stat.st_mtime_ns
            or current.st_ctime_ns != ledger_stat.st_ctime_ns
        ):
            raise ValueError("prospective ledger changed before append")
        remaining = memoryview(encoded)
        append_started = True
        while remaining:
            written = os.write(ledger_descriptor, remaining)
            if written <= 0:
                raise OSError("prospective ledger append made no progress")
            remaining = remaining[written:]
        os.fsync(ledger_descriptor)
        final_stat = os.fstat(ledger_descriptor)
        if final_stat.st_size != len(payload) + len(encoded):
            raise ValueError("prospective ledger changed during append")
        if ledger_was_missing:
            os.fsync(directory_descriptor)
        _require_same_lexical_parent(path, directory_identity)
        append_completed = True
        return chained
    except BaseException as original_error:
        if (
            ledger_descriptor is not None
            and append_started
            and not append_completed
            and not ledger_was_missing
            and original_size is not None
            and ledger_identity is not None
        ):
            try:
                current = os.fstat(ledger_descriptor)
                if (
                    (current.st_dev, current.st_ino) != ledger_identity
                    or not stat.S_ISREG(current.st_mode)
                    or current.st_size < original_size
                ):
                    raise OSError("prospective ledger changed before rollback")
                os.ftruncate(ledger_descriptor, original_size)
                os.fsync(ledger_descriptor)
                rolled_back = os.fstat(ledger_descriptor)
                if rolled_back.st_size != original_size:
                    raise OSError("prospective ledger rollback did not complete")
            except OSError as rollback_error:
                raise OSError(
                    "prospective ledger append failed and rollback could not be confirmed"
                ) from rollback_error
        raise original_error
    finally:
        cleanup_error: OSError | None = None
        if ledger_descriptor is not None:
            try:
                os.close(ledger_descriptor)
            except OSError as exc:
                cleanup_error = exc
        if ledger_was_missing and not append_completed and ledger_identity is not None:
            try:
                current = os.stat(
                    path.name,
                    dir_fd=directory_descriptor,
                    follow_symlinks=False,
                )
                if (current.st_dev, current.st_ino) == ledger_identity:
                    os.unlink(path.name, dir_fd=directory_descriptor)
                    os.fsync(directory_descriptor)
                else:
                    cleanup_error = OSError(
                        "new prospective ledger was replaced during cleanup"
                    )
            except FileNotFoundError:
                pass
            except OSError as exc:
                cleanup_error = exc
        try:
            os.close(directory_descriptor)
        except OSError as exc:
            cleanup_error = exc
        if cleanup_error is not None:
            raise OSError(
                "prospective ledger cleanup or descriptor closure could not be confirmed"
            ) from cleanup_error


def _verify_rows(
    manifest: Mapping[str, Any],
    rows: list[Mapping[str, Any]],
    *,
    allow_empty: bool = False,
) -> None:
    if not rows:
        if allow_empty:
            return
        raise ValueError("prospective ledger has no registration event")
    previous = "0" * 64
    seen: set[str] = set()
    seen_observation_sessions: set[date] = set()
    latest_observation_session: date | None = None
    last_recorded: datetime | None = None
    trade_states: dict[str, dict[str, str]] = {}
    lifecycle_events: dict[str, tuple[str, str]] = {}
    for position, row in enumerate(rows, start=1):
        if row.get("research_only") is not True or _contains_unsafe_authority_claim(row):
            raise ValueError(f"unsafe authority claim at event {position}")
        if row.get("sequence") != position:
            raise ValueError(f"ledger sequence mismatch at event {position}")
        if row.get("previous_event_sha256") != previous:
            raise ValueError(f"ledger chain mismatch at event {position}")
        claimed = row.get("event_sha256")
        body = {key: value for key, value in row.items() if key != "event_sha256"}
        if claimed != _hash(body):
            raise ValueError(f"ledger event checksum mismatch at event {position}")
        if row.get("manifest_sha256") != manifest.get("manifest_sha256"):
            raise ValueError(f"ledger manifest mismatch at event {position}")
        if row.get("strategy_version") != manifest.get("strategy_version"):
            raise ValueError(f"ledger strategy mismatch at event {position}")
        event_id = str(row.get("event_id") or "")
        if not event_id or event_id in seen:
            raise ValueError(f"duplicate or missing event_id at event {position}")
        seen.add(event_id)
        event_type = str(row.get("event_type") or "")
        if event_type not in EVENT_TYPES:
            raise ValueError(f"unknown event type at event {position}")
        if (position == 1) != (event_type == "registration"):
            raise ValueError(
                "prospective ledger must contain exactly one first registration event"
            )
        if manifest.get("schema_version") == SCHEMA_VERSION_V2:
            try:
                # Append-time validation is not a trust boundary: a ledger can
                # be copied or edited and its local hashes recomputed. Re-run
                # the complete event contract whenever the chain is read.
                _normalise_event(
                    row,
                    manifest,
                    str(row.get("recorded_at") or ""),
                )
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"invalid {event_type} payload at event {position}: {exc}"
                ) from exc
        if (
            manifest.get("schema_version") == SCHEMA_VERSION_V2
            and event_type in TRADE_EVENT_TYPES
        ):
            trade_id = _verified_trade_id(
                row,
                event_type=event_type,
                position=position,
            )
            state = trade_states.get(trade_id)
            if event_type == "decision":
                if state is not None:
                    if state["status"] == "closed":
                        raise ValueError(
                            f"event after exit for trade_id {trade_id} at event {position}"
                        )
                    raise ValueError(
                        f"duplicate decision for trade_id {trade_id} at event {position}"
                    )
                trade_states[trade_id] = {
                    "status": "decided",
                    "last_event_id": event_id,
                    "last_event_sha256": str(claimed),
                }
            else:
                parent_event_id, parent_event_sha256 = _verified_lifecycle_parent(
                    row,
                    event_type=event_type,
                    position=position,
                )
                linked_parent = lifecycle_events.get(parent_event_id)
                if linked_parent is not None and linked_parent[0] != trade_id:
                    raise ValueError(
                        f"lifecycle trade_id mismatch at event {position}"
                    )
                if state is None:
                    raise ValueError(
                        f"orphan {event_type} for trade_id {trade_id} at event {position}"
                    )
                if state["status"] == "closed":
                    if event_type == "exit":
                        raise ValueError(
                            f"duplicate exit for trade_id {trade_id} at event {position}"
                        )
                    raise ValueError(
                        f"event after exit for trade_id {trade_id} at event {position}"
                    )
                if parent_event_id != state["last_event_id"]:
                    raise ValueError(
                        f"lifecycle parent event id mismatch at event {position}"
                    )
                if parent_event_sha256 != state["last_event_sha256"]:
                    raise ValueError(
                        f"lifecycle parent event hash mismatch at event {position}"
                    )
                if event_type == "entry":
                    if state["status"] != "decided":
                        raise ValueError(
                            f"duplicate entry for trade_id {trade_id} at event {position}"
                        )
                    next_status = "open"
                elif event_type == "mark":
                    if state["status"] != "open":
                        raise ValueError(
                            f"mark before entry for trade_id {trade_id} at event {position}"
                        )
                    next_status = "open"
                else:
                    if state["status"] != "open":
                        raise ValueError(
                            f"exit without entry for trade_id {trade_id} at event {position}"
                        )
                    next_status = "closed"
                trade_states[trade_id] = {
                    "status": next_status,
                    "last_event_id": event_id,
                    "last_event_sha256": str(claimed),
                }
            lifecycle_events[event_id] = (trade_id, str(claimed))
        observed = _aware_datetime(row.get("observed_at"), "observed_at")
        recorded = _aware_datetime(row.get("recorded_at"), "recorded_at")
        if event_type == "registration":
            causal = observed == _aware_datetime(manifest["created_at"], "created_at")
        else:
            not_before = _aware_datetime(
                manifest["observation_not_before"],
                "observation_not_before",
            )
            causal = observed >= not_before
        if not causal or observed > recorded:
            raise ValueError(f"non-causal timestamp at event {position}")
        if last_recorded and recorded < last_recorded:
            raise ValueError(f"recorded_at moved backwards at event {position}")
        raw_session = row.get("session_date") or row.get("source_bar_date")
        session = _event_session(row)
        if raw_session and session is None:
            raise ValueError(f"invalid observation session at event {position}")
        if event_type in {"decision", "abstain", "outage"} and session is not None:
            first = manifest.get("first_eligible_session")
            if isinstance(first, Mapping) and first.get("session_date"):
                first_day = date.fromisoformat(str(first["session_date"]))
                if session < first_day:
                    raise ValueError(f"observation session predates eligibility at event {position}")
            if session in seen_observation_sessions:
                raise ValueError(f"duplicate observation session at event {position}")
            if latest_observation_session and session < latest_observation_session:
                raise ValueError(f"observation session backfill at event {position}")
            if event_type in {"abstain", "outage"} and observed != _session_close(session):
                raise ValueError(f"session close timestamp mismatch at event {position}")
            seen_observation_sessions.add(session)
            latest_observation_session = session
        last_recorded = recorded
        previous = str(claimed)


def verify_shadow_ledger(
    manifest_path: Path,
    *,
    ledger_path: Path | None = None,
) -> dict[str, Any]:
    try:
        manifest = _load_manifest(manifest_path)
    except (OSError, ValueError) as exc:
        return {
            "valid": False,
            "error": str(exc),
            "event_count": 0,
            "ledger_sha256": None,
            "tamper_evident": False,
            "immutable_ledger": False,
        }
    path = ledger_path or LEDGER_ROOT / f"{manifest['manifest_sha256']}.jsonl"
    try:
        payload = _ledger_payload(path)
        rows = _ledger_rows_from_payload(payload)
        _verify_rows(manifest, rows)
    except (OSError, ValueError) as exc:
        return {
            "valid": False,
            "error": str(exc),
            "event_count": 0,
            "ledger_sha256": None,
            "tamper_evident": False,
            "immutable_ledger": False,
        }
    digest = hashlib.sha256(payload).hexdigest() if payload is not None else None
    return {
        "valid": True,
        "error": None,
        "schema_version": manifest["schema_version"],
        "event_count": len(rows),
        "ledger_sha256": digest,
        "chain_tip_sha256": rows[-1]["event_sha256"] if rows else None,
        "tamper_evident": True,
        "immutable_ledger": False,
        "external_anchor_verified": False,
    }


def summarize_shadow_candidate(
    manifest_path: Path,
    *,
    ledger_path: Path | None = None,
) -> dict[str, Any]:
    manifest = _load_manifest(manifest_path)
    path = ledger_path or LEDGER_ROOT / f"{manifest['manifest_sha256']}.jsonl"
    verification = verify_shadow_ledger(manifest_path, ledger_path=path)
    rows = _ledger_rows(path) if verification["valid"] else []
    decisions = [row for row in rows if row.get("event_type") == "decision"]
    exits = [row for row in rows if row.get("event_type") == "exit"]
    abstentions = [row for row in rows if row.get("event_type") == "abstain"]
    outages = [row for row in rows if row.get("event_type") == "outage"]
    realized = [float(row["realized_r"]) for row in exits]
    coverage = _session_coverage(manifest, rows)
    return {
        "schema_version": manifest["schema_version"],
        "ticker": manifest["ticker"],
        "strategy_version": manifest["strategy_version"],
        "manifest_sha256": manifest["manifest_sha256"],
        "registered_at": manifest["created_at"],
        "first_eligible_session": manifest.get("first_eligible_session"),
        "supersedes_manifest_sha256": manifest.get("supersedes_manifest_sha256"),
        "historically_qualified_at_registration": manifest.get(
            "historically_qualified_at_registration",
            False,
        ),
        "event_count": verification["event_count"],
        "decision_count": len(decisions),
        "closed_observation_count": len(exits),
        "abstention_count": len(abstentions),
        "outage_count": len(outages),
        "signal_evaluated_count": sum(
            row.get("signal_evaluated") is True for row in rows
        ),
        "operational_coverage": coverage,
        "net_expectancy_r": round(sum(realized) / len(realized), 6) if realized else None,
        "verification": verification,
        "reliability_contract": {
            "prospective": manifest["schema_version"] == SCHEMA_VERSION_V2,
            "decisions_timestamped_before_entry": None,
            "strategy_frozen": manifest["schema_version"] == SCHEMA_VERSION_V2,
            "strategy_version": manifest["strategy_version"],
            "ledger_sha256": verification["ledger_sha256"],
            "immutable_ledger": False,
            "qualification_blocker": (
                "Local chain is not independently immutable or externally anchored; "
                "historical and duration/sample gates must also pass."
            ),
        },
        "research_only": True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
    }


def audit_prospective_ledgers(*, prospective_root: Path | None = None) -> dict[str, Any]:
    base = prospective_root or PROSPECTIVE_ROOT
    manifests = _manifest_paths(base)
    rows = []
    superseded: set[str] = set()
    for path in manifests:
        try:
            manifest = _load_manifest(path)
            predecessor = manifest.get("supersedes_manifest_sha256")
            if predecessor:
                superseded.add(str(predecessor))
            ledger = base / "ledgers" / f"{manifest['manifest_sha256']}.jsonl"
            rows.append(
                {
                    "manifest_path": str(path),
                    **summarize_shadow_candidate(path, ledger_path=ledger),
                }
            )
        except (OSError, ValueError) as exc:
            rows.append({"manifest_path": str(path), "status": "invalid", "error": str(exc)})
    for row in rows:
        digest = row.get("manifest_sha256")
        if digest in superseded:
            row["lifecycle_status"] = "superseded"
        elif row.get("schema_version") == SCHEMA_VERSION_V1:
            row["lifecycle_status"] = "legacy_v1_audit_only"
        elif digest:
            row["lifecycle_status"] = "active_v2"
    valid = sum(bool((row.get("verification") or {}).get("valid")) for row in rows)
    return {
        "schema_version": "prospective_ledger_audit_v2",
        "status": (
            "not_started"
            if not rows
            else "valid_local_chains"
            if valid == len(rows)
            else "needs_review"
        ),
        "manifest_count": len(rows),
        "valid_chain_count": valid,
        "v1_audit_only_count": sum(
            row.get("schema_version") == SCHEMA_VERSION_V1 for row in rows
        ),
        "active_v2_count": sum(row.get("lifecycle_status") == "active_v2" for row in rows),
        "candidates": rows,
        "scope": (
            "Local tamper-evident research records only; v1 is audit-only and no local "
            "chain supplies independent immutability or trading authority."
        ),
        "research_only": True,
    }


def observe_registered_candidates(
    *,
    recorded_at: datetime | date | str,
    root: Path = ROOT,
    prospective_root: Path | None = None,
) -> dict[str, Any]:
    """Observe only the single active v2 per ticker on an exact completed session.

    This remains an abstention-only maintenance observer for candidates that
    failed historical gates. A qualified candidate requires a separately
    implemented observer for its exact frozen signal rules.
    """
    from src.app.trading_workspace import load_bars

    now = _aware_datetime(recorded_at, "recorded_at")
    base = prospective_root or (root / "data" / "research" / "prospective")
    loaded: list[tuple[Path, dict[str, Any]]] = []
    rows: list[dict[str, Any]] = []
    for path in _manifest_paths(base):
        try:
            loaded.append((path, _load_manifest(path)))
        except (OSError, ValueError) as exc:
            rows.append(
                {
                    "manifest_path": str(path),
                    "status": "error",
                    "error_type": type(exc).__name__,
                }
            )
    superseded = {
        str(manifest.get("supersedes_manifest_sha256"))
        for _, manifest in loaded
        if manifest.get("supersedes_manifest_sha256")
    }
    active_by_ticker: dict[str, list[str]] = {}
    for _, manifest in loaded:
        if (
            manifest.get("schema_version") == SCHEMA_VERSION_V2
            and manifest.get("manifest_sha256") not in superseded
        ):
            active_by_ticker.setdefault(manifest["ticker"], []).append(
                manifest["manifest_sha256"]
            )

    completed_session = _last_fully_completed_session(now)
    for manifest_path, manifest in loaded:
        ticker = manifest["ticker"]
        digest = manifest["manifest_sha256"]
        if digest in superseded:
            rows.append(
                {"ticker": ticker, "status": "superseded_manifest", "manifest_sha256": digest}
            )
            continue
        if manifest.get("schema_version") == SCHEMA_VERSION_V1:
            rows.append(
                {"ticker": ticker, "status": "legacy_v1_audit_only", "manifest_sha256": digest}
            )
            continue
        if len(active_by_ticker.get(ticker, [])) != 1:
            rows.append(
                {"ticker": ticker, "status": "ambiguous_active_v2", "manifest_sha256": digest}
            )
            continue
        binding_issues = _current_strategy_binding_issues(manifest, root=root)
        if binding_issues:
            rows.append(
                {
                    "ticker": ticker,
                    "status": "strategy_identity_drift",
                    "manifest_sha256": digest,
                    "issues": binding_issues,
                }
            )
            continue
        first = manifest["first_eligible_session"]
        first_day = date.fromisoformat(str(first["session_date"]))
        if completed_session < first_day:
            rows.append(
                {
                    "ticker": ticker,
                    "status": "waiting_for_first_eligible_session",
                    "latest_completed_session": completed_session.isoformat(),
                    "first_eligible_session": first_day.isoformat(),
                }
            )
            continue
        ledger_path = base / "ledgers" / f"{digest}.jsonl"
        if manifest.get("historically_qualified_at_registration") is True:
            rows.append(
                {
                    "ticker": ticker,
                    "status": "qualified_observer_not_configured",
                    "reason": "Exact preregistered signal observer is required before recording decisions.",
                }
            )
            continue
        existing_rows = _ledger_rows(ledger_path)
        expected_sessions = _market_sessions_between(first_day, completed_session)
        recorded_sessions = {
            session
            for item in existing_rows
            if item.get("event_type") in {"decision", "abstain", "outage"}
            if (session := _event_session(item)) is not None
        }
        prior_gaps = [
            session.isoformat()
            for session in expected_sessions[:-1]
            if session not in recorded_sessions
        ]
        already_recorded = next(
            (
                item
                for item in existing_rows
                if item.get("event_type") in {"decision", "abstain", "outage"}
                and _event_session(item) == completed_session
            ),
            None,
        )
        if already_recorded:
            rows.append(
                {
                    "ticker": ticker,
                    "status": "already_recorded",
                    "latest_completed_bar": completed_session.isoformat(),
                    "recorded_event_type": already_recorded.get("event_type"),
                    "prior_unrecorded_sessions": prior_gaps,
                    "event_sha256": already_recorded.get("event_sha256"),
                }
            )
            continue
        bars, source = load_bars(root, ticker, completed_session)
        exact = [bar for bar in bars if date.fromisoformat(bar["date"]) == completed_session]
        market_close = _session_close(completed_session)
        event_id = f"shadow-session:{completed_session.isoformat()}"
        if not exact:
            event = append_shadow_event(
                manifest_path,
                {
                    "event_id": event_id,
                    "event_type": "outage",
                    "ticker": ticker,
                    "observed_at": market_close,
                    "session_date": completed_session.isoformat(),
                    "reason": (
                        "The exact completed-session source bar was unavailable at the "
                        "scheduled observation; policy requires abstention with no trade."
                    ),
                    "policy_action": "abstain_no_trade",
                    "source_status": source.get("status"),
                    "source_as_of": source.get("as_of"),
                    "source_sha256": source.get("sha256"),
                    "prior_unrecorded_sessions": prior_gaps,
                    "signal_evaluated": False,
                    "no_signal_claimed": False,
                },
                recorded_at=now,
                ledger_path=ledger_path,
            )
            rows.append(
                {
                    "ticker": ticker,
                    "status": "outage_recorded",
                    "expected_completed_session": completed_session.isoformat(),
                    "prior_unrecorded_sessions": prior_gaps,
                    "event_sha256": event["event_sha256"],
                }
            )
            continue
        bar = exact[-1]
        source_hash = str(source.get("sha256") or "")
        if not _HEX_64.fullmatch(source_hash):
            event = append_shadow_event(
                manifest_path,
                {
                    "event_id": event_id,
                    "event_type": "outage",
                    "ticker": ticker,
                    "observed_at": market_close,
                    "session_date": completed_session.isoformat(),
                    "reason": (
                        "The completed-session source file had no valid SHA-256 at the "
                        "scheduled observation; policy requires abstention with no trade."
                    ),
                    "policy_action": "abstain_no_trade",
                    "source_status": source.get("status"),
                    "source_as_of": source.get("as_of"),
                    "prior_unrecorded_sessions": prior_gaps,
                    "signal_evaluated": False,
                    "no_signal_claimed": False,
                },
                recorded_at=now,
                ledger_path=ledger_path,
            )
            rows.append(
                {
                    "ticker": ticker,
                    "status": "outage_recorded",
                    "outage_reason": "source_not_verifiable",
                    "latest_completed_bar": completed_session.isoformat(),
                    "prior_unrecorded_sessions": prior_gaps,
                    "event_sha256": event["event_sha256"],
                }
            )
            continue
        event = append_shadow_event(
            manifest_path,
            {
                "event_id": event_id,
                "event_type": "abstain",
                "ticker": ticker,
                "observed_at": market_close,
                "reason": (
                    "Frozen candidate failed historical reliability gates at registration; "
                    "no prospective shadow position is permitted."
                ),
                "session_date": completed_session.isoformat(),
                "source_bar_date": bar["date"],
                "source_sha256": source_hash,
                "source_status": source.get("status"),
                "prior_unrecorded_sessions": prior_gaps,
                "signal_evaluated": False,
                "no_signal_claimed": False,
                "observation_classification": "gate_blocked_not_signal_evaluated",
                "historically_qualified_at_registration": False,
            },
            recorded_at=now,
            ledger_path=ledger_path,
        )
        rows.append(
            {
                "ticker": ticker,
                "status": "abstention_recorded",
                "latest_completed_bar": completed_session.isoformat(),
                "prior_unrecorded_sessions": prior_gaps,
                "event_sha256": event["event_sha256"],
            }
        )
    review_statuses = {
        "error",
        "ambiguous_active_v2",
        "strategy_identity_drift",
        "qualified_observer_not_configured",
        "outage_recorded",
    }
    needs_review = any(row.get("status") in review_statuses for row in rows) or any(
        row.get("prior_unrecorded_sessions") for row in rows
    ) or any(row.get("recorded_event_type") == "outage" for row in rows)
    return {
        "schema_version": SCHEMA_VERSION_V2,
        "recorded_at": now.replace(microsecond=0).isoformat(),
        "status": "needs_review" if needs_review else "ok",
        "candidate_count": len(rows),
        "abstentions_recorded": sum(
            row.get("status") == "abstention_recorded" for row in rows
        ),
        "outages_recorded": sum(
            row.get("status") == "outage_recorded" for row in rows
        ),
        "rows": rows,
        "research_only": True,
        "orders_placed": 0,
    }
