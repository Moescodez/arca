"""Load fail-closed prospective evidence only from canonical on-disk chains.

This adapter is intentionally path-only.  It never accepts caller-authored
aggregates, approval flags, or integrity booleans.  Shadow and paper metrics are
derived from the repository's closed manifest/event schemas after the exact
manifest and ledger paths have been verified.

Local hash chains are tamper evident, not independently immutable.  A paper
chain can be upgraded only by separately signed documents that pass the
existing external-anchor and reviewer-attestation verifiers against the pinned
``configs/trusted_reviewer_keys.json`` trust store.  The documents have one
deterministic location, keyed by the exact paper manifest digest::

    <paper-root>/attestations/<paper-manifest-sha256>.external-anchor.json
    <paper-root>/attestations/<paper-manifest-sha256>.reviewer-attestation.json

The signed bindings are rebuilt from the verified paper chain; caller-authored
flags and in-ledger ``anchor``/``review`` rows are never accepted as a
substitute.  Even fully verified attestations grant no broker, evaluation
account, live-trading, credential, or order authority.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from src.research.bounded_io import read_bounded_regular_file
from src.research.external_anchor import verify_external_anchor
from src.research.reliability_evidence import canonical_sha256, strategy_identity
from src.research.reliability_gate import ReliabilityThresholds
from src.research.reviewer_attestation import verify_reviewer_attestation


SCHEMA_VERSION = "verified_prospective_evidence_v2"
SOURCE_MANIFEST_SCHEMA = "prospective_source_manifest_v2"
FUTURE_ATTESTATION_SCHEMA = "signed_prospective_attestations_v2"
ROOT = Path(__file__).resolve().parents[2]
PINNED_TRUST_STORE = ROOT / "configs" / "trusted_reviewer_keys.json"
ATTESTATION_DIRECTORY = "attestations"
EXTERNAL_ANCHOR_SUFFIX = ".external-anchor.json"
REVIEWER_ATTESTATION_SUFFIX = ".reviewer-attestation.json"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_TICKER = re.compile(r"^[A-Z0-9][A-Z0-9.\-^=]{0,14}$")
_MAX_MANIFESTS = 512
_MAX_MANIFEST_BYTES = 10_000_000
_MAX_LEDGER_BYTES = 20_000_000
_MAX_ATTESTATION_BYTES = 1_000_000

_AUTHORITY_FALSE = {
    "broker_connection": False,
    "credential_storage": False,
    "automated_execution": False,
    "system_order_authority": False,
    "order_authority": False,
    "evaluation_account_authorized": False,
    "live_trading_authorized": False,
}


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def _strict_object(payload: bytes) -> dict[str, Any]:
    value = json.loads(
        payload,
        parse_constant=lambda constant: (_ for _ in ()).throw(
            ValueError(f"invalid JSON constant: {constant}")
        ),
        object_pairs_hook=_unique_pairs,
    )
    if not isinstance(value, dict):
        raise ValueError("manifest must contain a JSON object")
    return value


def _as_of_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip().replace("Z", "+00:00")
    if not text:
        raise ValueError("as_of must be an explicit date or datetime")
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        try:
            return date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError("as_of must be an explicit date or datetime") from exc


def _timestamp_date(value: Any, field: str) -> date:
    text = str(value or "").strip().replace("Z", "+00:00")
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp") from exc
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return stamp.date()


def _timestamp_utc(value: Any, field: str) -> str:
    """Return one stable UTC representation for a ledger timestamp."""
    text = str(value or "").strip().replace("Z", "+00:00")
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp") from exc
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return stamp.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def _safe_root(value: Path | str | None, label: str) -> Path | None:
    if value is None:
        return None
    supplied = Path(value).expanduser()
    if supplied.is_symlink():
        raise ValueError(f"{label} root cannot be a symlink")
    return supplied.resolve()


def _manifest_paths(root: Path | None, ticker: str, label: str) -> list[Path]:
    if root is None or not root.exists():
        return []
    if not root.is_dir():
        raise ValueError(f"{label} root is not a directory")
    manifests = root / "manifests"
    if manifests.is_symlink():
        raise ValueError(f"{label} manifests directory cannot be a symlink")
    if not manifests.exists():
        return []
    if not manifests.is_dir():
        raise ValueError(f"{label} manifests path is not a directory")
    entries = sorted(manifests.iterdir(), key=lambda path: path.name)
    if len(entries) > _MAX_MANIFESTS:
        raise ValueError(f"{label} manifest directory exceeds the file budget")
    prefix = f"{ticker}_"
    return [
        path
        for path in entries
        if path.name.startswith(prefix) and path.name.endswith(".json")
    ]


def _read_manifest_candidate(
    path: Path,
    *,
    root: Path,
    expected_strategy_version: str,
    loader,
    label: str,
) -> tuple[dict[str, Any] | None, dict[str, Any], bool]:
    """Return validated manifest, diagnostic, and exact-identity failure flag."""
    manifest_root = root / "manifests"
    try:
        payload = read_bounded_regular_file(
            path,
            root=manifest_root,
            maximum_bytes=_MAX_MANIFEST_BYTES,
            label=f"{label} manifest",
        )
        raw = _strict_object(payload)
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        return None, {
            "source": label,
            "status": "INVALID_MANIFEST",
            "path": f"manifests/{path.name}",
            "error": str(exc),
        }, True

    exact_claim = str(raw.get("strategy_version") or "") == expected_strategy_version
    try:
        manifest = loader(path)
        expected_name = f"{manifest.get('ticker')}_{manifest.get('manifest_sha256')}.json"
        if path.name != expected_name:
            raise ValueError(f"{label} manifest file name does not match its identity")
        after = read_bounded_regular_file(
            path,
            root=manifest_root,
            maximum_bytes=_MAX_MANIFEST_BYTES,
            label=f"{label} manifest",
        )
        if payload != after:
            raise ValueError(f"{label} manifest changed during verification")
    except (OSError, TypeError, ValueError) as exc:
        return None, {
            "source": label,
            "status": "INVALID_EXACT_MANIFEST" if exact_claim else "INVALID_STALE_MANIFEST",
            "path": f"manifests/{path.name}",
            "claimed_strategy_version": raw.get("strategy_version"),
            "error": str(exc),
        }, exact_claim
    return manifest, {
        "source": label,
        "status": "VALID_MANIFEST",
        "path": f"manifests/{path.name}",
        "manifest_file_sha256": hashlib.sha256(payload).hexdigest(),
        "strategy_version": manifest.get("strategy_version"),
    }, False


def _profit_factor(values: Sequence[float]) -> float | None:
    gains = sum(value for value in values if value > 0)
    losses = -sum(value for value in values if value < 0)
    return gains / losses if losses > 0 else None


def _shadow_evidence(
    manifest_path: Path,
    manifest: Mapping[str, Any],
    *,
    root: Path,
    as_of: date,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    from src.research import prospective_validation as shadow_runtime

    ledger_path = root / "ledgers" / f"{manifest['manifest_sha256']}.jsonl"
    if ledger_path.is_symlink():
        raise ValueError("shadow ledger cannot be a symlink")
    ledger_bytes = read_bounded_regular_file(
        ledger_path,
        root=root / "ledgers",
        maximum_bytes=_MAX_LEDGER_BYTES,
        label="shadow ledger",
    )
    verification = shadow_runtime.verify_shadow_ledger(
        manifest_path, ledger_path=ledger_path
    )
    if verification.get("valid") is not True:
        raise ValueError(f"shadow ledger verification failed: {verification.get('error')}")
    ledger_sha = hashlib.sha256(ledger_bytes).hexdigest()
    if verification.get("ledger_sha256") != ledger_sha:
        raise ValueError("shadow ledger digest changed during verification")
    rows = shadow_runtime._ledger_rows(ledger_path)
    after = read_bounded_regular_file(
        ledger_path,
        root=root / "ledgers",
        maximum_bytes=_MAX_LEDGER_BYTES,
        label="shadow ledger",
    )
    if ledger_bytes != after:
        raise ValueError("shadow ledger changed during verification")
    if not rows:
        raise ValueError("shadow ledger is empty")
    observed_dates = [_timestamp_date(row.get("observed_at"), "observed_at") for row in rows]
    if max(observed_dates) > as_of:
        raise ValueError("shadow ledger contains observations after trusted as_of")
    summary = shadow_runtime.summarize_shadow_candidate(
        manifest_path, ledger_path=ledger_path
    )
    coverage = summary.get("operational_coverage")
    coverage = coverage if isinstance(coverage, Mapping) else {}
    exits = [row for row in rows if row.get("event_type") == "exit"]
    realized = [float(row["realized_r"]) for row in exits]
    if any(not math.isfinite(value) for value in realized):
        raise ValueError("shadow ledger contains a non-finite realized_r")
    session_dates = {
        str(row.get("session_date") or row.get("source_bar_date"))
        for row in rows
        if row.get("event_type") in {"decision", "abstain", "outage"}
        and (row.get("session_date") or row.get("source_bar_date"))
    }
    start = min(observed_dates)
    end = max(observed_dates)
    policy = manifest.get("shadow_acceptance_policy")
    policy = policy if isinstance(policy, Mapping) else {}
    gates = policy.get("acceptance_gates")
    gates = gates if isinstance(gates, Mapping) else {}
    evidence = {
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "calendar_days": (end - start).days,
        "trading_sessions": len(session_dates),
        "observation_count": len(exits),
        "net_expectancy_r": sum(realized) / len(realized) if realized else None,
        # The chain records R outcomes, not an independently verified capital
        # basis from which percentage drawdown could be honestly derived.
        "max_drawdown_pct": None,
        "operational_completeness": coverage.get("operational_completeness"),
        "profit_factor": _profit_factor(realized),
        "calibration_passed": False,
        "prospective": True,
        "decisions_timestamped_before_entry": True,
        "strategy_frozen": True,
        "strategy_version": manifest["strategy_version"],
        "ledger_sha256": ledger_sha,
        "override_count": 0,
        "tamper_evident": True,
        "immutable_ledger": False,
        "local_hash_chain_is_independently_immutable": False,
        "external_anchor_verified": False,
        "research_only": True,
        **_AUTHORITY_FALSE,
    }
    methodology = {
        "shadow_validation_policy_version": policy.get("policy_version"),
        "shadow_validation_manifest_sha256": manifest.get(
            "shadow_acceptance_policy_sha256"
        ),
        "shadow_validation_preregistered_at": manifest.get("created_at"),
        "shadow_degradation_tolerance_pct": gates.get(
            "max_degradation_vs_holdout_pct"
        ),
    }
    source = {
        "manifest_path": f"manifests/{manifest_path.name}",
        "ledger_path": f"ledgers/{ledger_path.name}",
        "manifest_sha256": manifest["manifest_sha256"],
        "manifest_file_sha256": hashlib.sha256(
            read_bounded_regular_file(
                manifest_path,
                root=root / "manifests",
                maximum_bytes=_MAX_MANIFEST_BYTES,
                label="shadow manifest",
            )
        ).hexdigest(),
        "ledger_sha256": ledger_sha,
        "chain_tip_sha256": verification.get("chain_tip_sha256"),
        "event_count": verification.get("event_count"),
        "strategy_version": manifest["strategy_version"],
        "strategy_manifest_sha256": manifest.get("strategy_sha256"),
        "verification_scope": "local tamper-evident chain; not independent immutability",
    }
    return evidence, methodology, source


def _paper_evidence(
    manifest_path: Path,
    manifest: Mapping[str, Any],
    *,
    root: Path,
    as_of: date,
    shadow_source: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    from src.research import paper_runtime
    from src.research.prospective_metrics import derive_prospective_metrics

    prior = manifest.get("prior_shadow")
    if not isinstance(prior, Mapping) or prior.get("manifest_sha256") != shadow_source.get(
        "manifest_sha256"
    ):
        raise ValueError("paper manifest is not bound to the selected exact shadow manifest")
    for field in ("ledger_sha256", "chain_tip_sha256", "event_count"):
        if prior.get(field) != shadow_source.get(field):
            raise ValueError(f"paper prior-shadow {field} does not match verified shadow source")

    snapshot = paper_runtime.read_verified_paper_snapshot(manifest_path)
    if snapshot["manifest"].get("manifest_sha256") != manifest.get("manifest_sha256"):
        raise ValueError("paper manifest changed during verification")
    rows = snapshot["rows"]
    if not rows:
        raise ValueError("paper ledger is empty")
    observed_timestamps = [
        _timestamp_utc(row.get("observed_at"), "observed_at") for row in rows
    ]
    observed_dates = [date.fromisoformat(value[:10]) for value in observed_timestamps]
    if max(observed_dates) > as_of:
        raise ValueError("paper ledger contains observations after trusted as_of")
    metrics = derive_prospective_metrics(
        rows,
        manifest["manifest_sha256"],
        manifest["strategy_version"],
        expected_stage=paper_runtime.STAGE,
        expected_mode=paper_runtime.MODE,
    )
    ledger_path = Path(snapshot["ledger_path"])
    if ledger_path != root / "ledgers" / f"{manifest['manifest_sha256']}.jsonl":
        raise ValueError("paper runtime resolved a non-canonical ledger path")
    ledger_bytes = read_bounded_regular_file(
        ledger_path,
        root=root / "ledgers",
        maximum_bytes=_MAX_LEDGER_BYTES,
        label="paper ledger",
    )
    ledger_sha = hashlib.sha256(ledger_bytes).hexdigest()
    if snapshot["verification"].get("ledger_sha256") != ledger_sha:
        raise ValueError("paper ledger digest changed during verification")

    # Never accept local review/anchor events as independent evidence.  Signed
    # positive-path receipts can populate these fields only in a later adapter.
    metrics.update(
        {
            "ledger_sha256": ledger_sha,
            "immutable_ledger": False,
            "local_hash_chain_is_independently_immutable": False,
            "external_anchor_verified": False,
            "independent_reviewer_approved": False,
            **_AUTHORITY_FALSE,
        }
    )
    source = {
        "manifest_path": f"manifests/{manifest_path.name}",
        "ledger_path": f"ledgers/{ledger_path.name}",
        "manifest_sha256": manifest["manifest_sha256"],
        "manifest_file_sha256": hashlib.sha256(
            read_bounded_regular_file(
                manifest_path,
                root=root / "manifests",
                maximum_bytes=_MAX_MANIFEST_BYTES,
                label="paper manifest",
            )
        ).hexdigest(),
        "ledger_sha256": ledger_sha,
        "chain_tip_sha256": snapshot["verification"].get("chain_tip_sha256"),
        "event_count": snapshot["verification"].get("event_count"),
        "coverage_started_at": min(observed_timestamps),
        "coverage_ended_at": max(observed_timestamps),
        "strategy_version": manifest["strategy_version"],
        "strategy_manifest_sha256": manifest.get("strategy_sha256"),
        "policy_sha256": manifest.get("policy_sha256"),
        "prior_shadow": dict(prior),
        "verification_scope": "local tamper-evident chain; not independent immutability",
    }
    return metrics, source


def _attestation_relative_paths(paper_manifest_sha256: str) -> tuple[str, str]:
    """Return the only supported signed-document paths for one paper chain."""
    if not _SHA256.fullmatch(str(paper_manifest_sha256 or "")):
        raise ValueError("paper manifest digest is invalid for attestation lookup")
    return (
        f"{ATTESTATION_DIRECTORY}/{paper_manifest_sha256}{EXTERNAL_ANCHOR_SUFFIX}",
        f"{ATTESTATION_DIRECTORY}/{paper_manifest_sha256}{REVIEWER_ATTESTATION_SUFFIX}",
    )


def _read_attestation_document(
    path: Path,
    *,
    paper_root: Path,
    label: str,
) -> tuple[dict[str, Any], str]:
    payload = read_bounded_regular_file(
        path,
        root=paper_root / ATTESTATION_DIRECTORY,
        maximum_bytes=_MAX_ATTESTATION_BYTES,
        label=label,
    )
    document = _strict_object(payload)
    after = read_bounded_regular_file(
        path,
        root=paper_root / ATTESTATION_DIRECTORY,
        maximum_bytes=_MAX_ATTESTATION_BYTES,
        label=label,
    )
    if payload != after:
        raise ValueError(f"{label} changed during verification")
    return document, hashlib.sha256(payload).hexdigest()


def _pinned_trust_store() -> tuple[dict[str, Any], str]:
    """Load the repository-pinned trust store once as verified bytes."""
    if PINNED_TRUST_STORE.is_symlink():
        raise ValueError("pinned trust store cannot be a symlink")
    payload = read_bounded_regular_file(
        PINNED_TRUST_STORE,
        root=PINNED_TRUST_STORE.parent,
        maximum_bytes=_MAX_ATTESTATION_BYTES,
        label="pinned trusted reviewer key store",
    )
    store = _strict_object(payload)
    after = read_bounded_regular_file(
        PINNED_TRUST_STORE,
        root=PINNED_TRUST_STORE.parent,
        maximum_bytes=_MAX_ATTESTATION_BYTES,
        label="pinned trusted reviewer key store",
    )
    if payload != after:
        raise ValueError("pinned trust store changed during verification")
    return store, hashlib.sha256(payload).hexdigest()


def _attestation_bindings(
    *,
    ticker: str,
    paper_source: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Derive closed anchor/reviewer contracts from the verified paper chain."""
    strategy_sha = str(paper_source.get("strategy_manifest_sha256") or "")
    policy_sha = str(paper_source.get("policy_sha256") or "")
    manifest_sha = str(paper_source.get("manifest_sha256") or "")
    ledger_sha = str(paper_source.get("ledger_sha256") or "")
    chain_tip = str(paper_source.get("chain_tip_sha256") or "")
    event_count = paper_source.get("event_count")
    coverage_start = str(paper_source.get("coverage_started_at") or "")
    coverage_end = str(paper_source.get("coverage_ended_at") or "")
    for field, value in (
        ("strategy_sha256", strategy_sha),
        ("prospective_policy_sha256", policy_sha),
        ("prospective_manifest_sha256", manifest_sha),
        ("ledger_sha256", ledger_sha),
        ("ledger_tip_sha256", chain_tip),
    ):
        if not _SHA256.fullmatch(value):
            raise ValueError(f"verified paper source has invalid {field}")
    if isinstance(event_count, bool) or not isinstance(event_count, int) or event_count < 1:
        raise ValueError("verified paper source has invalid event_count")
    coverage_start = _timestamp_utc(coverage_start, "coverage_started_at")
    coverage_end = _timestamp_utc(coverage_end, "coverage_ended_at")
    if datetime.fromisoformat(coverage_start) > datetime.fromisoformat(coverage_end):
        raise ValueError("verified paper coverage interval is invalid")

    anchor_bindings = {
        "strategy_sha256": strategy_sha,
        "prospective_policy_sha256": policy_sha,
        "prospective_manifest_sha256": manifest_sha,
        "ledger_sha256": ledger_sha,
        "ledger_tip_sha256": chain_tip,
        "ledger_event_count": event_count,
        "coverage_started_at": coverage_start,
        "coverage_ended_at": coverage_end,
    }
    reliability_policy_sha = canonical_sha256(asdict(ReliabilityThresholds()))
    review_subject = {
        "schema_version": "prospective_independent_review_subject_v1",
        "ticker": ticker,
        **anchor_bindings,
        "reliability_policy_sha256": reliability_policy_sha,
        "research_only": True,
        **_AUTHORITY_FALSE,
    }
    reviewer_bindings = {
        "review_packet_sha256": canonical_sha256(review_subject),
        "strategy_sha256": strategy_sha,
        "reliability_policy_sha256": reliability_policy_sha,
        "prospective_policy_sha256": policy_sha,
        "prospective_manifest_sha256": manifest_sha,
        "ledger_sha256": ledger_sha,
        "ledger_tip_sha256": chain_tip,
        "ledger_event_count": event_count,
        "coverage_started_at": coverage_start,
        "coverage_ended_at": coverage_end,
    }
    return anchor_bindings, reviewer_bindings, review_subject


