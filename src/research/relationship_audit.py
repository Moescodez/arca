"""Path-only adapter for canonical saved relationship evidence.

The low-level relationship engine requires every price snapshot to be bound to
an instrument-specific, checksummed provenance manifest.  This adapter creates
those descriptors only from each ticker's canonical saved
``strategy_backtests.json`` artifact.  It never discovers data, refreshes a
symbol, or treats association as causality or a trading signal.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from src.research.relationship_evidence import build_relationship_evidence
from src.research.reliability_evidence import canonical_sha256


SCHEMA_VERSION = "saved_relationship_audit_v1"
CYCLE_SCHEMA_VERSION = "saved_relationship_cycle_audit_v1"
MAX_ARTIFACT_BYTES = 10_000_000
_SYMBOL = re.compile(r"^[A-Z0-9.^=\-]{1,20}$")
_DEFAULT_CONTEXT_SYMBOLS = ("NVDA", "QQQ", "SMH", "SPY", "AMD")


def _symbol(value: Any) -> str:
    result = str(value or "").strip().upper()
    if not _SYMBOL.fullmatch(result):
        raise ValueError(f"invalid market symbol: {value!r}")
    return result


def _strict_object(raw: bytes, *, label: str) -> dict[str, Any]:
    def reject_constant(value: str) -> None:
        raise ValueError(f"invalid JSON constant: {value}")

    def unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    try:
        value = json.loads(
            raw,
            parse_constant=reject_constant,
            object_pairs_hook=unique_pairs,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{label} is not strict JSON") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must contain a JSON object")
    return value


def _artifact_descriptor(
    symbol: str, *, project_root: Path
) -> tuple[dict[str, Any], dict[str, Any]]:
    path = (
        project_root
        / "data"
        / "research"
        / "companies"
        / symbol
        / "strategy_backtests.json"
    ).resolve()
    if not path.is_relative_to(project_root) or not path.is_file():
        raise ValueError(f"canonical saved backtest is unavailable for {symbol}")
    size = path.stat().st_size
    if size > MAX_ARTIFACT_BYTES:
        raise ValueError(f"canonical saved backtest is oversized for {symbol}")
    with path.open("rb") as stream:
        raw = stream.read(MAX_ARTIFACT_BYTES + 1)
    if len(raw) > MAX_ARTIFACT_BYTES or len(raw) != size:
        raise ValueError(f"canonical saved backtest changed during read for {symbol}")
    artifact = _strict_object(raw, label=f"{symbol} canonical saved backtest")
    snapshot = artifact.get("input_snapshot")
    provenance = artifact.get("data_provenance")
    row = provenance.get(f"{symbol}:1d") if isinstance(provenance, Mapping) else None
    if not isinstance(snapshot, Mapping) or not isinstance(row, Mapping):
        raise ValueError(f"canonical saved backtest lacks {symbol}:1d provenance")
    observed_candidates: list[datetime] = []
    for raw_timestamp in (
        row.get("bar_completeness_checked_at"),
        artifact.get("fetched_at"),
        artifact.get("updated_at"),
    ):
        if raw_timestamp is None or not str(raw_timestamp).strip():
            continue
        try:
            parsed = datetime.fromisoformat(
                str(raw_timestamp).strip().replace("Z", "+00:00")
            )
        except ValueError as exc:
            raise ValueError(
                f"canonical saved backtest has an invalid observation time for {symbol}"
            ) from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(
                f"canonical saved backtest has a naive observation time for {symbol}"
            )
        observed_candidates.append(parsed)
    if not observed_candidates:
        raise ValueError(f"canonical saved backtest lacks observation time for {symbol}")
    observed_at = max(observed_candidates).isoformat()
    descriptor = {
        "path": snapshot.get("path"),
        "sha256": snapshot.get("sha256"),
        "manifest_path": str(path),
        "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "observed_at": observed_at,
    }
    binding = {
        "symbol": symbol,
        "path": path.relative_to(project_root).as_posix(),
        "sha256": descriptor["manifest_sha256"],
        "bytes": len(raw),
        "observed_at": observed_at,
        "snapshot_sha256": snapshot.get("sha256"),
    }
    return descriptor, binding


def summarize_saved_relationship_audit(audit: Mapping[str, Any]) -> dict[str, Any]:
    packet = audit.get("relationship_evidence")
    if not isinstance(packet, Mapping):
        raise ValueError("relationship audit has no evidence packet")
    same_window = [
        row
        for row in packet.get("contemporaneous_associations") or []
        if isinstance(row, Mapping) and row.get("regime") == "all"
    ]
    lead_lag = [
        row
        for row in packet.get("lead_lag_hypotheses") or []
        if isinstance(row, Mapping) and row.get("regime_at_candidate_close") == "all"
    ]
    return {
        "schema_version": "saved_relationship_audit_summary_v1",
        "status": audit.get("status"),
        "target_symbol": packet.get("target_symbol"),
        "candidate_symbols": packet.get("candidate_symbols"),
        "benchmark_symbol": packet.get("benchmark_symbol"),
        "evidence_as_of": packet.get("evidence_as_of"),
        "common_coverage": packet.get("pair_coverage"),
        "all_regime_contemporaneous": [
            {
                key: row.get(key)
                for key in (
                    "related_symbol",
                    "horizon_common_observations",
                    "sample_size",
                    "primary_metric",
                    "primary_r",
                    "adjusted_p_value",
                    "screen_status",
                    "causal_status",
                )
            }
            for row in same_window
        ],
        "all_regime_lead_lag_screen_count": len(lead_lag),
        "all_regime_exploratory_lead_lag_count": sum(
            row.get("screen_status")
            == "exploratory_association_not_predictive_or_causal"
            for row in lead_lag
        ),
        "structural_status": (packet.get("structural_exposures") or {}).get(
            "status"
        ),
        "causality_status": (packet.get("causality_assessment") or {}).get(
            "status"
        ),
        "relationship_packet_sha256": packet.get("packet_sha256"),
        "audit_sha256": audit.get("audit_sha256"),
        "research_only": True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
    }


def audit_saved_relationships(
    target_symbol: str,
    candidate_symbols: Sequence[str],
    *,
    as_of: str,
    project_root: Path | str | None = None,
    benchmark_symbol: str | None = None,
    regime_symbol: str | None = None,
    structural_snapshot: Mapping[str, Any] | None = None,
    horizons: Sequence[int] = (1, 5, 20),
    lags: Sequence[int] = (1, 2, 3),
    regimes: Sequence[str] = ("all", "bull", "bear", "sideways", "high_volatility"),
    min_samples: int = 30,
) -> dict[str, Any]:
    """Audit relationships using only canonical local saved artifacts."""
    root = (
        Path(project_root).expanduser().resolve()
        if project_root is not None
        else Path(__file__).resolve().parents[2]
    )
    target = _symbol(target_symbol)
    candidates = [_symbol(value) for value in candidate_symbols]
    benchmark = _symbol(benchmark_symbol) if benchmark_symbol else None
    regime_reference = _symbol(regime_symbol) if regime_symbol else None
    symbols = {target, *candidates}
    if benchmark:
        symbols.add(benchmark)
    if regime_reference:
        symbols.add(regime_reference)
    descriptors: dict[str, dict[str, Any]] = {}
    bindings: list[dict[str, Any]] = []
    for symbol in sorted(symbols):
        descriptor, binding = _artifact_descriptor(symbol, project_root=root)
        descriptors[symbol] = descriptor
        bindings.append(binding)

    packet = build_relationship_evidence(
        target_symbol=target,
        candidate_symbols=candidates,
        price_snapshots=descriptors,
        allowed_input_root=root,
        as_of=as_of,
        benchmark_symbol=benchmark,
        regime_symbol=regime_reference,
        structural_snapshot=structural_snapshot,
        horizons=horizons,
        lags=lags,
        regimes=regimes,
        min_samples=min_samples,
    )
    audit: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": "DESCRIPTIVE_ONLY",
        "classification": "observational_association_not_causality_or_prediction",
        "artifact_bindings": bindings,
        "relationship_evidence": packet,
        "research_only": True,
        "promotion_effect": "none",
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
    }
    audit["audit_sha256"] = canonical_sha256(audit)
    return audit


def audit_relationship_cycle(
    target_symbols: Sequence[str],
    *,
    as_of: str,
    project_root: Path | str | None = None,
    max_targets: int = 3,
) -> dict[str, Any]:
    """Run a bounded, path-only relationship audit for maintenance telemetry.

    The cycle deliberately audits at most three targets and one contextual
    candidate per target.  It reads only canonical, checksummed local snapshots;
    it performs no discovery, provider request, prediction, or trading action.
    A relationship result remains descriptive even when every audit succeeds.
    """
    if isinstance(max_targets, bool) or not isinstance(max_targets, int):
        raise ValueError("max_targets must be an integer")
    if not 1 <= max_targets <= 3:
        raise ValueError("max_targets must be between 1 and 3")
    root = (
        Path(project_root).expanduser().resolve()
        if project_root is not None
        else Path(__file__).resolve().parents[2]
    )
    requested: list[str] = []
    rejected: list[dict[str, str]] = []
    for raw in target_symbols:
        try:
            symbol = _symbol(raw)
        except ValueError as exc:
            rejected.append(
                {
                    "target_symbol": str(raw),
                    "status": "error",
                    "error_type": type(exc).__name__,
                }
            )
            continue
        if symbol not in requested:
            requested.append(symbol)

    selected = requested[:max_targets]
    rows: list[dict[str, Any]] = list(rejected)
    for target in selected:
        benchmark = next(
            (
                symbol
                for symbol in ("SPY", "QQQ")
                if symbol != target
                and (
                    root
                    / "data"
                    / "research"
                    / "companies"
                    / symbol
                    / "strategy_backtests.json"
                ).is_file()
            ),
            None,
        )
        candidate = next(
            (
                symbol
                for symbol in _DEFAULT_CONTEXT_SYMBOLS
                if symbol not in {target, benchmark}
                and (
                    root
                    / "data"
                    / "research"
                    / "companies"
                    / symbol
                    / "strategy_backtests.json"
                ).is_file()
            ),
            None,
        )
        if benchmark is None or candidate is None:
            rows.append(
                {
                    "target_symbol": target,
                    "status": "error",
                    "error_type": "MissingCanonicalContext",
                }
            )
            continue
        try:
            audit = audit_saved_relationships(
                target,
                [candidate],
                benchmark_symbol=benchmark,
                regime_symbol=benchmark,
                as_of=as_of,
                project_root=root,
            )
            summary = summarize_saved_relationship_audit(audit)
            rows.append(
                {
                    "target_symbol": target,
                    "candidate_symbols": [candidate],
                    "benchmark_symbol": benchmark,
                    "status": summary["status"],
                    "causality_status": summary["causality_status"],
                    "evidence_as_of": summary["evidence_as_of"],
                    "audit_sha256": summary["audit_sha256"],
                }
            )
        except (OSError, TypeError, ValueError) as exc:
            rows.append(
                {
                    "target_symbol": target,
                    "candidate_symbols": [candidate],
                    "benchmark_symbol": benchmark,
                    "status": "error",
                    "error_type": type(exc).__name__,
                }
            )

    completed = sum(row.get("status") == "DESCRIPTIVE_ONLY" for row in rows)
    attempted = len(selected) + len(rejected)
    status = (
        "not_started"
        if attempted == 0
        else "DESCRIPTIVE_ONLY"
        if completed == attempted
        else "needs_review"
    )
    return {
        "schema_version": CYCLE_SCHEMA_VERSION,
        "status": status,
        "requested_target_count": len(requested) + len(rejected),
        "target_count": attempted,
        "completed_target_count": completed,
        "excluded_target_count": max(len(requested) - len(selected), 0),
        "rows": rows,
        "classification": "observational_association_not_causality_or_prediction",
        "provider_calls": 0,
        "orders_placed": 0,
        "research_only": True,
        "promotion_effect": "none",
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
    }


__all__ = [
    "SCHEMA_VERSION",
    "CYCLE_SCHEMA_VERSION",
    "audit_relationship_cycle",
    "audit_saved_relationships",
    "summarize_saved_relationship_audit",
]
