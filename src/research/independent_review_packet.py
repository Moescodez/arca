"""Build a deterministic, read-only handoff for an external research reviewer.

The packet produced here is deliberately *not* an independent attestation.  It
binds the local VP charter and the project's existing verification receipts so
that a reviewer has one content-addressed object to inspect.  It cannot record
reviewer approval, grant evaluation-account access, or authorize live trading.

``build_independent_review_packet`` performs reads only and requires an
explicit ``as_of`` trust boundary.  The separate ``write_review_packet``
function is the only API in this module that writes a file, and it requires an
explicit destination path.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import stat
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

from src.research.order_flow_capability import (
    audit_order_flow_capability,
    current_implementation_audit,
)
from src.research.bounded_io import read_bounded_regular_file
from src.research.prospective_validation import audit_prospective_ledgers
from src.research.regime_stability_evidence import (
    build_exact_strategy_regime_stability,
)
from src.research.reliability_evidence import (
    build_verified_reliability_result,
    canonical_sha256,
    verify_reliability_receipt,
)


SCHEMA_VERSION = "thesisforge_independent_review_handoff_v1"
BUILDER_VERSION = "independent_review_packet_builder_v1"
STATUS_NOT_READY = "NOT_READY"
MAX_JSON_BYTES = 10_000_000
MAX_LEDGER_BYTES = 20_000_000
MAX_SNAPSHOT_BYTES = 20_000_000
MAX_SOURCE_BYTES = 30_000_000
MAX_PROSPECTIVE_FILES = 512
MAX_PROSPECTIVE_DIRECTORY_ENTRIES = 2048
MAX_PROSPECTIVE_TOTAL_BYTES = 60_000_000
MAX_IMPLEMENTATION_FILES = 128
MAX_IMPLEMENTATION_TOTAL_BYTES = 120_000_000

_TICKER = re.compile(r"^[A-Z0-9][A-Z0-9.\-^=]{0,14}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SENSITIVE_KEY_NAMES = {
    "apikey",
    "password",
    "passwd",
    "secret",
    "clientsecret",
    "token",
    "accesstoken",
    "refreshtoken",
    "credential",
    "credentials",
    "privatekey",
    "accesskey",
    "webhookurl",
    "sessioncookie",
    "authorization",
    "authorizationheader",
    "cookie",
}
_AUTH_VALUE = re.compile(
    r"(?i)\b(?:bearer|basic)\s+(?!\[REDACTED\])[A-Za-z0-9._~+/=:-]{8,}"
)
_URL_USERINFO = re.compile(
    r"(?i)([a-z][a-z0-9+.-]*://)(?!\[REDACTED\]@)[^/@\s]+@"
)
_QUERY_SECRET = re.compile(
    r"(?i)([?&](?:api[_-]?key|token|secret|password|authorization)=)"
    r"(?!\[REDACTED\](?:[&#\s]|$))[^&#\s]+"
)
_ASSIGNMENT_SECRET = re.compile(
    r"(?i)\b((?:[A-Z0-9_]*(?:API[_-]?KEY|PASSWORD|PASSWD|SECRET|TOKEN|"
    r"CLIENT[_-]?SECRET|ACCESS[_-]?TOKEN|AUTHORIZATION[_-]?HEADER))\s*[:=]\s*)"
    r"(?!\[REDACTED\])[^\s,;]+"
)
_HEADER_SECRET = re.compile(
    r"(?im)\b((?:authorization|proxy-authorization|x-api-key|api-key|"
    r"x-auth-token|x-access-token|cookie|"
    r"set-cookie)\s*:\s*)(?!\[REDACTED\])[^\r\n]+"
)
_RAW_SECRET_VALUE = re.compile(
    r"(?i)(?<![A-Za-z0-9])(?:"
    r"https://(?:discord(?:app)?\.com/api/webhooks/[0-9]+/[A-Za-z0-9_-]{20,}|"
    r"hooks\.slack\.com/services/[A-Z0-9/_-]{20,})|"
    r"sk-(?:proj-)?[A-Za-z0-9_-]{12,}|"
    r"(?:rk|sk)_(?:live|test)_[A-Za-z0-9]{16,}|"
    r"whsec_[A-Za-z0-9]{16,}|"
    r"gh[pousr]_[A-Za-z0-9]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|"
    r"glpat-[A-Za-z0-9_-]{16,}|"
    r"xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"(?:npm|hf)_[A-Za-z0-9_-]{20,}|"
    r"pypi-AgEIcHlwaS[A-Za-z0-9_-]{20,}|"
    r"SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}|"
    r"ya29\.[A-Za-z0-9_-]{20,}|"
    r"AKIA[0-9A-Z]{16}|"
    r"AIza[0-9A-Za-z_-]{30,}|"
    r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r")(?![A-Za-z0-9])"
)
_PEM_PRIVATE_KEY = re.compile(
    r"-----BEGIN (?P<pem_label>(?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?)-----.*?"
    r"(?:-----END (?P=pem_label)-----|\Z)",
    re.IGNORECASE | re.DOTALL,
)

_REQUIRED_VP_KEYS = {
    "schema_version",
    "identity",
    "mission",
    "goals",
    "non_negotiables",
    "promotion_stages",
    "current_authority",
}
_VP_AUTHORITY = {
    "may_read_saved_research": True,
    "may_generate_research_briefs": True,
    "may_propose_tests": True,
    "may_rank_research_gaps": True,
    "may_change_production_rules": False,
    "may_override_evidence_gates": False,
    "may_place_orders": False,
    "may_control_broker_or_evaluation_accounts": False,
}
_ORDER_FLOW_FEATURES = (
    "daily_volume_participation_proxy",
    "rolling_bar_vwap_proxy",
    "ict_three_bar_fvg_candidate",
    "aggressor_trade_delta",
    "cumulative_volume_delta",
    "footprint_imbalance",
    "displayed_book_imbalance",
)
_BUILDER_SOURCE_PATHS = (
    "src/research/independent_review_packet.py",
    "src/research/bounded_io.py",
    "src/research/reliability_evidence.py",
    "src/research/reliability_gate.py",
    "src/research/regime_stability_evidence.py",
    "src/research/prospective_validation.py",
    "src/research/order_flow_capability.py",
)
_BUILDER_MODULE_NAMES = {
    "src/research/independent_review_packet.py": __name__,
    "src/research/bounded_io.py": "src.research.bounded_io",
    "src/research/reliability_evidence.py": "src.research.reliability_evidence",
    "src/research/reliability_gate.py": "src.research.reliability_gate",
    "src/research/regime_stability_evidence.py": "src.research.regime_stability_evidence",
    "src/research/prospective_validation.py": "src.research.prospective_validation",
    "src/research/order_flow_capability.py": "src.research.order_flow_capability",
}


def _capture_loaded_builder_sources() -> tuple[dict[str, Path], dict[str, str]]:
    paths: dict[str, Path] = {}
    hashes: dict[str, str] = {}
    for relative, module_name in _BUILDER_MODULE_NAMES.items():
        module = sys.modules.get(module_name)
        raw_path = getattr(module, "__file__", None)
        if not isinstance(raw_path, str) or not raw_path:
            continue
        source_path = Path(raw_path).resolve()
        try:
            payload = source_path.read_bytes()
        except OSError:
            continue
        paths[relative] = source_path
        hashes[relative] = hashlib.sha256(payload).hexdigest()
    return paths, hashes


_LOADED_BUILDER_PATHS, _LOADED_BUILDER_SHA256 = _capture_loaded_builder_sources()


class ReviewPacketBuildError(ValueError):
    """Raised when the local evidence chain cannot support a safe handoff."""


def _explicit_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value.strip():
        raise ReviewPacketBuildError("as_of must be an explicit valid date or datetime")
    text = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            raise ReviewPacketBuildError(
                "as_of must be an explicit valid date or datetime"
            )
        try:
            return date.fromisoformat(text)
        except ValueError as exc:
            raise ReviewPacketBuildError(
                "as_of must be an explicit valid date or datetime"
            ) from exc


def _source_date(value: Any, *, label: str) -> date:
    text = str(value or "").strip()
    if not text:
        raise ReviewPacketBuildError(f"{label} is missing")
    try:
        return date.fromisoformat(text)
    except ValueError:
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
        except ValueError as exc:
            raise ReviewPacketBuildError(f"{label} is invalid") from exc


def _normalise_ticker(value: str) -> str:
    ticker = str(value or "").strip().upper()
    if not _TICKER.fullmatch(ticker):
        raise ReviewPacketBuildError("ticker must be 1-15 safe symbol characters")
    return ticker


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _read_relative_nofollow(
    root: Path, relative: Path, *, maximum_bytes: int, label: str
) -> bytes:
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    directory = getattr(os, "O_DIRECTORY", 0)
    cloexec = getattr(os, "O_CLOEXEC", 0)
    opened: list[int] = []
    try:
        current = os.open(root, os.O_RDONLY | directory | nofollow | cloexec)
        opened.append(current)
        parts = relative.parts
        if not parts:
            raise ReviewPacketBuildError(f"{label} is not a regular file")
        for part in parts[:-1]:
            current = os.open(
                part,
                os.O_RDONLY | directory | nofollow | cloexec,
                dir_fd=current,
            )
            opened.append(current)
        descriptor = os.open(
            parts[-1],
            os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | nofollow | cloexec,
            dir_fd=current,
        )
        opened.append(descriptor)
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise ReviewPacketBuildError(f"{label} is not a regular file")
        if before.st_size > maximum_bytes:
            raise ReviewPacketBuildError(f"{label} exceeds the size budget")
        chunks: list[bytes] = []
        remaining = maximum_bytes + 1
        while remaining > 0:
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
            raise ReviewPacketBuildError(
                f"{label} exceeds the size budget or changed during read"
            )
        return payload
    except ReviewPacketBuildError:
        raise
    except OSError as exc:
        raise ReviewPacketBuildError(f"{label} is missing or unreadable") from exc
    finally:
        for descriptor in reversed(opened):
            try:
                os.close(descriptor)
            except OSError:
                pass


def _read_bounded(
    path: Path,
    *,
    root: Path,
    maximum_bytes: int,
    label: str,
) -> tuple[bytes, str]:
    trusted_root = root.expanduser().resolve()
    expanded = path.expanduser()
    absolute = Path(
        os.path.abspath(
            expanded if expanded.is_absolute() else trusted_root / expanded
        )
    )
    if not absolute.is_relative_to(trusted_root):
        raise ReviewPacketBuildError(f"{label} is outside the project root")
    relative = absolute.relative_to(trusted_root)
    payload = _read_relative_nofollow(
        trusted_root, relative, maximum_bytes=maximum_bytes, label=label
    )
    return payload, relative.as_posix()


def _open_existing_directory_relative(
    root: Path,
    relative: Path,
) -> int:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    current = os.open(root, flags)
    try:
        for part in relative.parts:
            parent = current
            current = os.open(part, flags, dir_fd=parent)
            os.close(parent)
        return current
    except BaseException:
        os.close(current)
        raise


def _read_json_object(
    path: Path,
    *,
    root: Path,
    maximum_bytes: int = MAX_JSON_BYTES,
    label: str,
) -> tuple[dict[str, Any], bytes, str]:
    payload, relative = _read_bounded(
        path, root=root, maximum_bytes=maximum_bytes, label=label
    )
    try:
        value = _strict_json_loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ReviewPacketBuildError(f"{label} is not a strict JSON object") from exc
    if not isinstance(value, dict):
        raise ReviewPacketBuildError(f"{label} must contain a JSON object")
    return value, payload, relative


def _unique_json_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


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


def _redact_string(value: str) -> tuple[str, int]:
    redactions = 0
    cleaned, count = _AUTH_VALUE.subn(
        lambda match: match.group(0).split(None, 1)[0] + " [REDACTED]", value
    )
    redactions += count
    cleaned, count = _URL_USERINFO.subn(r"\1[REDACTED]@", cleaned)
    redactions += count
    cleaned, count = _QUERY_SECRET.subn(r"\1[REDACTED]", cleaned)
    redactions += count
    cleaned, count = _ASSIGNMENT_SECRET.subn(r"\1[REDACTED]", cleaned)
    redactions += count
    cleaned, count = _HEADER_SECRET.subn(r"\1[REDACTED]", cleaned)
    redactions += count
    cleaned, count = _RAW_SECRET_VALUE.subn("[REDACTED]", cleaned)
    redactions += count
    cleaned, count = _PEM_PRIVATE_KEY.subn("[REDACTED]", cleaned)
    redactions += count
    return cleaned, redactions


def _is_sensitive_key(value: str) -> bool:
    separated = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", value)
    tokens = [token for token in re.split(r"[^a-z0-9]+", separated.lower()) if token]
    collapsed = "".join(tokens)
    if collapsed in _SENSITIVE_KEY_NAMES:
        return True
    if any(
        token
        in {
            "password",
            "passwd",
            "secret",
            "token",
            "credential",
            "credentials",
            "cookie",
            "authorization",
        }
        for token in tokens
    ):
        return True
    token_pairs = set(zip(tokens, tokens[1:]))
    if token_pairs.intersection(
        {
            ("api", "key"),
            ("access", "key"),
            ("private", "key"),
            ("webhook", "url"),
            ("client", "secret"),
            ("session", "cookie"),
        }
    ):
        return True
    return any(
        collapsed.endswith(suffix)
        for suffix in (
            "apikey",
            "password",
            "clientsecret",
            "accesstoken",
            "refreshtoken",
            "privatekey",
            "authorizationheader",
            "sessioncookie",
            "accesskey",
            "webhookurl",
            "credentials",
            "cookie",
            "token",
            "secret",
        )
    )


def _redact(value: Any) -> tuple[Any, int]:
    """Copy JSON-like data while removing secret-shaped fields and strings."""
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        count = 0
        for raw_key, raw_value in value.items():
            key = str(raw_key)
            if _is_sensitive_key(key):
                if raw_value == "[REDACTED]":
                    result[key] = raw_value
                    continue
                result[key] = "[REDACTED]"
                count += 1
                continue
            cleaned, nested_count = _redact(raw_value)
            result[key] = cleaned
            count += nested_count
        return result, count
    if isinstance(value, (list, tuple)):
        result = []
        count = 0
        for item in value:
            cleaned, nested_count = _redact(item)
            result.append(cleaned)
            count += nested_count
        return result, count
    if isinstance(value, str):
        return _redact_string(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value, 0
    raise ReviewPacketBuildError(
        f"review evidence contains unsupported value type: {type(value).__name__}"
    )


def redact_sensitive_values(value: Any) -> Any:
    """Return a redacted copy suitable for review-packet inclusion."""
    return _redact(value)[0]


def _validate_vp_manifest(manifest: Mapping[str, Any]) -> None:
    problems: list[str] = []
    if set(manifest) != _REQUIRED_VP_KEYS:
        problems.extend(
            f"missing:{key}" for key in sorted(_REQUIRED_VP_KEYS - set(manifest))
        )
        problems.extend(
            f"unexpected:{key}" for key in sorted(set(manifest) - _REQUIRED_VP_KEYS)
        )
    if manifest.get("schema_version") != "thesisforge_vp_manifest_1":
        problems.append("schema_version=thesisforge_vp_manifest_1")
    identity = manifest.get("identity")
    authority = manifest.get("current_authority")
    if (
        not isinstance(identity, Mapping)
        or set(identity) != {"name", "title", "scope", "mode"}
        or identity.get("mode") != "research_only"
        or any(
            not isinstance(identity.get(field), str)
            or not str(identity.get(field)).strip()
            for field in ("name", "title", "scope")
        )
    ):
        problems.append("identity=closed_research_only_schema")
    if not isinstance(authority, Mapping) or dict(authority) != _VP_AUTHORITY:
        problems.append("current_authority=exact_safe_contract")
    for field in ("goals", "non_negotiables"):
        values = manifest.get(field)
        if (
            not isinstance(values, list)
            or not values
            or any(not isinstance(item, str) or not item.strip() for item in values)
        ):
            problems.append(f"{field}[]")
    stages = manifest.get("promotion_stages")
    if not isinstance(stages, list) or not stages:
        problems.append("promotion_stages[]")
    else:
        observed_stages: list[int] = []
        for item in stages:
            if (
                not isinstance(item, Mapping)
                or set(item) != {"stage", "name", "exit_evidence"}
                or isinstance(item.get("stage"), bool)
                or not isinstance(item.get("stage"), int)
                or item.get("stage", -1) < 0
                or not isinstance(item.get("name"), str)
                or not item.get("name", "").strip()
                or not isinstance(item.get("exit_evidence"), str)
                or not item.get("exit_evidence", "").strip()
            ):
                problems.append("promotion_stages[]=closed_schema")
                continue
            observed_stages.append(int(item["stage"]))
        if observed_stages != list(range(len(stages))):
            problems.append("promotion_stages[]=ordered_unique_sequence")
    if not isinstance(manifest.get("mission"), str) or not manifest.get("mission", "").strip():
        problems.append("mission")
    if problems:
        raise ReviewPacketBuildError(
            "VP charter is incomplete or unsafe: "
            + ", ".join(sorted(set(problems)))
        )


def _source_record(
    path: Path,
    *,
    root: Path,
    role: str,
    maximum_bytes: int = MAX_SOURCE_BYTES,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    payload, relative = _read_bounded(
        path, root=root, maximum_bytes=maximum_bytes, label=role
    )
    digest = _sha256_bytes(payload)
    if expected_sha256 is not None and not hmac.compare_digest(
        digest, str(expected_sha256).strip().lower()
    ):
        raise ReviewPacketBuildError(f"{role} checksum does not match its verified binding")
    return {
        "path": relative,
        "sha256": digest,
        "bytes": len(payload),
        "role": role,
    }


def _preflight_loaded_builder_sources(root: Path) -> list[dict[str, Any]]:
    """Require a relocated root to contain the exact code executing this build."""
    records: list[dict[str, Any]] = []
    for relative in _BUILDER_SOURCE_PATHS:
        loaded_path = _LOADED_BUILDER_PATHS.get(relative)
        loaded_digest = _LOADED_BUILDER_SHA256.get(relative)
        if loaded_path is None or loaded_digest is None:
            raise ReviewPacketBuildError(
                "loaded evidence builder provenance is incomplete"
            )
        supplied = _source_record(
            root / relative,
            root=root,
            role="evidence_builder_source",
        )
        runtime_payload = read_bounded_regular_file(
            loaded_path,
            root=loaded_path.parent,
            maximum_bytes=MAX_SOURCE_BYTES,
            label="loaded evidence builder source",
        )
        runtime_digest = _sha256_bytes(runtime_payload)
        if (
            not hmac.compare_digest(runtime_digest, loaded_digest)
            or not hmac.compare_digest(str(supplied["sha256"]), loaded_digest)
        ):
            raise ReviewPacketBuildError(
                "supplied project root does not contain the loaded evidence builder code"
            )
        records.append(supplied)
    return records


def _locate_snapshot_by_hash(
    artifact: Mapping[str, Any],
    *,
    root: Path,
    snapshot_root: Path,
) -> tuple[Path, dict[str, Any]]:
    snapshot = artifact.get("input_snapshot")
    if not isinstance(snapshot, Mapping):
        raise ReviewPacketBuildError("canonical strategy artifact has no sealed snapshot")
    raw_path = snapshot.get("path")
    expected = str(snapshot.get("sha256") or "").strip().lower()
    if not isinstance(raw_path, str) or not raw_path.strip() or not _SHA256.fullmatch(expected):
        raise ReviewPacketBuildError("canonical strategy artifact has no sealed snapshot binding")

    raw = Path(raw_path).expanduser()
    candidates = [raw if raw.is_absolute() else root / raw]
    candidates.extend(
        [
            snapshot_root / raw.name,
            snapshot_root / f"{expected}.csv",
        ]
    )
    seen: set[str] = set()
    for candidate in candidates:
        marker = str(candidate)
        if marker in seen:
            continue
        seen.add(marker)
        try:
            payload, relative = _read_bounded(
                candidate,
                root=snapshot_root,
                maximum_bytes=MAX_SNAPSHOT_BYTES,
                label="sealed OHLCV snapshot",
            )
        except ReviewPacketBuildError:
            continue
        if hmac.compare_digest(_sha256_bytes(payload), expected):
            resolved = snapshot_root.resolve() / relative
            return resolved, {
                "path": resolved.relative_to(root.resolve()).as_posix(),
                "sha256": expected,
                "bytes": len(payload),
                "role": "sealed_ohlcv_snapshot",
            }
    raise ReviewPacketBuildError(
        "sealed OHLCV snapshot is missing, out of root, oversized, or checksum-invalid"
    )


def _preflight_implementation_sources(
    artifact: Mapping[str, Any], *, root: Path
) -> list[dict[str, Any]]:
    validation = artifact.get("validation")
    hashes = validation.get("implementation_hashes") if isinstance(validation, Mapping) else None
    if not isinstance(hashes, Mapping) or not hashes:
        raise ReviewPacketBuildError("strategy implementation hash set is unavailable")
    if len(hashes) > MAX_IMPLEMENTATION_FILES:
        raise ReviewPacketBuildError(
            "strategy implementation hash set exceeds the file-count budget"
        )
    records: list[dict[str, Any]] = []
    total_bytes = 0
    for relative, digest in sorted(hashes.items(), key=lambda item: str(item[0])):
        name = str(relative or "")
        expected = str(digest or "").strip().lower()
        if (
            not name
            or Path(name).is_absolute()
            or ".." in Path(name).parts
            or not _SHA256.fullmatch(expected)
        ):
            raise ReviewPacketBuildError("strategy implementation hash set is malformed")
        record = _source_record(
            root / name,
            root=root,
            role="strategy_implementation",
            expected_sha256=expected,
        )
        total_bytes += int(record["bytes"])
        if total_bytes > MAX_IMPLEMENTATION_TOTAL_BYTES:
            raise ReviewPacketBuildError(
                "strategy implementation sources exceed the aggregate size budget"
            )
        records.append(record)
    return records


def _preflight_prospective_sources(
    prospective_root: Path, *, root: Path
) -> list[dict[str, Any]]:
    specifications = (
        (prospective_root / "manifests", ".json", MAX_JSON_BYTES, "prospective_manifest"),
        (prospective_root / "ledgers", ".jsonl", MAX_LEDGER_BYTES, "prospective_hash_chain"),
    )
    records: list[dict[str, Any]] = []
    total_bytes = 0
    file_count = 0
    for directory, suffix, maximum, role in specifications:
        try:
            with os.scandir(directory) as iterator:
                names: list[str] = []
                entry_count = 0
                for entry in iterator:
                    entry_count += 1
                    if entry_count > MAX_PROSPECTIVE_DIRECTORY_ENTRIES:
                        raise ReviewPacketBuildError(
                            "prospective evidence directory exceeds the entry budget"
                        )
                    if entry.name.endswith(suffix):
                        names.append(entry.name)
                names.sort()
        except ReviewPacketBuildError:
            raise
        except OSError as exc:
            raise ReviewPacketBuildError(
                f"{role} directory is missing or unreadable"
            ) from exc
        for name in names:
            file_count += 1
            if file_count > MAX_PROSPECTIVE_FILES:
                raise ReviewPacketBuildError("prospective evidence exceeds the file-count budget")
            path = directory / name
            payload, relative = _read_bounded(
                path,
                root=root,
                maximum_bytes=maximum,
                label=role,
            )
            total_bytes += len(payload)
            if total_bytes > MAX_PROSPECTIVE_TOTAL_BYTES:
                raise ReviewPacketBuildError("prospective evidence exceeds the aggregate size budget")
            if suffix == ".json":
                try:
                    value = _strict_json_loads(payload)
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                    raise ReviewPacketBuildError(
                        "prospective manifest is not strict JSON"
                    ) from exc
                if not isinstance(value, dict):
                    raise ReviewPacketBuildError("prospective manifest must be an object")
                _, secret_count = _redact(value)
                if secret_count:
                    raise ReviewPacketBuildError(
                        "prospective manifest contains secret-shaped material"
                    )
            else:
                for number, line in enumerate(payload.splitlines(), start=1):
                    if not line.strip():
                        continue
                    try:
                        value = _strict_json_loads(line)
                    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                        raise ReviewPacketBuildError(
                            f"prospective ledger row {number} is not strict JSON"
                        ) from exc
                    if not isinstance(value, dict):
                        raise ReviewPacketBuildError(
                            f"prospective ledger row {number} is not an object"
                        )
                    _, secret_count = _redact(value)
                    if secret_count:
                        raise ReviewPacketBuildError(
                            "prospective ledger contains secret-shaped material"
                        )
            records.append(
                {
                    "path": relative,
                    "sha256": _sha256_bytes(payload),
                    "bytes": len(payload),
                    "role": role,
                }
            )
    return records


def _merge_source_record(
    records: dict[str, dict[str, Any]], record: Mapping[str, Any]
) -> None:
    path = str(record["path"])
    if path in records:
        if records[path]["sha256"] != record.get("sha256"):
            raise ReviewPacketBuildError("one source path produced conflicting checksums")
        roles = set(records[path].get("roles") or [records[path].get("role")])
        roles.add(str(record.get("role") or "evidence_source"))
        records[path]["roles"] = sorted(role for role in roles if role)
        records[path].pop("role", None)
        return
    records[path] = dict(record)


def _validate_regime_receipt(
    evidence: Mapping[str, Any],
    *,
    reliability_receipt: Mapping[str, Any],
    strategy_version: str,
    trusted_as_of: date,
) -> None:
    supplied = str(evidence.get("evidence_sha256") or "").strip().lower()
    body = {key: copy.deepcopy(value) for key, value in evidence.items() if key != "evidence_sha256"}
    if not _SHA256.fullmatch(supplied) or not hmac.compare_digest(
        supplied, canonical_sha256(body)
    ):
        raise ReviewPacketBuildError("descriptive regime receipt checksum is invalid")
    bindings = evidence.get("bindings")
    integrity = evidence.get("integrity")
    if not isinstance(bindings, Mapping) or not isinstance(integrity, Mapping):
        raise ReviewPacketBuildError("descriptive regime receipt has no verified bindings")
    for field in ("artifact_path", "snapshot_path"):
        bound_path = bindings.get(field)
        if (
            not isinstance(bound_path, str)
            or not bound_path
            or Path(bound_path).is_absolute()
            or ".." in Path(bound_path).parts
        ):
            raise ReviewPacketBuildError(
                "descriptive regime receipt paths must be project-root relative"
            )
    if (
        evidence.get("research_only") is not True
        or evidence.get("trusted_as_of") != trusted_as_of.isoformat()
        or reliability_receipt.get("trusted_as_of") != trusted_as_of.isoformat()
        or evidence.get("classification") != "retrospective_descriptive_only"
        or evidence.get("gate_eligible") is not False
        or evidence.get("promotion_authorized") is not False
        or evidence.get("evaluation_account_authorized") is not False
        or evidence.get("live_trading_authorized") is not False
        or integrity.get("exact_saved_strategy_replayed") is not True
        or integrity.get("implementation_hashes_verified") is not True
    ):
        raise ReviewPacketBuildError(
            "regime/stability evidence is not a verified descriptive-only receipt"
        )
    if bindings.get("strategy_version") != strategy_version:
        raise ReviewPacketBuildError("regime receipt strategy identity does not match reliability")
    if bindings.get("snapshot_sha256") != reliability_receipt.get("snapshot_sha256"):
        raise ReviewPacketBuildError("regime receipt snapshot does not match reliability")
    if bindings.get("artifact_sha256") != reliability_receipt.get("artifact_sha256"):
        raise ReviewPacketBuildError("regime receipt artifact does not match reliability")


def _ledger_rows_and_source(
    path: Path,
    *,
    root: Path,
    as_of: date,
    expected_sha256: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    payload, relative = _read_bounded(
        path,
        root=root,
        maximum_bytes=MAX_LEDGER_BYTES,
        label="prospective ledger",
    )
    digest = _sha256_bytes(payload)
    if not _SHA256.fullmatch(str(expected_sha256 or "")) or not hmac.compare_digest(
        digest, str(expected_sha256)
    ):
        raise ReviewPacketBuildError("prospective ledger checksum is invalid")
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(payload.splitlines(), start=1):
        if not line.strip():
            raise ReviewPacketBuildError(
                f"prospective ledger row {number} is blank"
            )
        try:
            row = _strict_json_loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise ReviewPacketBuildError(
                f"prospective ledger row {number} is invalid JSON"
            ) from exc
        if not isinstance(row, dict):
            raise ReviewPacketBuildError(
                f"prospective ledger row {number} is not an object"
            )
        for field in ("observed_at", "recorded_at"):
            raw = row.get(field)
            if not isinstance(raw, str):
                raise ReviewPacketBuildError(
                    f"prospective ledger row {number} has no {field} timestamp"
                )
            try:
                stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ReviewPacketBuildError(
                    f"prospective ledger row {number} has an invalid {field} timestamp"
                ) from exc
            if stamp.tzinfo is None or stamp.utcoffset() is None or stamp.date() > as_of:
                raise ReviewPacketBuildError(
                    "prospective ledger contains a naive or post-as_of timestamp"
                )
        rows.append(row)
    return rows, {
        "path": relative,
        "sha256": digest,
        "bytes": len(payload),
        "role": "prospective_hash_chain",
    }


def _validate_active_prospective_source_binding(
    manifest: Mapping[str, Any],
    *,
    ticker: str,
    artifact: Mapping[str, Any],
    snapshot_sha256: str,
    snapshot_size_bytes: int,
) -> None:
    """Bind an active registration's redundant claims to canonical evidence."""
    if manifest.get("schema_version") != "prospective_validation_v2":
        raise ReviewPacketBuildError("active prospective manifest is not v2")
    validation = artifact.get("validation")
    input_snapshot = artifact.get("input_snapshot")
    provenance = artifact.get("data_provenance")
    daily = provenance.get(f"{ticker}:1d") if isinstance(provenance, Mapping) else None
    if not all(
        isinstance(value, Mapping)
        for value in (validation, input_snapshot, daily)
    ):
        raise ReviewPacketBuildError(
            "canonical artifact lacks prospective source-binding evidence"
        )
    expected_configuration = validation.get("configuration")
    if (
        not isinstance(expected_configuration, Mapping)
        or manifest.get("configuration") != expected_configuration
    ):
        raise ReviewPacketBuildError(
            "prospective configuration does not match the canonical strategy artifact"
        )
    source = manifest.get("source_backtest")
    sealed = source.get("sealed_input") if isinstance(source, Mapping) else None
    if not isinstance(source, Mapping) or not isinstance(sealed, Mapping):
        raise ReviewPacketBuildError("prospective source binding is malformed")
    final_session = _source_date(
        daily.get("last_completed_session") or daily.get("last_bar"),
        label="canonical daily-bar final session",
    ).isoformat()
    expected_source = {
        "sha256": canonical_sha256(artifact),
        "methodology_version": artifact.get("methodology_version"),
        "validation_status": artifact.get("validation_status"),
        "promotion_eligible": validation.get("promotion_eligible"),
        "sample_size": artifact.get("sample_size"),
        "data_hash": validation.get("data_hash"),
        "sealed_input": {
            "sha256": snapshot_sha256,
            "size_bytes": snapshot_size_bytes,
            "format": "csv",
            "path_scope": "sealed_ticker_input",
            "index_timezone": input_snapshot.get("index_timezone"),
            "hash_scheme": input_snapshot.get("data_hash_scheme"),
            "final_session": final_session,
        },
    }
    if dict(source) != expected_source:
        raise ReviewPacketBuildError(
            "prospective source claims do not match the canonical artifact and snapshot"
        )