def _verify_paper_attestations(
    *,
    ticker: str,
    trusted_as_of: date,
    paper_root: Path,
    paper_source: Mapping[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]], bool, bool, bool]:
    """Verify deterministic exact-paper receipts and return fail-closed state.

    The tuple contains the source-manifest section, diagnostics, anchor flag,
    reviewer-approval flag, and a blocking-invalid flag.
    """
    manifest_sha = str(paper_source.get("manifest_sha256") or "")
    anchor_relative, reviewer_relative = _attestation_relative_paths(manifest_sha)
    attestation_root = paper_root / ATTESTATION_DIRECTORY
    section: dict[str, Any] = {
        "schema_version": FUTURE_ATTESTATION_SCHEMA,
        "paper_manifest_sha256": manifest_sha,
        "external_anchor_path": anchor_relative,
        "reviewer_attestation_path": reviewer_relative,
        "external_anchor_receipt_sha256": None,
        "reviewer_attestation_sha256": None,
        "external_anchor_verified": False,
        "independent_reviewer_approved": False,
        "trust_store_path": "configs/trusted_reviewer_keys.json",
        "trust_store_file_sha256": None,
        "trust_store_canonical_sha256": None,
        "anchor_expected_bindings_sha256": None,
        "reviewer_expected_bindings_sha256": None,
        "review_subject": None,
        "scope": (
            "signed documents bound to the exact strategy, policy, paper manifest, "
            "ledger, chain tip, event count, and coverage interval"
        ),
    }
    diagnostics: list[dict[str, Any]] = []
    if attestation_root.is_symlink():
        section["error"] = "paper attestations directory cannot be a symlink"
        diagnostics.append(
            {
                "source": "signed_attestations",
                "status": "INVALID_EXACT_ATTESTATION_DIRECTORY",
                "error": section["error"],
            }
        )
        return section, diagnostics, False, False, True
    if attestation_root.exists() and not attestation_root.is_dir():
        section["error"] = "paper attestations path is not a directory"
        diagnostics.append(
            {
                "source": "signed_attestations",
                "status": "INVALID_EXACT_ATTESTATION_DIRECTORY",
                "error": section["error"],
            }
        )
        return section, diagnostics, False, False, True

    anchor_path = paper_root / anchor_relative
    reviewer_path = paper_root / reviewer_relative
    anchor_present = anchor_path.exists() or anchor_path.is_symlink()
    reviewer_present = reviewer_path.exists() or reviewer_path.is_symlink()
    if not anchor_present:
        diagnostics.append({"source": "external_anchor", "status": "NOT_FOUND"})
    if not reviewer_present:
        diagnostics.append({"source": "independent_reviewer", "status": "NOT_FOUND"})
    if not anchor_present and not reviewer_present:
        return section, diagnostics, False, False, False

    try:
        trust_store, trust_file_sha = _pinned_trust_store()
        section["trust_store_file_sha256"] = trust_file_sha
        section["trust_store_canonical_sha256"] = canonical_sha256(trust_store)
        anchor_bindings, reviewer_bindings, review_subject = _attestation_bindings(
            ticker=ticker,
            paper_source=paper_source,
        )
        section["anchor_expected_bindings_sha256"] = canonical_sha256(anchor_bindings)
        section["reviewer_expected_bindings_sha256"] = canonical_sha256(
            reviewer_bindings
        )
        section["review_subject"] = review_subject
    except (OSError, TypeError, ValueError) as exc:
        section["error"] = str(exc)
        diagnostics.append(
            {
                "source": "signed_attestations",
                "status": "INVALID_PINNED_TRUST_OR_BINDINGS",
                "error": str(exc),
            }
        )
        return section, diagnostics, False, False, True

    anchor_verified = False
    reviewer_approved = False
    invalid = False
    if anchor_present:
        try:
            document, file_sha = _read_attestation_document(
                anchor_path,
                paper_root=paper_root,
                label="external anchor receipt",
            )
            section["external_anchor_receipt_sha256"] = file_sha
            verification = verify_external_anchor(
                document,
                expected_bindings=anchor_bindings,
                as_of=trusted_as_of,
                trust_store=trust_store,
            )
            section["external_anchor_verification"] = verification
            anchor_verified = verification.get("external_anchor_verified") is True
            if not anchor_verified:
                invalid = True
                diagnostics.append(
                    {
                        "source": "external_anchor",
                        "status": "INVALID_EXACT_RECEIPT",
                        "errors": list(verification.get("errors") or []),
                    }
                )
            else:
                diagnostics.append(
                    {"source": "external_anchor", "status": "VERIFIED_SIGNED_RECEIPT"}
                )
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            invalid = True
            section["external_anchor_error"] = str(exc)
            diagnostics.append(
                {
                    "source": "external_anchor",
                    "status": "INVALID_EXACT_RECEIPT",
                    "error": str(exc),
                }
            )

    if reviewer_present:
        try:
            document, file_sha = _read_attestation_document(
                reviewer_path,
                paper_root=paper_root,
                label="independent reviewer attestation",
            )
            section["reviewer_attestation_sha256"] = file_sha
            verification = verify_reviewer_attestation(
                document,
                expected_bindings=reviewer_bindings,
                as_of=trusted_as_of,
                trust_store=trust_store,
            )
            section["reviewer_attestation_verification"] = verification
            reviewer_approved = (
                verification.get("verified") is True
                and verification.get("approved") is True
            )
            if not reviewer_approved:
                invalid = True
                diagnostics.append(
                    {
                        "source": "independent_reviewer",
                        "status": "INVALID_OR_UNAPPROVED_EXACT_ATTESTATION",
                        "decision": verification.get("decision"),
                        "errors": list(verification.get("errors") or []),
                    }
                )
            else:
                diagnostics.append(
                    {
                        "source": "independent_reviewer",
                        "status": "VERIFIED_APPROVED_ATTESTATION",
                    }
                )
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            invalid = True
            section["reviewer_attestation_error"] = str(exc)
            diagnostics.append(
                {
                    "source": "independent_reviewer",
                    "status": "INVALID_EXACT_ATTESTATION",
                    "error": str(exc),
                }
            )

    if invalid:
        anchor_verified = False
        reviewer_approved = False
    section["external_anchor_verified"] = anchor_verified
    section["independent_reviewer_approved"] = reviewer_approved
    return section, diagnostics, anchor_verified, reviewer_approved, invalid


