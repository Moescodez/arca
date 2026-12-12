"""Build a fail-closed reliability packet from saved backtest evidence.

The reliability gate intentionally accepts a richer contract than the current
``strategy_backtests.json`` artifacts contain.  This adapter bridges only facts
that can be traced to the saved artifact and, optionally, its sealed OHLCV
snapshot.  It never turns a missing attestation into a positive claim.

Important boundaries:

* the validation-lab walk-forward reports are a separate forward-return study;
  they are not evidence for a pattern strategy unless a future artifact binds
  them to the exact same strategy version and R-denominated outcome contract;
* regime diagnostics currently report percent returns, not realised R, and are
  therefore not converted into reliability-gate regime evidence;
* historical replay is not prospective shadow or paper trading;
* derived hashes establish reproducibility, not preregistration or independence.

Callers must pass a trusted ``as_of`` value.  The builder never substitutes the
wall clock or an artifact timestamp for that trust boundary.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import io
import json
import math
import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

import pandas as pd

from src.backtest.execution import METHOD_VERSION, data_fingerprint, validate_ohlcv
from src.research.bounded_io import read_bounded_regular_file
from src.research.reliability_gate import evaluate_reliability


BUILDER_VERSION = "reliability_evidence_builder_v1"
VERIFIER_VERSION = "reliability_path_verifier_v1"
VERIFIED_RESULT_SCHEMA = "verified_reliability_result_v1"
RECEIPT_SCHEMA = "reliability_verifier_receipt_v1"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_PARTITIONS = ("development", "validation", "holdout")


def _parse_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value.strip():
        raise ValueError("as_of must be an explicit valid date or datetime")
    text = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        try:
            return date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError("as_of must be an explicit valid date or datetime") from exc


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


def _canonical(value: Any) -> Any:
    """Return JSON-safe canonical data while rejecting non-finite numbers."""
    if isinstance(value, Mapping):
        return {str(key): _canonical(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("evidence contains a non-finite number")
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"unsupported evidence value: {type(value).__name__}")


def canonical_sha256(value: Any) -> str:
    """Hash canonical JSON, independent of dict insertion order or whitespace."""
    payload = json.dumps(
        _canonical(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def strategy_identity(
    backtest: Mapping[str, Any],
) -> Tuple[str, str, Dict[str, Any]]:
    """Return the canonical strategy version, digest, and hashed manifest.

    Strategy identity deliberately excludes observations, performance, dates,
    and market-data hashes.  Two runs have the same identity only when their
    frozen rule configuration, asset scope, methodology contract, and any
    explicitly recorded implementation hashes match.

    Historical artifacts currently identify their implementation through
    ``methodology_version`` but do not persist per-source-file hashes.  The
    manifest records that limitation instead of hashing today's source files and
    pretending those were the files used for an older run.  Future backtests may
    persist ``implementation_hashes`` (64-character SHA-256 values); those are
    incorporated automatically.

    An incomplete artifact receives an empty version string so downstream gates
    fail closed.  The digest and manifest are still returned for diagnostics.
    """
    if not isinstance(backtest, Mapping):
        raise TypeError("backtest must be a mapping")
    validation = _mapping(backtest.get("validation"))
    configuration = _mapping(validation.get("configuration"))
    methodology = str(
        validation.get("methodology_version")
        or backtest.get("methodology_version")
        or ""
    ).strip()

    raw_hashes = validation.get("implementation_hashes")
    if not isinstance(raw_hashes, Mapping):
        raw_hashes = backtest.get("implementation_hashes")
    implementation_hashes = {
        str(name): digest
        for name, value in _mapping(raw_hashes).items()
        if (digest := _sha(value)) is not None
    }
    manifest: Dict[str, Any] = {
        "identity_schema_version": "strategy_identity_v1",
        "methodology_version": methodology or None,
        "asset_scope": backtest.get("asset_scope"),
        "configuration": copy.deepcopy(dict(configuration)),
        "implementation_hashes": implementation_hashes,
        "implementation_hashes_complete": bool(implementation_hashes)
        and (
            validation.get("implementation_hashes_complete") is True
            or backtest.get("implementation_hashes_complete") is True
        ),
    }
    digest = canonical_sha256(manifest)
    version = f"{methodology}:{digest}" if methodology and configuration else ""
    return version, digest, manifest


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _sha(value: Any) -> Optional[str]:
    text = str(value or "").strip().lower()
    return text if _SHA256.fullmatch(text) else None


def _window_row(raw: Mapping[str, Any]) -> Dict[str, Any]:
    ci = raw.get("expectancy_ci95")
    if not (
        isinstance(ci, (list, tuple))
        and len(ci) == 2
        and all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in ci)
    ):
        ci = None
    return {
        "start_date": raw.get("start_date") or raw.get("start"),
        "end_date": raw.get("end_date") or raw.get("end"),
        "start_bar_index": None,
        "end_bar_index": None,
        "data_sha256": _sha(raw.get("data_sha256") or raw.get("data_hash")),
        "sample_size": raw.get("sample_size"),
        "net_expectancy_r": (
            raw.get("net_expectancy_r")
            if raw.get("net_expectancy_r") is not None
            else raw.get("expectancy_r")
        ),
        "expectancy_ci95": list(ci) if ci is not None else None,
        "confidence_level": 0.95 if ci is not None else None,
        "closed_trade_drawdown_pct": raw.get("closed_trade_drawdown_pct"),
    }


def _chronological(partitions: Mapping[str, Mapping[str, Any]]) -> bool:
    try:
        dates = [
            (
                _parse_date(partitions[name].get("start_date")),
                _parse_date(partitions[name].get("end_date")),
            )
            for name in _PARTITIONS
        ]
    except ValueError:
        return False
    return bool(
        all(start <= end for start, end in dates)
        and dates[0][1] < dates[1][0]
        and dates[1][1] < dates[2][0]
    )


def _costs(validation: Mapping[str, Any]) -> Dict[str, Any]:
    checks = _mapping(validation.get("checks"))
    rows = [row for row in validation.get("cost_sensitivity") or [] if isinstance(row, Mapping)]
    usable = []
    for row in rows:
        bps = row.get("cost_bps_per_side")
        expectancy = row.get("net_expectancy_r", row.get("expectancy_r"))
        if (
            isinstance(bps, (int, float))
            and not isinstance(bps, bool)
            and math.isfinite(float(bps))
            and isinstance(expectancy, (int, float))
            and not isinstance(expectancy, bool)
            and math.isfinite(float(expectancy))
        ):
            usable.append((float(bps), float(expectancy)))
    stressed = max(usable, default=(None, None), key=lambda row: row[0] if row[0] is not None else -1)
    levels = {row[0] for row in usable}
    return {
        "modeled": any(bps > 0 for bps, _ in usable),
        "slippage_stress_tested": len(levels) >= 2,
        "stress_slippage_bps_per_side": stressed[0],
        "stress_net_expectancy_r": stressed[1],
        "short_costs_complete": checks.get("short_costs_complete") is True,
        "source": "validation.cost_sensitivity",
    }


def _frame_partitions(
    frame: pd.DataFrame,
    partitions: Dict[str, Dict[str, Any]],
    *,
    expected_data_hash: Optional[str],
    as_of: date,
) -> Tuple[bool, list[str]]:
    """Verify a full source frame, then attach real slice indices and hashes."""
    issues: list[str] = []
    try:
        checked = validate_ohlcv(frame.copy())
    except (TypeError, ValueError) as exc:
        return False, [f"source_frame_invalid:{exc}"]
    checked.index = pd.to_datetime(checked.index, utc=True)
    observed_hash = data_fingerprint(checked)
    if not expected_data_hash:
        return False, ["validation.data_hash_missing"]
    if observed_hash != expected_data_hash:
        return False, ["source_frame_fingerprint_mismatch"]
    if checked.index[-1].date() > as_of:
        return False, ["source_frame_contains_data_after_trusted_as_of"]

    for name in _PARTITIONS:
        row = partitions[name]
        try:
            start = pd.to_datetime(row.get("start_date"), utc=True)
            end = pd.to_datetime(row.get("end_date"), utc=True)
        except (TypeError, ValueError):
            issues.append(f"partitions.{name}.date_range_invalid")
            continue
        indices = [i for i, stamp in enumerate(checked.index) if start <= stamp <= end]
        if not indices:
            issues.append(f"partitions.{name}.source_slice_missing")
            continue
        first, last = indices[0], indices[-1]
        source_slice = checked.iloc[first : last + 1]
        # Require exact boundary matches.  This prevents silently shifting a
        # requested partition to whichever bars happen to be nearby.
        if source_slice.index[0] != start or source_slice.index[-1] != end:
            issues.append(f"partitions.{name}.source_boundary_mismatch")
            continue
        row["start_bar_index"] = first
        row["end_bar_index"] = last
        row["data_sha256"] = data_fingerprint(source_slice)
    verified = not issues and all(
        partitions[name].get("start_bar_index") is not None
        and partitions[name].get("end_bar_index") is not None
        and partitions[name].get("data_sha256")
        for name in _PARTITIONS
    )
    return verified, issues


def _missing_fields(packet: Mapping[str, Any]) -> list[str]:
    missing: list[str] = []
    partitions = _mapping(packet.get("partitions"))
    for name in _PARTITIONS:
        row = _mapping(partitions.get(name))
        for key in (
            "start_date",
            "end_date",
            "start_bar_index",
            "end_bar_index",
            "data_sha256",
            "sample_size",
            "net_expectancy_r",
            "expectancy_ci95",
        ):
            if row.get(key) is None:
                missing.append(f"partitions.{name}.{key}")

    methodology = _mapping(packet.get("methodology"))
    for key in (
        "no_future_leakage",
        "rules_frozen_before_holdout",
        "independent_holdout",
        "experiment_id",
        "strategy_version",
        "split_manifest_sha256",
        "preregistered_at",
        "purge_bars",
        "max_label_horizon_bars",
    ):
        if methodology.get(key) in (None, False, ""):
            missing.append(f"methodology.{key}")

    regime_rows = {
        str(row.get("regime") or "").strip().lower(): row
        for row in _mapping(packet.get("regimes")).get("results") or []
        if isinstance(row, Mapping)
    }
    for regime in ("bull", "bear", "sideways", "high_volatility"):
        row = _mapping(regime_rows.get(regime))
        if row.get("sample_size") is None or row.get("net_expectancy_r") is None:
            missing.append(f"regimes.{regime}.r_denominated_results")

    for section, keys in (
        ("stability", ("score", "positive_windows", "total_windows", "max_degradation_pct")),
        (
            "shadow_trading",
            (
                "start_date", "end_date", "trading_sessions", "observation_count",
                "net_expectancy_r", "ledger_sha256",
            ),
        ),
        (
            "paper_trading",
            (
                "start_date", "end_date", "trading_sessions", "trade_count",
                "net_expectancy_r", "ledger_sha256", "independent_reviewer_approved",
            ),
        ),
    ):
        row = _mapping(packet.get(section))
        for key in keys:
            if row.get(key) in (None, False, ""):
                missing.append(f"{section}.{key}")
    return sorted(set(missing))


def build_reliability_evidence(
    backtest: Mapping[str, Any],
    *,
    as_of: Any,
    source_frame: Optional[pd.DataFrame] = None,
    source_artifact_sha256: Optional[str] = None,
    snapshot_file_sha256: Optional[str] = None,
) -> Dict[str, Any]:
    """Build deterministic gate evidence without upgrading unsupported claims.

    ``as_of`` is mandatory and must come from a trusted caller.  ``source_frame``
    should be loaded from the sealed snapshot only after its byte checksum has
    been verified.  ``snapshot_file_sha256`` communicates that observed byte
    checksum; it is compared with ``input_snapshot.sha256`` before the snapshot
    is described as verified.
    """
    if not isinstance(backtest, Mapping):
        raise TypeError("backtest must be a mapping")
    trusted_as_of = _parse_date(as_of)
    source = copy.deepcopy(dict(backtest))
    validation = _mapping(source.get("validation"))
    windows = _mapping(validation.get("windows"))
    configuration = _mapping(validation.get("configuration"))
    checks = _mapping(validation.get("checks"))
    partitions = {
        name: _window_row(_mapping(windows.get(name))) for name in _PARTITIONS
    }

    method_version = str(
        validation.get("methodology_version") or source.get("methodology_version") or ""
    ).strip()
    strategy_version, strategy_manifest_hash, strategy_manifest = strategy_identity(source)
    expected_data_hash = _sha(validation.get("data_hash"))
    frame_verified = False
    frame_issues: list[str] = []
    if source_frame is not None:
        frame_verified, frame_issues = _frame_partitions(
            source_frame,
            partitions,
            expected_data_hash=expected_data_hash,
            as_of=trusted_as_of,
        )

    snapshot = _mapping(source.get("input_snapshot"))
    expected_snapshot_sha = _sha(snapshot.get("sha256"))
    observed_snapshot_sha = _sha(snapshot_file_sha256)
    sealed_snapshot_verified = bool(
        frame_verified
        and expected_snapshot_sha
        and observed_snapshot_sha
        and expected_snapshot_sha == observed_snapshot_sha
    )

    purge_bars = validation.get("purge_bars")
    max_hold = configuration.get("max_hold_bars")
    causal_contract = bool(
        frame_verified
        and method_version == METHOD_VERSION
        and checks.get("next_open_entry") is True
        and checks.get("nonoverlapping_positions") is True
    )
    split_manifest = {
        "partitions": partitions,
        "purge_bars": purge_bars,
        "max_label_horizon_bars": max_hold,
        "source_data_sha256": expected_data_hash,
        "strategy_version": strategy_version,
    }

    # Raw embedded extensions are not a trust boundary.  A future prospective
    # ledger verifier may issue a typed receipt, but this historical adapter
    # must not promote arbitrary booleans or hashes copied into JSON.
    extension = _mapping(source.get("reliability_evidence"))

    methodology = {
        "chronological_split": _chronological(partitions),
        "no_future_leakage": causal_contract,
        # A fixed replay does not prove the policy was committed before the
        # holdout was inspected.  These require separate verifier receipts.
        "rules_frozen_before_holdout": False,
        "independent_holdout": False,
        "experiment_id": None,
        "strategy_version": strategy_version,
        "split_manifest_sha256": canonical_sha256(split_manifest),
        "preregistered_at": None,
        "purge_bars": purge_bars,
        "max_label_horizon_bars": max_hold,
        "shadow_validation_policy_version": None,
        "shadow_validation_manifest_sha256": None,
        "shadow_validation_preregistered_at": None,
        "shadow_degradation_tolerance_pct": None,
    }

    max_drawdown = source.get("max_drawdown")
    if max_drawdown is None:
        max_drawdown = _mapping(validation.get("overall")).get("closed_trade_drawdown_pct")
    packet: Dict[str, Any] = {
        "schema_version": "1.0",
        "partitions": partitions,
        "costs": _costs(validation),
        "methodology": methodology,
        "regimes": {},
        "risk": {"max_drawdown_pct": abs(max_drawdown) if isinstance(max_drawdown, (int, float)) else None},
        "stability": {},
        "shadow_trading": {},
        "paper_trading": {},
    }
    source_payload_hash = canonical_sha256(source)
    supplied_artifact_hash = _sha(source_artifact_sha256)
    packet["builder"] = {
        "builder_version": BUILDER_VERSION,
        "trusted_as_of": trusted_as_of.isoformat(),
        "canonical_source_payload_sha256": source_payload_hash,
        "source_artifact_sha256": supplied_artifact_hash,
        "strategy_manifest_sha256": strategy_manifest_hash,
        "strategy_identity_manifest": strategy_manifest,
        "split_manifest_sha256": methodology["split_manifest_sha256"],
        "source_frame_fingerprint_expected": expected_data_hash,
        "source_frame_verified": frame_verified,
        "sealed_snapshot_sha256_expected": expected_snapshot_sha,
        "sealed_snapshot_sha256_observed": observed_snapshot_sha,
        "sealed_snapshot_verified": sealed_snapshot_verified,
        "unverified_extension_present_and_ignored": bool(extension),
        "frame_issues": frame_issues,
        "excluded_source_contracts": {
            "validation_lab_walk_forward": (
                "different forward-return study; no exact strategy-version/R-unit binding"
            ),
            "regime_diagnostics": (
                "percent-return output; cannot be converted to realised R"
            ),
        },
    }
    packet["missing_evidence"] = _missing_fields(packet)
    packet["packet_sha256"] = canonical_sha256(packet)
    return packet


def build_reliability_evidence_from_files(
    strategy_backtest_path: Path | str,
    *,
    as_of: Any,
    allowed_snapshot_root: Path | str,
    prospective_root: Path | str | None = None,
    paper_root: Path | str | None = None,
    max_artifact_bytes: int = 10_000_000,
    max_snapshot_bytes: int = 20_000_000,
    snapshot_path_override: Path | str | None = None,
) -> Dict[str, Any]:
    """Load a saved artifact and verified sealed snapshot from bounded paths."""
    artifact_path = Path(os.path.abspath(Path(strategy_backtest_path).expanduser()))
    artifact_bytes = read_bounded_regular_file(
        artifact_path,
        root=artifact_path.parent,
        maximum_bytes=max_artifact_bytes,
        label="strategy backtest artifact",
    )
    try:
        backtest = _strict_json_loads(artifact_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("strategy backtest artifact is not strict JSON") from exc
    if not isinstance(backtest, Mapping):
        raise ValueError("strategy backtest artifact must contain a JSON object")

    snapshot = _mapping(backtest.get("input_snapshot"))
    raw_path = snapshot.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        packet = build_reliability_evidence(
            backtest,
            as_of=as_of,
            source_artifact_sha256=hashlib.sha256(artifact_bytes).hexdigest(),
        )
        return _attach_verified_prospective_evidence(
            packet,
            backtest,
            as_of=as_of,
            prospective_root=prospective_root,
            paper_root=paper_root,
        )

    root = Path(allowed_snapshot_root).resolve()
    snapshot_path = (
        Path(os.path.abspath(Path(snapshot_path_override).expanduser()))
        if snapshot_path_override is not None
        else Path(os.path.abspath(Path(raw_path).expanduser()))
    )
    if not snapshot_path.is_relative_to(root):
        raise ValueError("snapshot is outside the allowed input directory")
    snapshot_bytes = read_bounded_regular_file(
        snapshot_path,
        root=root,
        maximum_bytes=max_snapshot_bytes,
        label="sealed snapshot",
    )
    observed_snapshot_sha = hashlib.sha256(snapshot_bytes).hexdigest()
    expected_snapshot_sha = _sha(snapshot.get("sha256"))
    if not expected_snapshot_sha or observed_snapshot_sha != expected_snapshot_sha:
        raise ValueError("sealed snapshot checksum mismatch")
    # Parse the exact bytes whose checksum was verified.  Reopening the path
    # here would create a time-of-check/time-of-use window in which the file
    # could change between verification and evaluation.
    frame = pd.read_csv(io.BytesIO(snapshot_bytes), index_col=0, float_precision="round_trip")
    frame.index = pd.to_datetime(frame.index, utc=True)
    packet = build_reliability_evidence(
        backtest,
        as_of=as_of,
        source_frame=frame,
        source_artifact_sha256=hashlib.sha256(artifact_bytes).hexdigest(),
        snapshot_file_sha256=observed_snapshot_sha,
    )
    return _attach_verified_prospective_evidence(
        packet,
        backtest,
        as_of=as_of,
        prospective_root=prospective_root,
        paper_root=paper_root,
    )


def _attach_verified_prospective_evidence(
    packet: Dict[str, Any],
    backtest: Mapping[str, Any],
    *,
    as_of: Any,
    prospective_root: Path | str | None,
    paper_root: Path | str | None,
) -> Dict[str, Any]:
    """Overlay only path-rebuilt prospective evidence and reseal the packet.

    Omitting both roots preserves the historical-only builder contract.  When a
    canonical root is supplied, even a normal ``NOT_FOUND`` or
    ``STALE_STRATEGY`` result is bound into the packet so later receipt
    verification must rebuild the same source state.
    """
    if prospective_root is None and paper_root is None:
        return packet
    from src.research.verified_prospective_evidence import (
        load_verified_prospective_evidence,
    )

    ticker = str(backtest.get("ticker") or "").strip().upper()
    verified = load_verified_prospective_evidence(
        backtest,
        ticker=ticker,
        as_of=as_of,
        prospective_root=prospective_root,
        paper_root=paper_root,
    )
    methodology = verified.get("methodology")
    if isinstance(methodology, Mapping):
        packet["methodology"].update(
            {
                key: copy.deepcopy(value)
                for key, value in methodology.items()
                if key
                in {
                    "shadow_validation_policy_version",
                    "shadow_validation_manifest_sha256",
                    "shadow_validation_preregistered_at",
                    "shadow_degradation_tolerance_pct",
                }
                and value is not None
            }
        )
    packet["shadow_trading"] = copy.deepcopy(
        dict(_mapping(verified.get("shadow_trading")))
    )
    packet["paper_trading"] = copy.deepcopy(
        dict(_mapping(verified.get("paper_trading")))
    )
    packet["prospective_verification"] = copy.deepcopy(verified)
    source_manifest = _mapping(verified.get("source_manifest"))
    source_manifest_sha = _sha(source_manifest.get("source_manifest_sha256"))
    expected_source_manifest_sha = canonical_sha256(
        {
            str(key): copy.deepcopy(value)
            for key, value in source_manifest.items()
            if key != "source_manifest_sha256"
        }
    )
    if (
        not source_manifest_sha
        or not hmac.compare_digest(source_manifest_sha, expected_source_manifest_sha)
    ):
        raise ValueError("prospective source manifest is not content bound")
    builder = packet["builder"]
    builder["prospective_adapter_schema"] = verified.get("schema_version")
    builder["prospective_status"] = verified.get("status")
    builder["prospective_sources_sha256"] = source_manifest_sha
    builder["prospective_local_chains_independently_immutable"] = False
    builder["prospective_external_anchor_verified"] = (
        verified.get("external_anchor_verified") is True
    )
    builder["prospective_independent_reviewer_approved"] = (
        verified.get("independent_reviewer_approved") is True
    )
    packet["missing_evidence"] = _missing_fields(packet)
    packet.pop("packet_sha256", None)
    packet["packet_sha256"] = canonical_sha256(packet)
    return packet


def _receipt_payload(receipt: Mapping[str, Any]) -> Dict[str, Any]:
    """Return the receipt fields covered by ``receipt_sha256``."""
    return {
        str(key): copy.deepcopy(value)
        for key, value in receipt.items()
        if key != "receipt_sha256"
    }


def build_verified_reliability_result(
    strategy_backtest_path: Path | str,
    *,
    as_of: Any,
    allowed_snapshot_root: Path | str,
    prospective_root: Path | str | None = None,
    paper_root: Path | str | None = None,
    max_artifact_bytes: int = 10_000_000,
    max_snapshot_bytes: int = 20_000_000,
    snapshot_path_override: Path | str | None = None,
) -> Dict[str, Any]:
    """Evaluate canonical on-disk evidence and issue a content-bound receipt.

    This is the production entry point for reliability decisions.  Unlike the
    deliberately pure :func:`evaluate_reliability`, it accepts no evidence
    mapping from its caller.  It loads the backtest artifact and the sealed
    snapshot itself, enforces the snapshot root and byte checksum, builds the
    conservative packet, and only then evaluates that packet.

    The receipt is deterministic and content-addressed.  It is not a digital
    signature or an independent attestation; verification re-runs this same
    path-based process against the supplied files.  Missing, out-of-root, or
    checksum-invalid snapshots are rejected instead of producing a receipt.
    """
    trusted_as_of = _parse_date(as_of).isoformat()
    packet = build_reliability_evidence_from_files(
        strategy_backtest_path,
        as_of=trusted_as_of,
        allowed_snapshot_root=allowed_snapshot_root,
        prospective_root=prospective_root,
        paper_root=paper_root,
        max_artifact_bytes=max_artifact_bytes,
        max_snapshot_bytes=max_snapshot_bytes,
        snapshot_path_override=snapshot_path_override,
    )
    builder = _mapping(packet.get("builder"))
    artifact_sha = _sha(builder.get("source_artifact_sha256"))
    snapshot_sha = _sha(builder.get("sealed_snapshot_sha256_observed"))
    if not artifact_sha:
        raise ValueError("canonical artifact checksum was not verified")
    if builder.get("source_frame_verified") is not True:
        raise ValueError("sealed snapshot data fingerprint was not verified")
    if builder.get("sealed_snapshot_verified") is not True or not snapshot_sha:
        raise ValueError("sealed snapshot checksum was not verified")

    result = evaluate_reliability(packet, as_of=trusted_as_of)
    receipt: Dict[str, Any] = {
        "schema_version": RECEIPT_SCHEMA,
        "verifier_version": VERIFIER_VERSION,
        "builder_version": builder.get("builder_version"),
        "trusted_as_of": trusted_as_of,
        "artifact_sha256": artifact_sha,
        "snapshot_sha256": snapshot_sha,
        # Hash the complete packet, including its builder-issued inner hash.
        "packet_sha256": canonical_sha256(packet),
        "result_sha256": canonical_sha256(result),
        "policy_sha256": canonical_sha256(result.get("thresholds")),
        "status": result.get("status"),
        "status_scope": result.get("status_scope"),
        "research_only": result.get("research_only") is True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "authentication_scope": (
            "content-integrity receipt; not a signature or independent attestation"
        ),
    }
    prospective_sources_sha = _sha(builder.get("prospective_sources_sha256"))
    if prospective_sources_sha:
        receipt["prospective_sources_sha256"] = prospective_sources_sha
    receipt["receipt_sha256"] = canonical_sha256(receipt)
    return {
        "schema_version": VERIFIED_RESULT_SCHEMA,
        "packet": packet,
        "result": result,
        "receipt": receipt,
    }


def _verify_reliability_receipt(
    verified: Mapping[str, Any],
    *,
    strategy_backtest_path: Path | str,
    allowed_snapshot_root: Path | str,
    prospective_root: Path | str | None = None,
    paper_root: Path | str | None = None,
    max_artifact_bytes: int = 10_000_000,
    max_snapshot_bytes: int = 20_000_000,
    snapshot_path_override: Path | str | None = None,
) -> bool:
    """Rebuild a path-based result and verify every receipt binding.

    Returning ``False`` is fail-closed for malformed/tampered bundles or files.
    The function does not treat a self-consistent caller-created mapping as a
    verifier receipt: the artifact and bounded snapshot are always reloaded and
    evaluated before equality is accepted.
    """
    if not isinstance(verified, Mapping):
        return False
    packet = verified.get("packet")
    result = verified.get("result")
    receipt = verified.get("receipt")
    if not all(isinstance(value, Mapping) for value in (packet, result, receipt)):
        return False
    if verified.get("schema_version") != VERIFIED_RESULT_SCHEMA:
        return False
    if receipt.get("schema_version") != RECEIPT_SCHEMA:
        return False
    if receipt.get("verifier_version") != VERIFIER_VERSION:
        return False

    supplied_receipt_hash = _sha(receipt.get("receipt_sha256"))
    expected_receipt_hash = canonical_sha256(_receipt_payload(receipt))
    if not supplied_receipt_hash or not hmac.compare_digest(
        supplied_receipt_hash, expected_receipt_hash
    ):
        return False
    bindings = (
        (_sha(receipt.get("packet_sha256")), canonical_sha256(packet)),
        (_sha(receipt.get("result_sha256")), canonical_sha256(result)),
        (_sha(receipt.get("policy_sha256")), canonical_sha256(result.get("thresholds"))),
        (
            _sha(receipt.get("artifact_sha256")),
            _sha(_mapping(packet.get("builder")).get("source_artifact_sha256")),
        ),
        (
            _sha(receipt.get("snapshot_sha256")),
            _sha(_mapping(packet.get("builder")).get("sealed_snapshot_sha256_observed")),
        ),
    )
    if any(
        not supplied or not expected or not hmac.compare_digest(supplied, expected)
        for supplied, expected in bindings
    ):
        return False
    supplied_prospective_sha = _sha(receipt.get("prospective_sources_sha256"))
    packet_prospective_sha = _sha(
        _mapping(packet.get("builder")).get("prospective_sources_sha256")
    )
    if supplied_prospective_sha or packet_prospective_sha:
        if (
            not supplied_prospective_sha
            or not packet_prospective_sha
            or not hmac.compare_digest(supplied_prospective_sha, packet_prospective_sha)
        ):
            return False
    if (
        receipt.get("status") != result.get("status")
        or receipt.get("status_scope") != result.get("status_scope")
        or receipt.get("trusted_as_of") != result.get("evaluated_as_of")
        or receipt.get("trusted_as_of")
        != _mapping(packet.get("builder")).get("trusted_as_of")
        or receipt.get("research_only") is not True
        or receipt.get("evaluation_account_authorized") is not False
        or receipt.get("live_trading_authorized") is not False
    ):
        return False

    try:
        rebuilt = build_verified_reliability_result(
            strategy_backtest_path,
            as_of=receipt.get("trusted_as_of"),
            allowed_snapshot_root=allowed_snapshot_root,
            prospective_root=prospective_root,
            paper_root=paper_root,
            max_artifact_bytes=max_artifact_bytes,
            max_snapshot_bytes=max_snapshot_bytes,
            snapshot_path_override=snapshot_path_override,
        )
    except (OSError, TypeError, ValueError, pd.errors.ParserError):
        return False
    return hmac.compare_digest(canonical_sha256(verified), canonical_sha256(rebuilt))


def verify_reliability_receipt(
    verified: Mapping[str, Any],
    *,
    strategy_backtest_path: Path | str,
    allowed_snapshot_root: Path | str,
    prospective_root: Path | str | None = None,
    paper_root: Path | str | None = None,
    max_artifact_bytes: int = 10_000_000,
    max_snapshot_bytes: int = 20_000_000,
    snapshot_path_override: Path | str | None = None,
) -> bool:
    """Return ``False`` for every malformed, non-finite, or unverifiable bundle."""
    try:
        return _verify_reliability_receipt(
            verified,
            strategy_backtest_path=strategy_backtest_path,
            allowed_snapshot_root=allowed_snapshot_root,
            prospective_root=prospective_root,
            paper_root=paper_root,
            max_artifact_bytes=max_artifact_bytes,
            max_snapshot_bytes=max_snapshot_bytes,
            snapshot_path_override=snapshot_path_override,
        )
    except Exception:
        return False


__all__ = [
    "BUILDER_VERSION",
    "RECEIPT_SCHEMA",
    "VERIFIED_RESULT_SCHEMA",
    "VERIFIER_VERSION",
    "build_reliability_evidence",
    "build_reliability_evidence_from_files",
    "build_verified_reliability_result",
    "canonical_sha256",
    "strategy_identity",
    "verify_reliability_receipt",
]

