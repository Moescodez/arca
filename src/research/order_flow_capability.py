"""Fail-closed provenance audit for order-flow and ICT research features.

The project has useful OHLCV-derived features, but aggregate bars are not an
order book and do not identify trade aggressors.  This module makes that
boundary machine-readable.  It is intentionally pure: it performs no file,
network, broker, or provider operations and grants no trading authority.

Callers declare the immutable datasets and feature definitions used by one
research experiment.  :func:`audit_order_flow_capability` then reports which
claims those inputs can support.  :func:`merge_feature_gate` can append the
resulting feature-provenance gate to the broader reliability decision without
changing the core reliability policy.
"""

from __future__ import annotations

import copy
import math
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


STATUS_SUPPORTED_PROXY = "SUPPORTED_PROXY"
STATUS_SUPPORTED_MEASUREMENT = "SUPPORTED_MEASUREMENT"
STATUS_NOT_SUPPORTED = "NOT_SUPPORTED"

EVIDENCE_BAR_PROXY = "aggregate_bar_proxy"
EVIDENCE_TRADE = "timestamped_trade"
EVIDENCE_TRADE_QUOTE = "timestamped_trade_quote"
EVIDENCE_DEPTH = "displayed_book_depth"
EVIDENCE_ORDER_EVENT = "order_event_reconstruction"

_DATASET_KINDS = {"bar", "trade", "quote", "depth", "order_event"}
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class FeatureRequirement:
    """Objective minimum evidence contract for one research feature."""

    feature_id: str
    label: str
    evidence_class: str
    claim_scope: str
    required_streams: Tuple[str, ...]
    required_fields: Tuple[Tuple[str, Tuple[str, ...]], ...]
    order_flow_measurement: bool = False
    max_bar_interval_seconds: Optional[int] = None
    requires_session_context: bool = False
    requires_objective_definition: bool = False
    requires_trade_quote_alignment: bool = False
    requires_aggressor_classification: bool = False
    minimum_depth_levels: int = 0
    limitations: Tuple[str, ...] = ()

    @property
    def measures_order_flow(self) -> bool:
        return self.order_flow_measurement

    def public_dict(self) -> Dict[str, Any]:
        value = asdict(self)
        value["required_fields"] = {
            kind: list(fields) for kind, fields in self.required_fields
        }
        value["required_streams"] = list(self.required_streams)
        value["limitations"] = list(self.limitations)
        value["measures_order_flow"] = self.measures_order_flow
        return value


def _fields(kind: str, *names: str) -> Tuple[str, Tuple[str, ...]]:
    return kind, tuple(names)