def load_verified_prospective_evidence(
    backtest: Mapping[str, Any],
    *,
    ticker: str,
    as_of: Any,
    prospective_root: Path | str | None,
    paper_root: Path | str | None = None,
) -> dict[str, Any]:
    """Return exact-strategy local prospective evidence plus source bindings.

    Missing or stale evidence is a normal fail-closed result.  An exact-identity
    manifest/ledger that is malformed or tampered is reported as
    ``INVALID_FAIL_CLOSED`` and contributes no prospective gate evidence.
    """
    if not isinstance(backtest, Mapping):
        raise TypeError("backtest must be a mapping")
    symbol = str(ticker or "").strip().upper()
    if not _TICKER.fullmatch(symbol):
        raise ValueError("ticker must be a safe 1-15 character symbol")
    trusted_as_of = _as_of_date(as_of)
    strategy_version, strategy_sha, strategy_manifest = strategy_identity(backtest)
    if not strategy_version or not _SHA256.fullmatch(strategy_sha):
        raise ValueError("canonical backtest has no complete strategy identity")

    shadow_root = _safe_root(prospective_root, "prospective")
    manual_paper_root = _safe_root(paper_root, "paper")
    diagnostics: list[dict[str, Any]] = []
    source_manifest: dict[str, Any] = {
        "schema_version": SOURCE_MANIFEST_SCHEMA,
        "ticker": symbol,
        "expected_strategy_version": strategy_version,
        "expected_strategy_manifest_sha256": strategy_sha,
        "shadow": {},
        "paper": {},
        "future_attestations": {
            "schema_version": FUTURE_ATTESTATION_SCHEMA,
            "paper_manifest_sha256": None,
            "external_anchor_path": None,
            "reviewer_attestation_path": None,
            "external_anchor_receipt_sha256": None,
            "reviewer_attestation_sha256": None,
            "external_anchor_verified": False,
            "independent_reviewer_approved": False,
            "scope": (
                "separately signed receipts bound to the exact strategy, policy, "
                "paper manifest, ledger, chain tip, event count, and coverage interval"
            ),
        },
    }
    shadow_trading: dict[str, Any] = {}
    paper_trading: dict[str, Any] = {}
    methodology: dict[str, Any] = {
        "verification_scope": "path-rebuilt exact-strategy prospective sources only"
    }
    blocking_error = False
    external_anchor_verified = False
    independent_reviewer_approved = False

    if shadow_root is None or not shadow_root.exists():
        diagnostics.append({"source": "shadow", "status": "NOT_FOUND"})
        shadow_manifests: list[tuple[Path, dict[str, Any]]] = []
    else:
        from src.research import prospective_validation as shadow_runtime

        shadow_manifests = []
        for path in _manifest_paths(shadow_root, symbol, "prospective"):
            manifest, diagnostic, exact_failure = _read_manifest_candidate(
                path,
                root=shadow_root,
                expected_strategy_version=strategy_version,
                loader=shadow_runtime._load_manifest,
                label="shadow",
            )
            diagnostics.append(diagnostic)
            blocking_error = blocking_error or exact_failure
            if manifest is not None:
                shadow_manifests.append((path, manifest))

    superseded = {
        str(manifest.get("supersedes_manifest_sha256"))
        for _, manifest in shadow_manifests
        if manifest.get("supersedes_manifest_sha256")
    }
    active_shadow = [
        (path, manifest)
        for path, manifest in shadow_manifests
        if manifest.get("schema_version") == "prospective_validation_v2"
        and manifest.get("manifest_sha256") not in superseded
    ]
    exact_shadow = [
        (path, manifest)
        for path, manifest in active_shadow
        if manifest.get("ticker") == symbol
        and manifest.get("strategy_version") == strategy_version
        and manifest.get("strategy_sha256") == strategy_sha
        and isinstance(manifest.get("strategy_identity"), Mapping)
        and manifest["strategy_identity"].get("sha256") == strategy_sha
        and manifest["strategy_identity"].get("manifest") == strategy_manifest
    ]
    if len(exact_shadow) > 1:
        diagnostics.append(
            {"source": "shadow", "status": "AMBIGUOUS_EXACT_STRATEGY_MANIFESTS"}
        )
        blocking_error = True
    elif len(exact_shadow) == 1 and not blocking_error:
        shadow_path, shadow_manifest = exact_shadow[0]
        try:
            shadow_trading, verified_methodology, shadow_source = _shadow_evidence(
                shadow_path,
                shadow_manifest,
                root=shadow_root,  # type: ignore[arg-type]
                as_of=trusted_as_of,
            )
            methodology.update(verified_methodology)
            source_manifest["shadow"] = shadow_source
            diagnostics.append({"source": "shadow", "status": "VERIFIED_LOCAL_CHAIN"})
        except (OSError, TypeError, ValueError) as exc:
            diagnostics.append(
                {"source": "shadow", "status": "INVALID_EXACT_CHAIN", "error": str(exc)}
            )
            blocking_error = True
            shadow_trading = {}
            methodology = {
                "verification_scope": "path-rebuilt exact-strategy prospective sources only"
            }
    elif not exact_shadow and active_shadow:
        diagnostics.append(
            {
                "source": "shadow",
                "status": "STALE_STRATEGY",
                "reason": "active shadow strategy identity does not match canonical strategy",
                "observed_strategy_versions": sorted(
                    {
                        str(manifest.get("strategy_version") or "")
                        for _, manifest in active_shadow
                    }
                ),
            }
        )
    elif not shadow_manifests:
        if not any(row.get("source") == "shadow" for row in diagnostics):
            diagnostics.append({"source": "shadow", "status": "NOT_FOUND"})

    if manual_paper_root is None or not manual_paper_root.exists():
        diagnostics.append({"source": "paper", "status": "NOT_FOUND"})
        paper_manifests: list[tuple[Path, dict[str, Any]]] = []
    else:
        from src.research import paper_runtime

        paper_manifests = []
        for path in _manifest_paths(manual_paper_root, symbol, "paper"):
            manifest, diagnostic, exact_failure = _read_manifest_candidate(
                path,
                root=manual_paper_root,
                expected_strategy_version=strategy_version,
                loader=paper_runtime._load_manifest,
                label="paper",
            )
            diagnostics.append(diagnostic)
            blocking_error = blocking_error or exact_failure
            if manifest is not None:
                paper_manifests.append((path, manifest))

    exact_paper = [
        (path, manifest)
        for path, manifest in paper_manifests
        if manifest.get("ticker") == symbol
        and manifest.get("strategy_version") == strategy_version
        and manifest.get("strategy_sha256") == strategy_sha
        and isinstance(manifest.get("strategy_identity"), Mapping)
        and manifest["strategy_identity"].get("sha256") == strategy_sha
        and manifest["strategy_identity"].get("manifest") == strategy_manifest
    ]
    if len(exact_paper) > 1:
        diagnostics.append(
            {"source": "paper", "status": "AMBIGUOUS_EXACT_STRATEGY_MANIFESTS"}
        )
        blocking_error = True
    elif len(exact_paper) == 1 and not blocking_error:
        if not source_manifest["shadow"]:
            diagnostics.append(
                {"source": "paper", "status": "EXACT_SHADOW_SOURCE_REQUIRED"}
            )
        else:
            paper_path, paper_manifest = exact_paper[0]
            try:
                paper_trading, paper_source = _paper_evidence(
                    paper_path,
                    paper_manifest,
                    root=manual_paper_root,  # type: ignore[arg-type]
                    as_of=trusted_as_of,
                    shadow_source=source_manifest["shadow"],
                )
                source_manifest["paper"] = paper_source
                diagnostics.append({"source": "paper", "status": "VERIFIED_LOCAL_CHAIN"})
            except (OSError, TypeError, ValueError) as exc:
                diagnostics.append(
                    {"source": "paper", "status": "INVALID_EXACT_CHAIN", "error": str(exc)}
                )
                blocking_error = True
                paper_trading = {}
    elif not exact_paper and paper_manifests:
        diagnostics.append(
            {
                "source": "paper",
                "status": "STALE_STRATEGY",
                "observed_strategy_versions": sorted(
                    {
                        str(manifest.get("strategy_version") or "")
                        for _, manifest in paper_manifests
                    }
                ),
            }
        )
    elif not paper_manifests:
        if not any(row.get("source") == "paper" for row in diagnostics):
            diagnostics.append({"source": "paper", "status": "NOT_FOUND"})

    if source_manifest["paper"] and not blocking_error:
        (
            attestation_source,
            attestation_diagnostics,
            external_anchor_verified,
            independent_reviewer_approved,
            attestation_invalid,
        ) = _verify_paper_attestations(
            ticker=symbol,
            trusted_as_of=trusted_as_of,
            paper_root=manual_paper_root,  # type: ignore[arg-type]
            paper_source=source_manifest["paper"],
        )
        source_manifest["future_attestations"] = attestation_source
        diagnostics.extend(attestation_diagnostics)
        blocking_error = blocking_error or attestation_invalid
        if not blocking_error:
            if external_anchor_verified:
                paper_trading["immutable_ledger"] = True
                paper_trading["external_anchor_verified"] = True
            if independent_reviewer_approved:
                paper_trading["independent_reviewer_approved"] = True
            paper_trading.update(_AUTHORITY_FALSE)

    if blocking_error:
        status = "INVALID_FAIL_CLOSED"
        shadow_trading = {}
        paper_trading = {}
        methodology = {
            "verification_scope": "path-rebuilt exact-strategy prospective sources only"
        }
        source_manifest["shadow"] = {}
        source_manifest["paper"] = {}
        external_anchor_verified = False
        independent_reviewer_approved = False
    elif source_manifest["paper"]:
        status = "VERIFIED_LOCAL_CHAINS"
    elif source_manifest["shadow"]:
        status = "VERIFIED_LOCAL_SHADOW_ONLY"
    elif any(row.get("status") == "STALE_STRATEGY" for row in diagnostics):
        status = "STALE_STRATEGY"
    else:
        status = "NOT_FOUND"

    source_manifest["source_manifest_sha256"] = canonical_sha256(source_manifest)
    return {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "ticker": symbol,
        "trusted_as_of": trusted_as_of.isoformat(),
        "methodology": methodology,
        "shadow_trading": shadow_trading,
        "paper_trading": paper_trading,
        "diagnostics": diagnostics,
        "source_manifest": source_manifest,
        "research_only": True,
        "local_hash_chains_are_independently_immutable": False,
        "external_anchor_verified": external_anchor_verified,
        "independent_reviewer_approved": independent_reviewer_approved,
        **_AUTHORITY_FALSE,
    }


__all__ = [
    "FUTURE_ATTESTATION_SCHEMA",
    "SCHEMA_VERSION",
    "SOURCE_MANIFEST_SCHEMA",
    "load_verified_prospective_evidence",
]