def _prospective_section(
    ticker: str,
    *,
    root: Path,
    as_of: date,
    strategy_version: str,
    artifact: Mapping[str, Any],
    snapshot_sha256: str,
    snapshot_size_bytes: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    prospective_root = root / "data" / "research" / "prospective"
    try:
        audit = audit_prospective_ledgers(prospective_root=prospective_root)
    except (OSError, TypeError, ValueError) as exc:
        raise ReviewPacketBuildError("prospective ledger audit could not be completed") from exc
    if audit.get("status") != "valid_local_chains":
        raise ReviewPacketBuildError("prospective ledger audit is not a valid local chain set")
    candidates = [
        row
        for row in audit.get("candidates") or []
        if isinstance(row, Mapping) and row.get("ticker") == ticker
    ]
    active = [row for row in candidates if row.get("lifecycle_status") == "active_v2"]
    if len(active) != 1:
        raise ReviewPacketBuildError(
            "exactly one active v2 prospective candidate is required for review"
        )
    if active[0].get("strategy_version") != strategy_version:
        raise ReviewPacketBuildError("active prospective strategy identity does not match")

    source_records: list[dict[str, Any]] = []
    safe_candidates: list[dict[str, Any]] = []
    for candidate in sorted(candidates, key=lambda row: str(row.get("manifest_sha256"))):
        verification = candidate.get("verification")
        contract = candidate.get("reliability_contract")
        digest = str(candidate.get("manifest_sha256") or "").strip().lower()
        if (
            not isinstance(verification, Mapping)
            or not isinstance(contract, Mapping)
            or verification.get("valid") is not True
            or verification.get("tamper_evident") is not True
            or verification.get("immutable_ledger") is not False
            or verification.get("external_anchor_verified") is not False
            or not _SHA256.fullmatch(digest)
            or candidate.get("research_only") is not True
            or candidate.get("evaluation_account_authorized") is not False
            or candidate.get("live_trading_authorized") is not False
        ):
            raise ReviewPacketBuildError("prospective candidate failed local safety checks")
        active_v2_candidate = candidate.get("lifecycle_status") == "active_v2"
        if (
            contract.get("prospective") is not active_v2_candidate
            or contract.get("strategy_frozen") is not active_v2_candidate
            or contract.get("strategy_version") != candidate.get("strategy_version")
            or contract.get("ledger_sha256") != verification.get("ledger_sha256")
            or contract.get("immutable_ledger") is not False
        ):
            raise ReviewPacketBuildError(
                "prospective reliability contract contradicts its verified local chain"
            )

        registered_at = str(candidate.get("registered_at") or "")
        try:
            registered = datetime.fromisoformat(registered_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ReviewPacketBuildError("prospective registration timestamp is invalid") from exc
        if registered.tzinfo is None or registered.utcoffset() is None or registered.date() > as_of:
            raise ReviewPacketBuildError("prospective registration is naive or post-as_of")

        raw_manifest_path = Path(str(candidate.get("manifest_path") or ""))
        manifest, manifest_bytes, manifest_relative = _read_json_object(
            raw_manifest_path,
            root=root,
            maximum_bytes=MAX_JSON_BYTES,
            label="prospective manifest",
        )
        manifest_body = {
            key: copy.deepcopy(value)
            for key, value in manifest.items()
            if key != "manifest_sha256"
        }
        if (
            manifest.get("manifest_sha256") != digest
            or canonical_sha256(manifest_body) != digest
        ):
            raise ReviewPacketBuildError(
                "prospective manifest changed or does not match its audit binding"
            )
        if (
            manifest.get("ticker") != candidate.get("ticker")
            or manifest.get("strategy_version") != candidate.get("strategy_version")
            or manifest.get("created_at") != candidate.get("registered_at")
            or manifest.get("first_eligible_session")
            != candidate.get("first_eligible_session")
        ):
            raise ReviewPacketBuildError(
                "prospective audit fields do not match the bound manifest"
            )
        if active_v2_candidate:
            _validate_active_prospective_source_binding(
                manifest,
                ticker=ticker,
                artifact=artifact,
                snapshot_sha256=snapshot_sha256,
                snapshot_size_bytes=snapshot_size_bytes,
            )
        manifest_record = {
            "path": manifest_relative,
            "sha256": _sha256_bytes(manifest_bytes),
            "bytes": len(manifest_bytes),
            "role": "prospective_manifest",
        }
        ledger_path = prospective_root / "ledgers" / f"{digest}.jsonl"
        ledger_rows, ledger_record = _ledger_rows_and_source(
            ledger_path,
            root=root,
            as_of=as_of,
            expected_sha256=str(verification.get("ledger_sha256") or ""),
        )
        if len(ledger_rows) != verification.get("event_count"):
            raise ReviewPacketBuildError("prospective ledger event count changed during audit")
        source_records.extend([manifest_record, ledger_record])

        safe_candidate = {
                key: copy.deepcopy(candidate.get(key))
                for key in (
                    "schema_version",
                    "ticker",
                    "strategy_version",
                    "manifest_sha256",
                    "registered_at",
                    "first_eligible_session",
                    "supersedes_manifest_sha256",
                    "historically_qualified_at_registration",
                    "event_count",
                    "decision_count",
                    "closed_observation_count",
                    "abstention_count",
                    "outage_count",
                    "signal_evaluated_count",
                    "operational_coverage",
                    "net_expectancy_r",
                    "verification",
                    "reliability_contract",
                    "research_only",
                    "evaluation_account_authorized",
                    "live_trading_authorized",
                    "lifecycle_status",
                )
            }
        safe_contract = copy.deepcopy(dict(contract))
        safe_contract["canonical_source_verified"] = active_v2_candidate
        safe_candidate["reliability_contract"] = safe_contract
        safe_candidates.append(safe_candidate)

    section: dict[str, Any] = {
        "schema_version": audit.get("schema_version"),
        "status": audit.get("status"),
        "scope": audit.get("scope"),
        "ticker": ticker,
        "candidate_count": len(safe_candidates),
        "active_v2_count": len(active),
        "valid_chain_count": len(safe_candidates),
        "candidates": safe_candidates,
        "independently_immutable": False,
        "external_anchor_verified": False,
        "classification": "local_tamper_evident_not_independent_attestation",
        "research_only": True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
    }
    section["audit_sha256"] = canonical_sha256(section)
    return section, source_records


def _order_flow_section(
    ticker: str,
    *,
    as_of: date,
    artifact: Mapping[str, Any],
    reliability_packet: Mapping[str, Any],
) -> dict[str, Any]:
    builder = reliability_packet.get("builder")
    if not isinstance(builder, Mapping):
        raise ReviewPacketBuildError("reliability packet has no verified builder receipt")
    provenance = artifact.get("data_provenance")
    daily = provenance.get(f"{ticker}:1d") if isinstance(provenance, Mapping) else None
    if not isinstance(daily, Mapping):
        raise ReviewPacketBuildError("sealed daily-bar provenance is unavailable")
    data_hash = str(daily.get("data_hash") or "").strip().lower()
    expected_data_hash = str(builder.get("source_frame_fingerprint_expected") or "")
    last_bar_date = _source_date(
        daily.get("last_bar"), label="sealed daily-bar as_of date"
    )
    last_bar = last_bar_date.isoformat()
    if (
        not _SHA256.fullmatch(data_hash)
        or data_hash != expected_data_hash
        or last_bar_date > as_of
        or builder.get("source_frame_verified") is not True
        or builder.get("sealed_snapshot_verified") is not True
    ):
        raise ReviewPacketBuildError("daily-bar provenance does not match verified reliability")

    declaration = {
        "datasets": [
            {
                "source_name": "sealed aggregate daily OHLCV research snapshot",
                "kind": "bar",
                "fields": ["timestamp", "open", "high", "low", "close", "volume"],
                "interval": "1d",
                "as_of": last_bar,
                "data_sha256": data_hash,
                "timestamp_ordered": True,
            }
        ],
        "requested_features": list(_ORDER_FLOW_FEATURES),
        "provenance_attestation": {
            "manifest_sha256": builder.get("canonical_source_payload_sha256"),
            "verified_at": as_of.isoformat(),
            "verifier_id": "thesisforge_reliability_path_verifier_v1",
            "verification_method": (
                "sealed snapshot checksum plus OHLCV schema and timestamp validation"
            ),
            "dataset_hashes_recomputed": True,
            "schema_validated": True,
            "timestamp_order_validated": True,
            "no_future_records_validated": True,
            # No frozen, checksum-bound ICT definition bundle currently exists.
            "definition_hashes_recomputed": False,
        },
    }
    capability = audit_order_flow_capability(declaration, as_of=as_of)
    inventory = current_implementation_audit()
    if (
        capability.get("research_only") is not True
        or capability.get("evaluation_account_authorized") is not False
        or capability.get("live_trading_authorized") is not False
        or capability.get("provider_calls_performed") != 0
        or capability.get("broker_calls_performed") != 0
        or inventory.get("research_only") is not True
        or inventory.get("live_trading_authorized") is not False
        or inventory.get("provider_calls_performed") != 0
        or inventory.get("broker_calls_performed") != 0
    ):
        raise ReviewPacketBuildError("order-flow capability audit has unsafe authority state")
    return {
        "declaration": declaration,
        "implementation_inventory": inventory,
        "capability_audit": capability,
        "classification": (
            "bar_proxies_only_unless_feature_audit_explicitly_reports_measured_support"
        ),
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "research_only": True,
    }


def _component_hashes(evidence: Mapping[str, Any]) -> dict[str, str]:
    return {
        str(name): canonical_sha256(value)
        for name, value in sorted(evidence.items(), key=lambda item: str(item[0]))
    }


def build_independent_review_packet(
    ticker: str,
    *,
    as_of: Any,
    project_root: Path | str | None = None,
) -> dict[str, Any]:
    """Build a deterministic read-only packet from canonical local evidence.

    Failure raises :class:`ReviewPacketBuildError`; this function never returns
    a partially verified handoff.  A successfully built packet still has
    ``status=NOT_READY`` because a local export cannot provide independent
    review, an external anchor, human approval, or trading authority.
    """
    symbol = _normalise_ticker(ticker)
    trusted_as_of = _explicit_date(as_of)
    root = (
        Path(project_root).expanduser().resolve()
        if project_root is not None
        else Path(__file__).resolve().parents[2]
    )
    if not root.is_dir():
        raise ReviewPacketBuildError("project root is missing or is not a directory")

    source_records: dict[str, dict[str, Any]] = {}
    for record in _preflight_loaded_builder_sources(root):
        _merge_source_record(
            source_records,
            record,
        )
    vp_path = root / "configs" / "vp_manifest.json"
    manifest, manifest_bytes, manifest_relative = _read_json_object(
        vp_path, root=root, label="VP charter"
    )
    _validate_vp_manifest(manifest)
    _merge_source_record(
        source_records,
        {
            "path": manifest_relative,
            "sha256": _sha256_bytes(manifest_bytes),
            "bytes": len(manifest_bytes),
            "role": "vp_charter",
        },
    )

    artifact_path = (
        root / "data" / "research" / "companies" / symbol / "strategy_backtests.json"
    )
    artifact, artifact_bytes, artifact_relative = _read_json_object(
        artifact_path, root=root, label="canonical strategy backtest"
    )
    _, artifact_secret_count = _redact(artifact)
    if artifact_secret_count:
        raise ReviewPacketBuildError(
            "canonical strategy artifact contains secret-shaped material"
        )
    snapshot_root = root / "reports" / "backtests" / symbol / "inputs"
    snapshot_path, snapshot_record = _locate_snapshot_by_hash(
        artifact,
        root=root,
        snapshot_root=snapshot_root,
    )
    _merge_source_record(source_records, snapshot_record)
    for record in _preflight_implementation_sources(artifact, root=root):
        _merge_source_record(source_records, record)
    prospective_root = root / "data" / "research" / "prospective"
    prospective_preflight = _preflight_prospective_sources(
        prospective_root, root=root
    )
    for record in prospective_preflight:
        _merge_source_record(source_records, record)
    try:
        verified = build_verified_reliability_result(
            artifact_path,
            as_of=trusted_as_of,
            allowed_snapshot_root=snapshot_root,
            snapshot_path_override=snapshot_path,
        )
        receipt_valid = verify_reliability_receipt(
            verified,
            strategy_backtest_path=artifact_path,
            allowed_snapshot_root=snapshot_root,
            snapshot_path_override=snapshot_path,
        )
    except (OSError, TypeError, ValueError, pd.errors.ParserError) as exc:
        raise ReviewPacketBuildError("verified reliability receipt could not be built") from exc
    if not receipt_valid:
        raise ReviewPacketBuildError("verified reliability receipt did not validate")
    receipt = verified.get("receipt")
    result = verified.get("result")
    reliability_packet = verified.get("packet")
    if not all(isinstance(value, Mapping) for value in (receipt, result, reliability_packet)):
        raise ReviewPacketBuildError("verified reliability bundle is malformed")
    if (
        receipt.get("research_only") is not True
        or receipt.get("evaluation_account_authorized") is not False
        or receipt.get("live_trading_authorized") is not False
        or result.get("research_only") is not True
        or result.get("evaluation_account_authorized") is not False
        or result.get("live_trading_authorized") is not False
    ):
        raise ReviewPacketBuildError("reliability bundle has unsafe authority state")
    strategy_version = str(
        ((result.get("normalised_evidence") or {}).get("methodology") or {}).get(
            "strategy_version"
        )
        or ""
    )
    if not strategy_version:
        raise ReviewPacketBuildError("reliability bundle has no canonical strategy identity")
    if _sha256_bytes(artifact_bytes) != receipt.get("artifact_sha256"):
        raise ReviewPacketBuildError("strategy artifact changed during reliability audit")
    _merge_source_record(
        source_records,
        {
            "path": artifact_relative,
            "sha256": receipt.get("artifact_sha256"),
            "bytes": len(artifact_bytes),
            "role": "canonical_strategy_backtest",
        },
    )

    if snapshot_record.get("sha256") != receipt.get("snapshot_sha256"):
        raise ReviewPacketBuildError("sealed snapshot changed during reliability audit")

    try:
        regime = build_exact_strategy_regime_stability(
            artifact_path,
            as_of=trusted_as_of,
            allowed_snapshot_root=snapshot_root,
            strategy_source_root=root,
            snapshot_path_override=snapshot_path,
        )
    except (OSError, TypeError, ValueError, pd.errors.ParserError) as exc:
        raise ReviewPacketBuildError(
            "descriptive regime/stability receipt could not be built"
        ) from exc
    _validate_regime_receipt(
        regime,
        reliability_receipt=receipt,
        strategy_version=strategy_version,
        trusted_as_of=trusted_as_of,
    )

    regime_bindings = regime.get("bindings") or {}
    implementation_hashes = regime_bindings.get("implementation_hashes_verified")
    if not isinstance(implementation_hashes, Mapping) or not implementation_hashes:
        raise ReviewPacketBuildError("strategy implementation hash set is unavailable")
    for relative, digest in sorted(implementation_hashes.items()):
        if not isinstance(relative, str) or not _SHA256.fullmatch(str(digest or "")):
            raise ReviewPacketBuildError("strategy implementation hash set is malformed")
        _merge_source_record(
            source_records,
            _source_record(
                root / relative,
                root=root,
                role="strategy_implementation",
                expected_sha256=str(digest),
            ),
        )

    prospective, prospective_sources = _prospective_section(
        symbol,
        root=root,
        as_of=trusted_as_of,
        strategy_version=strategy_version,
        artifact=artifact,
        snapshot_sha256=str(receipt.get("snapshot_sha256") or ""),
        snapshot_size_bytes=int(snapshot_record.get("bytes") or 0),
    )
    for record in prospective_sources:
        _merge_source_record(source_records, record)

    order_flow = _order_flow_section(
        symbol,
        as_of=trusted_as_of,
        artifact=artifact,
        reliability_packet=reliability_packet,
    )

    evidence = {
        "vp_charter": {
            "manifest": manifest,
            "manifest_sha256": canonical_sha256(manifest),
            "validation": {
                "required_contract_present": True,
                "unsafe_authority_fields": [],
                "mode": "research_only",
            },
        },
        "verified_reliability": {
            "bundle": verified,
            "receipt_verified_against_paths": True,
            "local_status": result.get("status"),
            "review_packet_effect": "cannot_upgrade_status_or_authority",
        },
        "descriptive_regime_stability": regime,
        "prospective_ledger": prospective,
        "order_flow_capability": order_flow,
    }
    raw_packet: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "builder_version": BUILDER_VERSION,
        "ticker": symbol,
        "trusted_as_of": trusted_as_of.isoformat(),
        "classification": "LOCAL_EXPORT_NOT_INDEPENDENT_ATTESTATION",
        "status": STATUS_NOT_READY,
        "status_reason": (
            "The local evidence is not promotion-ready and this export contains no "
            "independent review, reviewer signature, external ledger anchor, human "
            "approval, evaluation-account authorization, or live-trading authority."
        ),
        "strategy_version": strategy_version,
        "evidence": evidence,
        "review_state": {
            "reviewer_identity": None,
            "reviewed_at": None,
            "decision": "NOT_REVIEWED",
            "reviewer_approval_present": False,
            "independent_attestation_present": False,
            "digital_signature_present": False,
            "external_anchor_verified": False,
            "conflict_of_interest_reviewed": False,
        },
        "authority": {
            "research_only": True,
            "requires_explicit_human_approval": True,
            "evaluation_account_authorized": False,
            "live_trading_authorized": False,
            "may_place_orders": False,
            "may_control_broker_or_evaluation_accounts": False,
            "may_override_evidence_gates": False,
        },
        "external_reviewer_requirements": [
            "Independently obtain the exact source tree and verify every listed source-file hash.",
            "Recompute the artifact, snapshot, packet, result, policy, regime, and prospective-ledger hashes.",
            "Independently validate market-data licensing, completeness, corporate-action handling, timestamps, and session calendars.",
            "Confirm the historical holdout was frozen before inspection; the current receipt explicitly does not prove this.",
            "Review adverse and under-sampled regimes, uncertainty intervals, execution assumptions, slippage, and drawdown calculations.",
            "Require externally anchored prospective shadow evidence for the full minimum duration and sample before paper qualification.",
            "Review a separate reconciled paper ledger, risk breaches, P&L concentration, kill-switch drill, and outage procedure.",
            "Verify any true order-flow claims against entitled trade/quote/depth data and frozen feature definitions; OHLCV proxies are insufficient.",
            "Record reviewer identity, conflicts, methods, exceptions, decision, timestamp, and digital signature in a separate immutable attestation.",
            "Obtain explicit human approval only after every required gate passes; never infer approval from this packet.",
        ],
        "limitations": [
            "Content hashes and local replay demonstrate reproducibility, not truth, independence, immutability, or profitability.",
            "The regime/stability receipt is retrospective descriptive evidence and is gate-ineligible because its policy was not preregistered before the sample was observed.",
            "The prospective ledger is locally tamper-evident but is neither independently immutable nor externally anchored.",
            "The order-flow audit distinguishes aggregate-bar proxies from trade-, quote-, depth-, and order-event measurements.",
            "No system can know with certainty why, when, or for how long a security will move.",
        ],
    }
    final_prospective_preflight = _preflight_prospective_sources(
        prospective_root, root=root
    )
    prospective_fingerprint = lambda rows: sorted(
        (row["path"], row["sha256"], row["bytes"], row["role"])
        for row in rows
    )
    if prospective_fingerprint(final_prospective_preflight) != prospective_fingerprint(
        prospective_preflight
    ):
        raise ReviewPacketBuildError(
            "prospective evidence changed while the review packet was built"
        )
    for relative, record in sorted(source_records.items()):
        payload, observed_relative = _read_bounded(
            root / relative,
            root=root,
            maximum_bytes=MAX_SOURCE_BYTES,
            label="review packet source",
        )
        if (
            observed_relative != relative
            or len(payload) != record.get("bytes")
            or not hmac.compare_digest(
                _sha256_bytes(payload), str(record.get("sha256") or "")
            )
        ):
            raise ReviewPacketBuildError(
                "a bound source changed while the review packet was built"
            )

    ordered_sources = [source_records[path] for path in sorted(source_records)]
    raw_packet["bindings"] = {
        "component_sha256": _component_hashes(raw_packet["evidence"]),
        "source_files": ordered_sources,
        "source_manifest_sha256": canonical_sha256(ordered_sources),
        "strategy_implementation_manifest_sha256": regime_bindings.get(
            "strategy_manifest_sha256"
        ),
        "reliability_receipt_sha256": receipt.get("receipt_sha256"),
        "regime_evidence_sha256": regime.get("evidence_sha256"),
        "prospective_audit_sha256": prospective.get("audit_sha256"),
    }
    scanned, redaction_count = _redact(raw_packet)
    if not isinstance(scanned, dict):  # pragma: no cover - controlled shape
        raise ReviewPacketBuildError("review packet could not be normalized")
    if redaction_count:
        raise ReviewPacketBuildError(
            "review evidence contains secret-shaped material; refusing export rather than invalidating evidence hashes"
        )
    raw_packet = scanned
    raw_packet["redaction"] = {
        "policy": "fail closed when secret-shaped keys or values are detected; canonical evidence is never rewritten",
        "secret_scan_passed": True,
        "redacted_value_count": 0,
    }
    raw_packet["packet_sha256"] = canonical_sha256(raw_packet)
    return raw_packet


def _structurally_valid(packet: Mapping[str, Any]) -> bool:
    top_keys = {
        "schema_version",
        "builder_version",
        "ticker",
        "trusted_as_of",
        "classification",
        "status",
        "status_reason",
        "strategy_version",
        "evidence",
        "review_state",
        "authority",
        "external_reviewer_requirements",
        "limitations",
        "bindings",
        "redaction",
        "packet_sha256",
    }
    if (
        not isinstance(packet, Mapping)
        or set(packet) != top_keys
        or packet.get("schema_version") != SCHEMA_VERSION
        or packet.get("builder_version") != BUILDER_VERSION
        or packet.get("classification")
        != "LOCAL_EXPORT_NOT_INDEPENDENT_ATTESTATION"
        or packet.get("status") != STATUS_NOT_READY
        or not _TICKER.fullmatch(str(packet.get("ticker") or ""))
    ):
        return False
    try:
        if _explicit_date(packet.get("trusted_as_of")).isoformat() != packet.get(
            "trusted_as_of"
        ):
            return False
    except ReviewPacketBuildError:
        return False
    supplied_hash = str(packet.get("packet_sha256") or "").strip().lower()
    if not _SHA256.fullmatch(supplied_hash):
        return False
    body = {key: copy.deepcopy(value) for key, value in packet.items() if key != "packet_sha256"}
    if not hmac.compare_digest(supplied_hash, canonical_sha256(body)):
        return False
    authority = packet.get("authority")
    review = packet.get("review_state")
    evidence = packet.get("evidence")
    bindings = packet.get("bindings")
    if not all(isinstance(value, Mapping) for value in (authority, review, evidence, bindings)):
        return False
    expected_authority = {
        "research_only": True,
        "requires_explicit_human_approval": True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "may_place_orders": False,
        "may_control_broker_or_evaluation_accounts": False,
        "may_override_evidence_gates": False,
    }
    expected_review = {
        "reviewer_identity": None,
        "reviewed_at": None,
        "decision": "NOT_REVIEWED",
        "reviewer_approval_present": False,
        "independent_attestation_present": False,
        "digital_signature_present": False,
        "external_anchor_verified": False,
        "conflict_of_interest_reviewed": False,
    }
    if (
        dict(authority) != expected_authority
        or dict(review) != expected_review
        or set(evidence)
        != {
            "vp_charter",
            "verified_reliability",
            "descriptive_regime_stability",
            "prospective_ledger",
            "order_flow_capability",
        }
    ):
        return False
    vp = evidence.get("vp_charter")
    reliability = evidence.get("verified_reliability")
    regime = evidence.get("descriptive_regime_stability")
    prospective = evidence.get("prospective_ledger")
    order_flow = evidence.get("order_flow_capability")
    if not all(
        isinstance(value, Mapping)
        for value in (vp, reliability, regime, prospective, order_flow)
    ):
        return False
    manifest = vp.get("manifest")
    try:
        if not isinstance(manifest, Mapping):
            return False
        _validate_vp_manifest(manifest)
    except ReviewPacketBuildError:
        return False
    if vp.get("manifest_sha256") != canonical_sha256(manifest):
        return False
    bundle = reliability.get("bundle")
    if not isinstance(bundle, Mapping):
        return False
    receipt = bundle.get("receipt")
    result = bundle.get("result")
    if not isinstance(receipt, Mapping) or not isinstance(result, Mapping):
        return False
    if (
        reliability.get("receipt_verified_against_paths") is not True
        or reliability.get("local_status") != result.get("status")
        or reliability.get("review_packet_effect")
        != "cannot_upgrade_status_or_authority"
        or receipt.get("trusted_as_of") != packet.get("trusted_as_of")
        or result.get("evaluated_as_of") != packet.get("trusted_as_of")
        or any(
            row.get("research_only") is not True
            or row.get("evaluation_account_authorized") is not False
            or row.get("live_trading_authorized") is not False
            for row in (receipt, result)
        )
    ):
        return False
    regime_body = {
        key: copy.deepcopy(value)
        for key, value in regime.items()
        if key != "evidence_sha256"
    }
    regime_bindings = regime.get("bindings")
    if not isinstance(regime_bindings, Mapping):
        return False
    for field in ("artifact_path", "snapshot_path"):
        bound_path = regime_bindings.get(field)
        if (
            not isinstance(bound_path, str)
            or not bound_path
            or Path(bound_path).is_absolute()
            or ".." in Path(bound_path).parts
        ):
            return False
    if (
        regime.get("research_only") is not True
        or regime.get("trusted_as_of") != packet.get("trusted_as_of")
        or regime.get("classification") != "retrospective_descriptive_only"
        or regime.get("gate_eligible") is not False
        or regime.get("promotion_authorized") is not False
        or regime.get("evaluation_account_authorized") is not False
        or regime.get("live_trading_authorized") is not False
        or regime.get("evidence_sha256") != canonical_sha256(regime_body)
    ):
        return False
    prospective_body = {
        key: copy.deepcopy(value)
        for key, value in prospective.items()
        if key != "audit_sha256"
    }
    if (
        prospective.get("classification")
        != "local_tamper_evident_not_independent_attestation"
        or prospective.get("research_only") is not True
        or prospective.get("independently_immutable") is not False
        or prospective.get("external_anchor_verified") is not False
        or prospective.get("evaluation_account_authorized") is not False
        or prospective.get("live_trading_authorized") is not False
        or prospective.get("audit_sha256") != canonical_sha256(prospective_body)
    ):
        return False
    candidates = prospective.get("candidates")
    if not isinstance(candidates, list):
        return False
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            return False
        verification = candidate.get("verification")
        contract = candidate.get("reliability_contract")
        if not isinstance(verification, Mapping) or not isinstance(contract, Mapping):
            return False
        active_v2_candidate = candidate.get("lifecycle_status") == "active_v2"
        if (
            candidate.get("research_only") is not True
            or candidate.get("evaluation_account_authorized") is not False
            or candidate.get("live_trading_authorized") is not False
            or verification.get("valid") is not True
            or verification.get("immutable_ledger") is not False
            or verification.get("external_anchor_verified") is not False
            or contract.get("prospective") is not active_v2_candidate
            or contract.get("strategy_frozen") is not active_v2_candidate
            or contract.get("strategy_version") != candidate.get("strategy_version")
            or contract.get("ledger_sha256") != verification.get("ledger_sha256")
            or contract.get("immutable_ledger") is not False
            or contract.get("canonical_source_verified") is not active_v2_candidate
        ):
            return False
    capability = order_flow.get("capability_audit")
    inventory = order_flow.get("implementation_inventory")
    if (
        not isinstance(capability, Mapping)
        or not isinstance(inventory, Mapping)
        or order_flow.get("research_only") is not True
        or order_flow.get("evaluation_account_authorized") is not False
        or order_flow.get("live_trading_authorized") is not False
        or capability.get("research_only") is not True
        or capability.get("evaluation_account_authorized") is not False
        or capability.get("live_trading_authorized") is not False
        or capability.get("provider_calls_performed") != 0
        or capability.get("broker_calls_performed") != 0
        or inventory.get("research_only") is not True
        or inventory.get("live_trading_authorized") is not False
        or inventory.get("provider_calls_performed") != 0
        or inventory.get("broker_calls_performed") != 0
    ):
        return False
    expected_components = _component_hashes(evidence)
    if set(bindings) != {
        "component_sha256",
        "source_files",
        "source_manifest_sha256",
        "strategy_implementation_manifest_sha256",
        "reliability_receipt_sha256",
        "regime_evidence_sha256",
        "prospective_audit_sha256",
    }:
        return False
    if bindings.get("component_sha256") != expected_components:
        return False
    sources = bindings.get("source_files")
    if not isinstance(sources, list) or not sources:
        return False
    if sources != sorted(sources, key=lambda row: str(row.get("path"))):
        return False
    for source in sources:
        if not isinstance(source, Mapping):
            return False
        if set(source) not in (
            {"path", "sha256", "bytes", "role"},
            {"path", "sha256", "bytes", "roles"},
        ):
            return False
        if (
            not isinstance(source.get("path"), str)
            or Path(source["path"]).is_absolute()
            or ".." in Path(source["path"]).parts
            or not _SHA256.fullmatch(str(source.get("sha256") or ""))
            or isinstance(source.get("bytes"), bool)
            or not isinstance(source.get("bytes"), int)
            or source.get("bytes") < 0
        ):
            return False
    if bindings.get("source_manifest_sha256") != canonical_sha256(sources):
        return False
    redaction = packet.get("redaction")
    if redaction != {
        "policy": "fail closed when secret-shaped keys or values are detected; canonical evidence is never rewritten",
        "secret_scan_passed": True,
        "redacted_value_count": 0,
    }:
        return False
    scan_target = {
        key: value for key, value in packet.items() if key != "redaction"
    }
    sanitized, redaction_count = _redact(scan_target)
    if sanitized != scan_target or redaction_count:
        return False
    return True


def verify_review_packet(
    packet: Mapping[str, Any],
    *,
    project_root: Path | str,
) -> bool:
    """Rebuild from canonical local paths and compare the complete packet.

    A caller-recomputable JSON digest is not authentication, so this public
    verifier always requires a project root and re-runs every local audit.
    Success is still not an independent signature or reviewer attestation.
    """
    try:
        if not _structurally_valid(packet):
            return False
        rebuilt = build_independent_review_packet(
            str(packet.get("ticker") or ""),
            as_of=packet.get("trusted_as_of"),
            project_root=project_root,
        )
        return hmac.compare_digest(
            canonical_sha256(packet), canonical_sha256(rebuilt)
        )
    except Exception:
        return False


def write_review_packet(
    packet: Mapping[str, Any],
    output_path: Path | str,
    *,
    project_root: Path | str,
    allowed_output_root: Path | str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Write only after a full root-bound rebuild verifies the packet."""
    try:
        trusted_root = Path(project_root).expanduser().resolve()
        output_root = (
            Path(allowed_output_root).expanduser().resolve()
            if allowed_output_root is not None
            else trusted_root
        )
        stable_packet = copy.deepcopy(dict(packet))
    except Exception as exc:
        raise ReviewPacketBuildError("refusing to write an invalid review packet") from exc
    if not verify_review_packet(stable_packet, project_root=trusted_root):
        raise ReviewPacketBuildError("refusing to write an invalid review packet")
    if not isinstance(output_path, (str, os.PathLike)) or not str(output_path).strip():
        raise ReviewPacketBuildError("an explicit output path is required")
    if overwrite:
        raise ReviewPacketBuildError(
            "review packets are immutable exports; choose a new explicit path"
        )
    raw_destination = Path(output_path).expanduser()
    destination = Path(
        os.path.abspath(
            raw_destination
            if raw_destination.is_absolute()
            else output_root / raw_destination
        )
    )
    if not destination.is_relative_to(output_root):
        raise ReviewPacketBuildError(
            "review packet destination must remain inside its explicit output root"
        )
    try:
        encoded = (
            json.dumps(
                stable_packet,
                indent=2,
                sort_keys=True,
                ensure_ascii=False,
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ReviewPacketBuildError("refusing to write an invalid review packet") from exc
    opened: list[int] = []
    temporary_name: str | None = None
    temporary_identity: tuple[int, int] | None = None
    published_identity: tuple[int, int] | None = None
    published = False
    publication_ready = False
    completed = False
    current_fd: int | None = None
    try:
        current_fd = os.open(
            output_root,
            os.O_RDONLY
            | getattr(os, "O_DIRECTORY", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0),
        )
        opened.append(current_fd)
        for part in destination.parent.relative_to(output_root).parts:
            parent_fd = current_fd
            try:
                current_fd = os.open(
                    part,
                    os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_NOFOLLOW", 0)
                    | getattr(os, "O_CLOEXEC", 0),
                    dir_fd=parent_fd,
                )
            except FileNotFoundError:
                try:
                    os.mkdir(part, 0o700, dir_fd=parent_fd)
                    os.fsync(parent_fd)
                except FileExistsError:
                    pass
                current_fd = os.open(
                    part,
                    os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_NOFOLLOW", 0)
                    | getattr(os, "O_CLOEXEC", 0),
                    dir_fd=parent_fd,
                )
            opened.append(current_fd)
        destination_parent = os.fstat(current_fd)
        destination_parent_identity = (
            destination_parent.st_dev,
            destination_parent.st_ino,
        )
        try:
            existing = os.stat(
                destination.name,
                dir_fd=current_fd,
                follow_symlinks=False,
            )
        except FileNotFoundError:
            existing = None
        if existing is not None:
            if stat.S_ISLNK(existing.st_mode):
                raise ReviewPacketBuildError(
                    "review packet destination may not be a symlink"
                )
            if stat.S_ISDIR(existing.st_mode):
                raise ReviewPacketBuildError(
                    "review packet destination is a directory"
                )
            raise FileExistsError(destination)
        descriptor: int | None = None
        for _ in range(16):
            candidate = f".{destination.name}.{secrets.token_hex(12)}.tmp"
            try:
                descriptor = os.open(
                    candidate,
                    os.O_WRONLY
                    | os.O_CREAT
                    | os.O_EXCL
                    | getattr(os, "O_NOFOLLOW", 0)
                    | getattr(os, "O_CLOEXEC", 0),
                    0o600,
                    dir_fd=current_fd,
                )
            except FileExistsError:
                continue
            temporary_name = candidate
            break
        if descriptor is None or temporary_name is None:
            raise ReviewPacketBuildError(
                "could not allocate a unique temporary review packet"
            )
        temporary_stat = os.fstat(descriptor)
        temporary_identity = (temporary_stat.st_dev, temporary_stat.st_ino)
        try:
            stream = os.fdopen(descriptor, "wb")
            descriptor = None
        finally:
            if descriptor is not None:
                os.close(descriptor)
        with stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
            written = os.fstat(stream.fileno())
            if (
                (written.st_dev, written.st_ino) != temporary_identity
                or not stat.S_ISREG(written.st_mode)
                or written.st_size != len(encoded)
            ):
                raise ReviewPacketBuildError(
                    "temporary review packet changed while it was written"
                )
            os.link(
                temporary_name,
                destination.name,
                src_dir_fd=current_fd,
                dst_dir_fd=current_fd,
                follow_symlinks=False,
            )
            published = True
            published_identity = temporary_identity
            linked = os.stat(
                destination.name,
                dir_fd=current_fd,
                follow_symlinks=False,
            )
            if (
                (linked.st_dev, linked.st_ino) != published_identity
                or not stat.S_ISREG(linked.st_mode)
                or linked.st_size != len(encoded)
            ):
                raise ReviewPacketBuildError(
                    "published review packet does not match its temporary file"
                )
            os.fsync(current_fd)
            current_temp = os.stat(
                temporary_name,
                dir_fd=current_fd,
                follow_symlinks=False,
            )
            if (
                (current_temp.st_dev, current_temp.st_ino)
                != temporary_identity
            ):
                raise ReviewPacketBuildError(
                    "temporary review packet changed before cleanup"
                )
            os.unlink(temporary_name, dir_fd=current_fd)
            temporary_name = None
            os.fsync(current_fd)
            final_stat = os.stat(
                destination.name,
                dir_fd=current_fd,
                follow_symlinks=False,
            )
            if (
                (final_stat.st_dev, final_stat.st_ino) != published_identity
                or not stat.S_ISREG(final_stat.st_mode)
                or final_stat.st_size != len(encoded)
            ):
                raise ReviewPacketBuildError(
                    "published review packet changed before completion"
                )
            observed_payload, observed_relative = _read_bounded(
                destination,
                root=output_root,
                maximum_bytes=len(encoded),
                label="published review packet",
            )
            if (
                observed_relative
                != destination.relative_to(output_root).as_posix()
                or observed_payload != encoded
            ):
                raise ReviewPacketBuildError(
                    "published review packet failed final path-bound validation"
                )
            revalidated_fd = _open_existing_directory_relative(
                output_root,
                destination.parent.relative_to(output_root),
            )
            try:
                revalidated_parent = os.fstat(revalidated_fd)
                if (
                    revalidated_parent.st_dev,
                    revalidated_parent.st_ino,
                ) != destination_parent_identity:
                    raise ReviewPacketBuildError(
                        "review packet destination parent changed during publication"
                    )
            finally:
                os.close(revalidated_fd)
            publication_ready = True
        if not publication_ready:
            raise ReviewPacketBuildError(
                "review packet publication did not complete validation"
            )

        # ``stream.__exit__`` closes the temporary-file descriptor after the
        # in-context checks above.  Revalidate the lexical destination after
        # that close completes: a hostile rename during ``close()`` must not
        # let us return success for a path that now names another directory.
        revalidated_fd = _open_existing_directory_relative(
            output_root,
            destination.parent.relative_to(output_root),
        )
        try:
            revalidated_parent = os.fstat(revalidated_fd)
            if (
                revalidated_parent.st_dev,
                revalidated_parent.st_ino,
            ) != destination_parent_identity:
                raise ReviewPacketBuildError(
                    "review packet destination parent changed during publication"
                )
            final_stat = os.stat(
                destination.name,
                dir_fd=revalidated_fd,
                follow_symlinks=False,
            )
            if (
                (final_stat.st_dev, final_stat.st_ino) != published_identity
                or not stat.S_ISREG(final_stat.st_mode)
                or final_stat.st_size != len(encoded)
            ):
                raise ReviewPacketBuildError(
                    "published review packet changed after stream close"
                )
        finally:
            os.close(revalidated_fd)
        observed_payload, observed_relative = _read_bounded(
            destination,
            root=output_root,
            maximum_bytes=len(encoded),
            label="published review packet",
        )
        if (
            observed_relative != destination.relative_to(output_root).as_posix()
            or observed_payload != encoded
        ):
            raise ReviewPacketBuildError(
                "published review packet failed post-close validation"
            )

        # Bind the path one final time after the content read.  There is no
        # portable way to reserve a pathname forever, but success now means
        # the reported lexical path, parent inode, file inode, and bytes all
        # matched immediately before completion.
        final_parent_fd = _open_existing_directory_relative(
            output_root,
            destination.parent.relative_to(output_root),
        )
        try:
            final_parent = os.fstat(final_parent_fd)
            final_file = os.stat(
                destination.name,
                dir_fd=final_parent_fd,
                follow_symlinks=False,
            )
            if (
                (final_parent.st_dev, final_parent.st_ino)
                != destination_parent_identity
                or (final_file.st_dev, final_file.st_ino) != published_identity
                or not stat.S_ISREG(final_file.st_mode)
                or final_file.st_size != len(encoded)
            ):
                raise ReviewPacketBuildError(
                    "review packet destination changed after stream close"
                )
        finally:
            os.close(final_parent_fd)
        completed = True
    except FileExistsError:
        raise
    except ReviewPacketBuildError:
        raise
    except OSError as exc:
        raise ReviewPacketBuildError(
            "review packet destination changed or could not be opened safely"
        ) from exc
    finally:
        cleanup_changed = False
        cleanup_error: OSError | None = None
        if current_fd is not None:
            if published and not completed:
                try:
                    current = os.stat(
                        destination.name,
                        dir_fd=current_fd,
                        follow_symlinks=False,
                    )
                    if (current.st_dev, current.st_ino) == published_identity:
                        os.unlink(destination.name, dir_fd=current_fd)
                        cleanup_changed = True
                    else:
                        cleanup_error = OSError(
                            "published review packet was replaced during cleanup"
                        )
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    cleanup_error = exc
            if temporary_name is not None:
                try:
                    current = os.stat(
                        temporary_name,
                        dir_fd=current_fd,
                        follow_symlinks=False,
                    )
                    if (current.st_dev, current.st_ino) == temporary_identity:
                        os.unlink(temporary_name, dir_fd=current_fd)
                        cleanup_changed = True
                    else:
                        cleanup_error = OSError(
                            "temporary review packet was replaced during cleanup"
                        )
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    cleanup_error = exc
            if cleanup_changed:
                try:
                    os.fsync(current_fd)
                except OSError as exc:
                    cleanup_error = exc
        for descriptor in reversed(opened):
            try:
                os.close(descriptor)
            except OSError:
                pass
        if cleanup_error is not None:
            raise ReviewPacketBuildError(
                "review packet publication failed and cleanup could not be confirmed"
            ) from cleanup_error
    return {
        "path": str(destination),
        "bytes": len(encoded),
        "file_sha256": _sha256_bytes(encoded),
        "packet_sha256": stable_packet.get("packet_sha256"),
        "classification": "local export; not independent attestation",
    }


__all__ = [
    "BUILDER_VERSION",
    "ReviewPacketBuildError",
    "SCHEMA_VERSION",
    "STATUS_NOT_READY",
    "build_independent_review_packet",
    "redact_sensitive_values",
    "verify_review_packet",
    "write_review_packet",
]