FEATURE_REQUIREMENTS: Dict[str, FeatureRequirement] = {
    "daily_volume_participation_proxy": FeatureRequirement(
        feature_id="daily_volume_participation_proxy",
        label="Daily volume participation proxy",
        evidence_class=EVIDENCE_BAR_PROXY,
        claim_scope="Relative aggregate volume versus a frozen historical-bar baseline.",
        required_streams=("bar",),
        required_fields=(_fields("bar", "timestamp", "open", "high", "low", "close", "volume"),),
        max_bar_interval_seconds=86_400,
        limitations=(
            "Does not identify buyers, sellers, trade aggressors, institutions, or volume at price.",
        ),
    ),
    "rolling_bar_vwap_proxy": FeatureRequirement(
        feature_id="rolling_bar_vwap_proxy",
        label="Rolling aggregate-bar VWAP proxy",
        evidence_class=EVIDENCE_BAR_PROXY,
        claim_scope="Typical-price times aggregate-volume calculation over a frozen bar window.",
        required_streams=("bar",),
        required_fields=(_fields("bar", "timestamp", "high", "low", "close", "volume"),),
        max_bar_interval_seconds=86_400,
        limitations=(
            "Not an execution-grade session VWAP and not evidence of aggressor order flow.",
        ),
    ),
    "session_vwap_bar_proxy": FeatureRequirement(
        feature_id="session_vwap_bar_proxy",
        label="Intraday session VWAP bar proxy",
        evidence_class=EVIDENCE_BAR_PROXY,
        claim_scope="Session-reset volume-weighted typical price from intraday aggregate bars.",
        required_streams=("bar",),
        required_fields=(_fields("bar", "timestamp", "high", "low", "close", "volume"),),
        max_bar_interval_seconds=300,
        requires_session_context=True,
        requires_objective_definition=True,
        limitations=(
            "Aggregate bars lose within-bar trade order and cannot reconstruct true trade VWAP exactly.",
        ),
    ),
    "session_vwap_trade_benchmark": FeatureRequirement(
        feature_id="session_vwap_trade_benchmark",
        label="Trade-level session VWAP benchmark",
        evidence_class=EVIDENCE_TRADE,
        claim_scope="Session-reset price-times-size benchmark from condition-filtered trade prints.",
        required_streams=("trade",),
        required_fields=(_fields("trade", "timestamp", "price", "size", "trade_id", "conditions"),),
        requires_session_context=True,
        requires_objective_definition=True,
        limitations=(
            "A trade-level VWAP is an execution benchmark; it does not by itself classify buyer/seller aggression.",
        ),
    ),
    "ict_three_bar_fvg_candidate": FeatureRequirement(
        feature_id="ict_three_bar_fvg_candidate",
        label="Three-bar fair-value-gap candidate",
        evidence_class=EVIDENCE_BAR_PROXY,
        claim_scope="Deterministic non-overlap between candle one and candle three under a frozen rule.",
        required_streams=("bar",),
        required_fields=(_fields("bar", "timestamp", "open", "high", "low", "close"),),
        max_bar_interval_seconds=86_400,
        requires_objective_definition=True,
        limitations=(
            "A bar gap is a price-pattern candidate, not proof of inefficiency, institutional activity, or future fill.",
        ),
    ),
    "ict_orb_fvg_candidate": FeatureRequirement(
        feature_id="ict_orb_fvg_candidate",
        label="Opening-range plus FVG candidate",
        evidence_class=EVIDENCE_BAR_PROXY,
        claim_scope="Time-bounded opening range and deterministic FVG candidate from intraday bars.",
        required_streams=("bar",),
        required_fields=(_fields("bar", "timestamp", "open", "high", "low", "close", "volume"),),
        max_bar_interval_seconds=900,
        requires_session_context=True,
        requires_objective_definition=True,
        limitations=(
            "Close location and aggregate bar volume are not aggressor flow or institutional intent.",
        ),
    ),
    "ict_structure_shift_candidate": FeatureRequirement(
        feature_id="ict_structure_shift_candidate",
        label="Bar-defined structure-shift candidate",
        evidence_class=EVIDENCE_BAR_PROXY,
        claim_scope="Frozen swing, break, close-confirmation, and invalidation rules over OHLC bars.",
        required_streams=("bar",),
        required_fields=(_fields("bar", "timestamp", "open", "high", "low", "close"),),
        max_bar_interval_seconds=3_600,
        requires_session_context=True,
        requires_objective_definition=True,
        limitations=(
            "A BOS/MSS/CHOCH label is a bar-derived hypothesis unless separately confirmed with suitable flow data.",
        ),
    ),
    "ict_liquidity_sweep_bar_proxy": FeatureRequirement(
        feature_id="ict_liquidity_sweep_bar_proxy",
        label="Liquidity-sweep bar proxy",
        evidence_class=EVIDENCE_BAR_PROXY,
        claim_scope="Excursion beyond a frozen prior level plus an objective close/retrace condition.",
        required_streams=("bar",),
        required_fields=(_fields("bar", "timestamp", "open", "high", "low", "close", "volume"),),
        max_bar_interval_seconds=300,
        requires_session_context=True,
        requires_objective_definition=True,
        limitations=(
            "The proxy cannot establish resting liquidity, stop orders, liquidation, or the identity of participants.",
        ),
    ),
    "aggressor_trade_delta": FeatureRequirement(
        feature_id="aggressor_trade_delta",
        label="Aggressor-classified trade delta",
        evidence_class=EVIDENCE_TRADE_QUOTE,
        claim_scope="Buy- versus sell-initiated size under a frozen, validated classification policy.",
        required_streams=("trade", "quote"),
        required_fields=(
            _fields("trade", "timestamp", "price", "size", "trade_id", "conditions"),
            _fields("quote", "timestamp", "bid_price", "ask_price", "bid_size", "ask_size", "conditions"),
        ),
        order_flow_measurement=True,
        requires_session_context=True,
        requires_objective_definition=True,
        requires_trade_quote_alignment=True,
        requires_aggressor_classification=True,
        limitations=(
            "Classification is an estimate whose error depends on quote latency, venue coverage, and trade conditions.",
        ),
    ),
    "cumulative_volume_delta": FeatureRequirement(
        feature_id="cumulative_volume_delta",
        label="Cumulative volume delta",
        evidence_class=EVIDENCE_TRADE_QUOTE,
        claim_scope="Cumulative aggressor-classified size with explicit reset and session rules.",
        required_streams=("trade", "quote"),
        required_fields=(
            _fields("trade", "timestamp", "price", "size", "trade_id", "conditions"),
            _fields("quote", "timestamp", "bid_price", "ask_price", "bid_size", "ask_size", "conditions"),
        ),
        order_flow_measurement=True,
        requires_session_context=True,
        requires_objective_definition=True,
        requires_trade_quote_alignment=True,
        requires_aggressor_classification=True,
        limitations=(
            "CVD inherits trade-classification and venue-coverage error and is not a direct record of participant intent.",
        ),
    ),
    "footprint_imbalance": FeatureRequirement(
        feature_id="footprint_imbalance",
        label="Price-level footprint imbalance",
        evidence_class=EVIDENCE_TRADE_QUOTE,
        claim_scope="Aggressor-classified volume aggregated at objective price levels and intervals.",
        required_streams=("trade", "quote"),
        required_fields=(
            _fields("trade", "timestamp", "price", "size", "trade_id", "conditions"),
            _fields("quote", "timestamp", "bid_price", "ask_price", "bid_size", "ask_size", "conditions"),
        ),
        order_flow_measurement=True,
        requires_session_context=True,
        requires_objective_definition=True,
        requires_trade_quote_alignment=True,
        requires_aggressor_classification=True,
        limitations=(
            "Footprint imbalance is sensitive to tick normalization, classification error, and incomplete venues.",
        ),
    ),
    "displayed_book_imbalance": FeatureRequirement(
        feature_id="displayed_book_imbalance",
        label="Displayed order-book imbalance",
        evidence_class=EVIDENCE_DEPTH,
        claim_scope="Bid/ask displayed size imbalance across frozen depth levels.",
        required_streams=("depth",),
        required_fields=(_fields("depth", "timestamp", "side", "price", "size", "level", "action"),),
        requires_session_context=True,
        requires_objective_definition=True,
        minimum_depth_levels=5,
        limitations=(
            "Displayed depth excludes hidden liquidity and may include fleeting or cancelled orders.",
        ),
    ),
    "absorption_candidate": FeatureRequirement(
        feature_id="absorption_candidate",
        label="Absorption candidate",
        evidence_class=EVIDENCE_DEPTH,
        claim_scope="Frozen relationship between classified aggressive flow, price response, and displayed depth replenishment.",
        required_streams=("trade", "quote", "depth"),
        required_fields=(
            _fields("trade", "timestamp", "price", "size", "trade_id", "conditions"),
            _fields("quote", "timestamp", "bid_price", "ask_price", "bid_size", "ask_size", "conditions"),
            _fields("depth", "timestamp", "side", "price", "size", "level", "action"),
        ),
        order_flow_measurement=True,
        requires_session_context=True,
        requires_objective_definition=True,
        requires_trade_quote_alignment=True,
        requires_aggressor_classification=True,
        minimum_depth_levels=5,
        limitations=(
            "Absorption remains an observed microstructure pattern; participant identity and intent are not known.",
        ),
    ),
    "iceberg_candidate": FeatureRequirement(
        feature_id="iceberg_candidate",
        label="Iceberg/replenishment candidate",
        evidence_class=EVIDENCE_ORDER_EVENT,
        claim_scope="Repeated executions and replenishment under an order-event reconstruction policy.",
        required_streams=("trade", "order_event"),
        required_fields=(
            _fields("trade", "timestamp", "price", "size", "trade_id", "conditions"),
            _fields("order_event", "timestamp", "order_id", "side", "price", "size", "action", "sequence"),
        ),
        order_flow_measurement=True,
        requires_session_context=True,
        requires_objective_definition=True,
        requires_trade_quote_alignment=True,
        limitations=(
            "A candidate does not prove one participant or hidden size without venue-complete order-level evidence.",
        ),
    ),
}


_INTERVAL_UNITS = {
    "s": 1,
    "sec": 1,
    "secs": 1,
    "second": 1,
    "seconds": 1,
    "m": 60,
    "min": 60,
    "mins": 60,
    "minute": 60,
    "minutes": 60,
    "h": 3_600,
    "hr": 3_600,
    "hour": 3_600,
    "hours": 3_600,
    "d": 86_400,
    "day": 86_400,
    "days": 86_400,
}


def _interval_seconds(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value) if math.isfinite(value) and value > 0 else None
    text = str(value).strip().lower().replace("_", "")
    match = re.fullmatch(r"(\d+)\s*([a-z]+)", text)
    if not match:
        return None
    multiplier = _INTERVAL_UNITS.get(match.group(2))
    return int(match.group(1)) * multiplier if multiplier else None


def _parse_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _finite_number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _normalized_fields(value: Any) -> set[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return set()
    return {
        str(item).strip().lower()
        for item in value
        if isinstance(item, str) and item.strip()
    }


def _identity_type(dataset: Mapping[str, Any]) -> Optional[str]:
    digest = str(dataset.get("data_sha256") or "").strip().lower()
    if _SHA256.fullmatch(digest):
        return "sha256"
    if str(dataset.get("dataset_id") or "").strip() and str(
        dataset.get("immutable_version") or ""
    ).strip():
        return "versioned_dataset_id"
    return None


def _safe_dataset_summary(dataset: Mapping[str, Any], as_of_date: date) -> Dict[str, Any]:
    kind = str(dataset.get("kind") or "").strip().lower()
    fields = _normalized_fields(dataset.get("fields"))
    observed_as_of = _parse_date(dataset.get("as_of"))
    issues: List[str] = []
    if kind not in _DATASET_KINDS:
        issues.append("recognized dataset kind")
    if not str(dataset.get("source_name") or "").strip():
        issues.append("source_name")
    if not _identity_type(dataset):
        issues.append("immutable dataset id/version or SHA-256")
    if observed_as_of is None:
        issues.append("valid as_of date")
    elif observed_as_of > as_of_date:
        issues.append("as_of not later than audit date")
    if not fields:
        issues.append("declared fields")
    if dataset.get("timestamp_ordered") is not True:
        issues.append("timestamp_ordered=true")
    return {
        "source_name": str(dataset.get("source_name") or "").strip() or "unspecified",
        "kind": kind or "unspecified",
        "as_of": observed_as_of.isoformat() if observed_as_of else None,
        "interval_seconds": _interval_seconds(
            dataset.get("interval_seconds") or dataset.get("interval")
        ),
        "field_count": len(fields),
        "identity_type": _identity_type(dataset),
        "timezone_declared": bool(str(dataset.get("timezone") or "").strip()),
        "session_calendar_declared": bool(
            str(dataset.get("session_calendar") or "").strip()
        ),
        "venue_coverage_declared": bool(dataset.get("venue_coverage")),
        "provenance_complete": not issues,
        "provenance_issues": issues,
    }


def _base_dataset_missing(
    dataset: Mapping[str, Any], as_of_date: date, required_fields: Iterable[str]
) -> List[str]:
    summary = _safe_dataset_summary(dataset, as_of_date)
    missing = list(summary["provenance_issues"])
    observed = _normalized_fields(dataset.get("fields"))
    absent = sorted(set(required_fields) - observed)
    if absent:
        missing.append("fields: " + ", ".join(absent))
    return missing


def _select_stream(
    datasets: Sequence[Mapping[str, Any]],
    *,
    kind: str,
    fields: Iterable[str],
    as_of_date: date,
    max_bar_interval_seconds: Optional[int],
    session_context: bool,
    minimum_depth_levels: int,
) -> Tuple[Optional[Mapping[str, Any]], List[str]]:
    candidates = [
        dataset
        for dataset in datasets
        if str(dataset.get("kind") or "").strip().lower() == kind
    ]
    if not candidates:
        return None, [f"{kind} stream"]

    scored: List[Tuple[int, Mapping[str, Any], List[str]]] = []
    for dataset in candidates:
        missing = _base_dataset_missing(dataset, as_of_date, fields)
        if kind == "bar" and max_bar_interval_seconds is not None:
            seconds = _interval_seconds(
                dataset.get("interval_seconds") or dataset.get("interval")
            )
            if seconds is None:
                missing.append("valid bar interval")
            elif seconds > max_bar_interval_seconds:
                missing.append(f"bar interval <= {max_bar_interval_seconds} seconds")
        if session_context:
            if not str(dataset.get("timezone") or "").strip():
                missing.append("timezone")
            if not str(dataset.get("session_calendar") or "").strip():
                missing.append("session_calendar")
        if kind in {"trade", "quote", "depth", "order_event"}:
            if not dataset.get("venue_coverage"):
                missing.append("venue_coverage")
            if not str(dataset.get("condition_policy_version") or "").strip():
                missing.append("condition_policy_version")
            if dataset.get("sequence_preserved") is not True:
                missing.append("sequence_preserved=true")
        if kind == "depth":
            levels = _finite_number(dataset.get("depth_levels"))
            if levels is None or levels < minimum_depth_levels:
                missing.append(f"depth_levels >= {minimum_depth_levels}")
            if str(dataset.get("update_mode") or "").strip().lower() not in {
                "snapshot",
                "incremental",
            }:
                missing.append("depth update_mode snapshot or incremental")
        if kind == "order_event" and dataset.get("order_ids_stable") is not True:
            missing.append("order_ids_stable=true")
        scored.append((len(set(missing)), dataset, sorted(set(missing))))
    _, selected, missing = min(scored, key=lambda row: row[0])
    return selected, missing


_DEFINITION_FIELDS = (
    "definition_id",
    "version",
    "confirmation_rule",
    "invalidation_rule",
    "falsification_rule",
    "timestamp_rule",
)
_CLASSIFICATION_FIELDS = (
    "method",
    "version",
    "quote_lag_policy",
    "midpoint_policy",
    "unclassified_trade_policy",
)


def _objective_definition_missing(packet: Mapping[str, Any], feature_id: str) -> List[str]:
    definitions = _mapping(packet.get("feature_definitions"))
    definition = _mapping(definitions.get(feature_id))
    missing = [
        f"feature definition {field}"
        for field in _DEFINITION_FIELDS
        if not str(definition.get(field) or "").strip()
    ]
    if definition.get("frozen_before_evaluation") is not True:
        missing.append("feature definition frozen_before_evaluation=true")
    digest = str(definition.get("definition_sha256") or "").strip().lower()
    if not _SHA256.fullmatch(digest):
        missing.append("feature definition SHA-256")
    return missing


def _alignment_missing(packet: Mapping[str, Any]) -> List[str]:
    alignment = _mapping(packet.get("stream_alignment"))
    missing = []
    if alignment.get("same_instrument") is not True:
        missing.append("stream alignment same_instrument=true")
    if alignment.get("clock_synchronized") is not True:
        missing.append("stream alignment clock_synchronized=true")
    if alignment.get("sequence_preserved") is not True:
        missing.append("stream alignment sequence_preserved=true")
    tolerance = _finite_number(alignment.get("join_tolerance_ms"))
    if tolerance is None or not 0 <= tolerance <= 1_000:
        missing.append("stream alignment join_tolerance_ms between 0 and 1000")
    return missing


def _classification_missing(packet: Mapping[str, Any]) -> List[str]:
    classifier = _mapping(packet.get("aggressor_classification"))
    missing = [
        f"aggressor classification {field}"
        for field in _CLASSIFICATION_FIELDS
        if not str(classifier.get(field) or "").strip()
    ]
    if classifier.get("locked_before_evaluation") is not True:
        missing.append("aggressor classification locked_before_evaluation=true")
    validation_hash = str(classifier.get("validation_sample_sha256") or "").strip().lower()
    if not _SHA256.fullmatch(validation_hash):
        missing.append("aggressor classification validation-sample SHA-256")
    return missing


def _attestation_missing(
    packet: Mapping[str, Any], as_of_date: date, *, microstructure_data: bool
) -> Tuple[List[str], Dict[str, Any]]:
    """Validate a caller-supplied verification receipt without echoing secrets."""
    attestation = _mapping(packet.get("provenance_attestation"))
    missing: List[str] = []
    manifest_hash = str(attestation.get("manifest_sha256") or "").strip().lower()
    if not _SHA256.fullmatch(manifest_hash):
        missing.append("provenance attestation manifest SHA-256")
    verified_at = _parse_date(attestation.get("verified_at"))
    if verified_at is None:
        missing.append("provenance attestation verified_at")
    elif verified_at > as_of_date:
        missing.append("provenance attestation not future-dated")
    for field in ("verifier_id", "verification_method"):
        if not str(attestation.get(field) or "").strip():
            missing.append(f"provenance attestation {field}")
    for field in (
        "dataset_hashes_recomputed",
        "schema_validated",
        "timestamp_order_validated",
        "no_future_records_validated",
        "definition_hashes_recomputed",
    ):
        if attestation.get(field) is not True:
            missing.append(f"provenance attestation {field}=true")
    if microstructure_data:
        for field in (
            "provider_entitlements_confirmed",
            "venue_coverage_reviewed",
            "fallback_rows_excluded",
        ):
            if attestation.get(field) is not True:
                missing.append(f"provenance attestation {field}=true")
    summary = {
        "manifest_hash_present": bool(_SHA256.fullmatch(manifest_hash)),
        "verified_at": verified_at.isoformat() if verified_at else None,
        "verifier_id_present": bool(str(attestation.get("verifier_id") or "").strip()),
        "verification_method_present": bool(
            str(attestation.get("verification_method") or "").strip()
        ),
        "dataset_hashes_recomputed": attestation.get("dataset_hashes_recomputed") is True,
        "schema_validated": attestation.get("schema_validated") is True,
        "timestamp_order_validated": attestation.get("timestamp_order_validated") is True,
        "no_future_records_validated": attestation.get("no_future_records_validated") is True,
        "definition_hashes_recomputed": attestation.get("definition_hashes_recomputed") is True,
        "provider_entitlements_confirmed": (
            attestation.get("provider_entitlements_confirmed") is True
            if microstructure_data
            else None
        ),
        "venue_coverage_reviewed": (
            attestation.get("venue_coverage_reviewed") is True
            if microstructure_data
            else None
        ),
        "fallback_rows_excluded": (
            attestation.get("fallback_rows_excluded") is True
            if microstructure_data
            else None
        ),
        "complete": not missing,
    }
    return sorted(set(missing)), summary


def _evaluate_feature(
    requirement: FeatureRequirement,
    packet: Mapping[str, Any],
    datasets: Sequence[Mapping[str, Any]],
    as_of_date: date,
) -> Dict[str, Any]:
    required_fields = dict(requirement.required_fields)
    missing: List[str] = []
    used: List[Dict[str, Any]] = []
    for kind in requirement.required_streams:
        selected, stream_missing = _select_stream(
            datasets,
            kind=kind,
            fields=required_fields.get(kind, ()),
            as_of_date=as_of_date,
            max_bar_interval_seconds=requirement.max_bar_interval_seconds,
            session_context=requirement.requires_session_context,
            minimum_depth_levels=requirement.minimum_depth_levels,
        )
        missing.extend(stream_missing)
        if selected is not None:
            summary = _safe_dataset_summary(selected, as_of_date)
            summary["required_fields_present"] = sorted(
                set(required_fields.get(kind, ()))
                & _normalized_fields(selected.get("fields"))
            )
            used.append(summary)
    if requirement.requires_objective_definition:
        missing.extend(_objective_definition_missing(packet, requirement.feature_id))
    if requirement.requires_trade_quote_alignment:
        missing.extend(_alignment_missing(packet))
    if requirement.requires_aggressor_classification:
        missing.extend(_classification_missing(packet))
    missing = sorted(set(missing))
    if missing:
        status = STATUS_NOT_SUPPORTED
        support_level = "none"
    elif requirement.evidence_class != EVIDENCE_BAR_PROXY:
        status = STATUS_SUPPORTED_MEASUREMENT
        support_level = "measured_with_declared_limitations"
    else:
        status = STATUS_SUPPORTED_PROXY
        support_level = "proxy_only"
    return {
        "feature_id": requirement.feature_id,
        "label": requirement.label,
        "status": status,
        "support_level": support_level,
        "evidence_class": requirement.evidence_class,
        "measures_order_flow": bool(
            requirement.measures_order_flow and status == STATUS_SUPPORTED_MEASUREMENT
        ),
        "claim_scope": requirement.claim_scope,
        "datasets_used": used,
        "missing_requirements": missing,
        "limitations": list(requirement.limitations),
    }


def feature_requirements_catalog() -> Dict[str, Dict[str, Any]]:
    """Return the public, deterministic requirement catalog."""
    return {
        feature_id: requirement.public_dict()
        for feature_id, requirement in FEATURE_REQUIREMENTS.items()
    }


def current_implementation_audit() -> Dict[str, Any]:
    """Describe code-level capability without asserting runtime/provider access.

    This is an implementation inventory, not a data-health check.  API keys,
    subscriptions, dataset contents, timestamps, and venue entitlements are not
    inspected.
    """
    return {
        "schema_version": "thesisforge_microstructure_inventory_v1",
        "audit_basis": "static implementation inventory; runtime availability not asserted",
        "components": [
            {
                "component": "YahooDataFetcher/local OHLCV cache",
                "implemented_evidence": "aggregate OHLCV bars",
                "maximum_claim_scope": "bar-derived proxies and price patterns",
                "true_order_flow": False,
            },
            {
                "component": "PolygonDataFetcher.get_intraday_bars",
                "implemented_evidence": "aggregate intraday OHLCV bars with Yahoo fallback",
                "maximum_claim_scope": "intraday bar proxies after source/fallback verification",
                "true_order_flow": False,
            },
            {
                "component": "PolygonDataFetcher.get_realtime_quote",
                "implemented_evidence": "single last-quote/last-trade snapshot",
                "maximum_claim_scope": "point-in-time quote context only; fallback may set bid and ask to last price",
                "true_order_flow": False,
            },
            {
                "component": "FVGAnalyzer / HTFStructureAnalyzer / ORBFVGStrategy",
                "implemented_evidence": "OHLCV-defined gap, range, and structure candidates",
                "maximum_claim_scope": "deterministic ICT-inspired bar hypotheses",
                "true_order_flow": False,
            },
        ],
        "implemented": {
            "daily_aggregate_bars": True,
            "intraday_aggregate_bar_client": True,
            "point_in_time_quote_snapshot_client": True,
            "historical_trade_sequence": False,
            "historical_quote_sequence": False,
            "aggressor_classifier": False,
            "price_level_footprint": False,
            "l2_depth_sequence": False,
            "l3_order_event_sequence": False,
            "true_order_flow_research_ready": False,
        },
        "blocked_claims": [
            "Daily or intraday OHLCV identifies buyers, sellers, institutions, or trade aggressors.",
            "A three-bar FVG proves institutional activity, inefficiency, or a future fill.",
            "A point-in-time quote snapshot is a historical order-flow sequence.",
            "Synthetic fallback bid/ask values are measured spread or quote evidence.",
            "ICT vocabulary establishes causation or profitability without an objective out-of-sample test.",
        ],
        "research_only": True,
        "provider_calls_performed": 0,
        "broker_calls_performed": 0,
        "live_trading_authorized": False,
    }


def audit_order_flow_capability(
    packet: Mapping[str, Any],
    *,
    as_of: Any,
    requested_features: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Audit feature/data fitness and return a sanitized, fail-closed result.

    ``packet`` may contain only declarations; this function never attempts to
    fetch or verify a provider externally.  Every dataset must have immutable
    identity, an as-of date, ordered timestamps, declared fields, and the
    feature-specific metadata defined above.
    """
    if not isinstance(packet, Mapping):
        raise TypeError("packet must be a mapping")
    as_of_date = _parse_date(as_of)
    if as_of_date is None:
        raise ValueError("as_of must be an explicit valid date or datetime")
    raw_datasets = packet.get("datasets")
    datasets = [row for row in raw_datasets or [] if isinstance(row, Mapping)]
    raw_requested = (
        list(requested_features)
        if requested_features is not None
        else list(packet.get("requested_features") or [])
    )
    feature_ids: List[str] = []
    for raw in raw_requested:
        feature_id = str(raw).strip()
        if feature_id and feature_id not in feature_ids:
            feature_ids.append(feature_id)
    unknown = [feature_id for feature_id in feature_ids if feature_id not in FEATURE_REQUIREMENTS]
    if unknown:
        raise ValueError("unknown requested feature(s): " + ", ".join(sorted(unknown)))

    results = {
        feature_id: _evaluate_feature(
            FEATURE_REQUIREMENTS[feature_id], packet, datasets, as_of_date
        )
        for feature_id in feature_ids
    }
    unsupported = [
        feature_id
        for feature_id, result in results.items()
        if result["status"] == STATUS_NOT_SUPPORTED
    ]
    measurements = [
        feature_id
        for feature_id, result in results.items()
        if result["status"] == STATUS_SUPPORTED_MEASUREMENT
    ]
    true_flow = [
        feature_id
        for feature_id, result in results.items()
        if result["measures_order_flow"] is True
    ]
    proxies = [
        feature_id
        for feature_id, result in results.items()
        if result["status"] == STATUS_SUPPORTED_PROXY
    ]
    declared = bool(feature_ids)
    attestation_missing, attestation_summary = _attestation_missing(
        packet, as_of_date, microstructure_data=bool(measurements)
    )
    gate_passed = declared and not unsupported and not attestation_missing
    if not declared:
        gate_reason = "no research features were declared, so provenance cannot be evaluated"
    elif unsupported:
        gate_reason = "feature evidence is incomplete: " + ", ".join(unsupported)
    elif attestation_missing:
        gate_reason = "provenance verification receipt is incomplete: " + "; ".join(
            attestation_missing
        )
    else:
        gate_reason = "passed"

    if unsupported and true_flow:
        headline = "PARTIAL MICROSTRUCTURE EVIDENCE — REQUEST NOT READY"
    elif unsupported and (proxies or measurements):
        headline = "PARTIAL EVIDENCE — TRUE ORDER-FLOW REQUEST NOT READY"
    elif true_flow:
        headline = "DECLARED MICROSTRUCTURE EVIDENCE AVAILABLE"
    elif measurements:
        headline = "MICROSTRUCTURE EVIDENCE AVAILABLE — TRUE ORDER FLOW NOT MEASURED"
    elif proxies:
        headline = "BAR PROXIES ONLY — TRUE ORDER FLOW NOT MEASURED"
    else:
        headline = "ORDER-FLOW / ICT EVIDENCE NOT READY"

    blocked_claims = [
        FEATURE_REQUIREMENTS[feature_id].limitations[0]
        for feature_id in feature_ids
        if FEATURE_REQUIREMENTS[feature_id].limitations
    ]
    if not true_flow:
        blocked_claims.insert(
            0,
            "The declared evidence does not support a true order-flow measurement claim.",
        )
    next_actions: List[str] = []
    for feature_id in unsupported:
        missing = results[feature_id]["missing_requirements"]
        next_actions.append(
            f"{feature_id}: supply or document " + "; ".join(missing[:6])
        )
    if proxies and not true_flow:
        next_actions.append(
            "Keep OHLCV-derived outputs labeled as proxies or candidates; do not rename them order flow."
        )

    dataset_summaries = [
        _safe_dataset_summary(dataset, as_of_date) for dataset in datasets
    ]
    gate = {
        "key": "order_flow_feature_provenance",
        "passed": gate_passed,
        "phase": "research",
        "observed": {
            "requested_features": feature_ids,
            "supported_proxy_features": proxies,
            "supported_measurement_features": measurements,
            "supported_true_order_flow_features": true_flow,
            "unsupported_features": unsupported,
            "true_order_flow_measured": bool(true_flow),
            "provenance_attestation": attestation_summary,
        },
        "required": (
            "every declared feature must satisfy its immutable data, field, time, session, "
            "definition, alignment, classification, and depth requirements, with a current "
            "verification receipt that recomputes hashes and validates schema/timestamps"
        ),
        "reason": gate_reason,
        "scope": "feature_data_provenance_only",
        "authorizes_trading": False,
    }
    return {
        "schema_version": "thesisforge_order_flow_capability_v1",
        "evaluated_as_of": as_of_date.isoformat(),
        "status": "PASS" if gate_passed else "FAIL",
        "headline": headline,
        "requested_features": feature_ids,
        "dataset_count": len(datasets),
        "datasets": dataset_summaries,
        "provenance_attestation": attestation_summary,
        "verification_scope": (
            "declared metadata plus caller-supplied verification receipt; this pure audit does "
            "not read raw datasets or contact providers"
        ),
        "features": results,
        "true_order_flow_measured": bool(true_flow),
        "proxy_features_supported": proxies,
        "measured_features_supported": measurements,
        "true_order_flow_features_supported": true_flow,
        "unsupported_features": unsupported,
        "blocked_claims": list(dict.fromkeys(blocked_claims)),
        "next_actions": next_actions,
        "reliability_gate": gate,
        "forge": {
            "headline": headline,
            "safe_claims": [
                results[key]["claim_scope"] for key in proxies + measurements
            ],
            "blocked_claims": list(dict.fromkeys(blocked_claims)),
            "next_actions": next_actions,
        },
        "research_only": True,
        "provider_calls_performed": 0,
        "broker_calls_performed": 0,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
    }


def merge_feature_gate(
    reliability_result: Mapping[str, Any], capability_audit: Mapping[str, Any]
) -> Dict[str, Any]:
    """Append the capability gate to a reliability result, failing closed.

    This adapter never upgrades a reliability status.  A failed feature gate
    forces ``NOT_READY``; a passed gate preserves the broader gate's existing
    status.  Authorization fields are always forced to their research-only
    values.
    """
    if not isinstance(reliability_result, Mapping):
        raise TypeError("reliability_result must be a mapping")
    if not isinstance(capability_audit, Mapping):
        raise TypeError("capability_audit must be a mapping")
    gate = _mapping(capability_audit.get("reliability_gate"))
    if gate.get("key") != "order_flow_feature_provenance" or gate.get("passed") not in {
        True,
        False,
    }:
        raise ValueError("capability_audit has no valid reliability gate")

    merged = copy.deepcopy(dict(reliability_result))
    gates = dict(_mapping(merged.get("gates")))
    gates["order_flow_feature_provenance"] = copy.deepcopy(dict(gate))
    merged["gates"] = gates
    merged["passed_gate_count"] = sum(row.get("passed") is True for row in gates.values())
    merged["total_gate_count"] = len(gates)
    merged["failed_gates"] = [
        key for key, row in gates.items() if row.get("passed") is not True
    ]
    if gate.get("passed") is not True:
        merged["status"] = "NOT_READY"
        reasons = list(merged.get("reasons") or [])
        if gate.get("reason") not in reasons:
            reasons.insert(0, str(gate.get("reason")))
        merged["reasons"] = reasons
    normalised = dict(_mapping(merged.get("normalised_evidence")))
    normalised["order_flow_capability"] = {
        "schema_version": capability_audit.get("schema_version"),
        "evaluated_as_of": capability_audit.get("evaluated_as_of"),
        "headline": capability_audit.get("headline"),
        "true_order_flow_measured": capability_audit.get("true_order_flow_measured") is True,
        "requested_features": list(capability_audit.get("requested_features") or []),
        "unsupported_features": list(capability_audit.get("unsupported_features") or []),
    }
    merged["normalised_evidence"] = normalised
    merged.update(
        {
            "requires_human_approval": True,
            "human_approval_recorded": False,
            "evaluation_account_authorized": False,
            "live_trading_authorized": False,
            "research_only": True,
            "certainty_possible": False,
        }
    )
    return merged


__all__ = [
    "EVIDENCE_BAR_PROXY",
    "EVIDENCE_DEPTH",
    "EVIDENCE_ORDER_EVENT",
    "EVIDENCE_TRADE",
    "EVIDENCE_TRADE_QUOTE",
    "FEATURE_REQUIREMENTS",
    "FeatureRequirement",
    "STATUS_NOT_SUPPORTED",
    "STATUS_SUPPORTED_MEASUREMENT",
    "STATUS_SUPPORTED_PROXY",
    "audit_order_flow_capability",
    "current_implementation_audit",
    "feature_requirements_catalog",
    "merge_feature_gate",
]
