"""Operator-facing, fail-closed reliability audit for one saved strategy.

The command adapter in this module deliberately accepts a ticker and a project
root, not a caller-authored evidence mapping.  It delegates all trust decisions
to the path-based verifier, then returns a compact report suitable for CLI and
dashboard consumers.  A normal ``NOT_READY`` result is a successful audit; an
unreadable or tampered evidence chain is an audit error and is also
``NOT_READY``.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
import re
from typing import Any, Dict, Mapping

import pandas as pd

from src.research.reliability_evidence import (
    build_verified_reliability_result,
    verify_reliability_receipt,
)
from src.research.reliability_gate import STATUS_NOT_READY
from src.research.regime_stability_evidence import (
    build_exact_strategy_regime_stability,
)


AUDIT_SCHEMA = "reliability_audit_v1"
PORTFOLIO_AUDIT_SCHEMA = "registered_reliability_audit_v1"
_TICKER = re.compile(r"^[A-Z0-9][A-Z0-9.\-^=]{0,14}$")


def _trusted_as_of(value: Any | None) -> Any:
    """Return an explicit caller date, or the current UTC instant for CLI use."""
    return value if value is not None else datetime.now(timezone.utc)


def _normalise_ticker(value: str) -> str:
    ticker = str(value or "").strip().upper()
    if not _TICKER.fullmatch(ticker):
        raise ValueError("ticker must be 1-15 safe symbol characters")
    return ticker


def _failed_gate_rows(result: Mapping[str, Any]) -> list[Dict[str, Any]]:
    gates = result.get("gates")
    if not isinstance(gates, Mapping):
        return []
    rows: list[Dict[str, Any]] = []
    for key in result.get("failed_gates") or []:
        gate = gates.get(key)
        if not isinstance(gate, Mapping):
            continue
        rows.append(
            {
                "key": str(key),
                "phase": gate.get("phase"),
                "reason": gate.get("reason"),
                "required": gate.get("required"),
                "observed": gate.get("observed"),
            }
        )
    return rows


def _error_report(ticker: str, *, as_of: Any, exc: Exception) -> Dict[str, Any]:
    if isinstance(as_of, datetime):
        evaluated_as_of = as_of.date().isoformat()
    elif isinstance(as_of, date):
        evaluated_as_of = as_of.isoformat()
    else:
        evaluated_as_of = str(as_of)
    return {
        "schema_version": AUDIT_SCHEMA,
        "ticker": ticker,
        "status": STATUS_NOT_READY,
        "status_scope": "research_evidence_only",
        "evaluated_as_of": evaluated_as_of,
        "audit_ok": False,
        "receipt_verified": False,
        "error": {
            "code": "reliability_evidence_unavailable_or_invalid",
            "type": type(exc).__name__,
            "message": str(exc),
        },
        "passed_gate_count": 0,
        "total_gate_count": 0,
        "failed_gate_count": 0,
        "failed_gates": [],
        "missing_evidence": [],
        "next_actions": [
            "Repair or restore the canonical backtest artifact and sealed snapshot, then rerun the audit."
        ],
        "research_only": True,
        "requires_human_approval": True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "certainty_possible": False,
    }


def _regime_stability_summary(evidence: Mapping[str, Any]) -> Dict[str, Any]:
    """Expose a compact descriptive receipt without changing reliability gates."""
    stability = evidence.get("stability")
    if not isinstance(stability, Mapping):
        stability = {}
    regimes = evidence.get("regimes")
    if not isinstance(regimes, Mapping):
        regimes = {}
    bindings = evidence.get("bindings")
    if not isinstance(bindings, Mapping):
        bindings = {}
    integrity = evidence.get("integrity")
    if not isinstance(integrity, Mapping):
        integrity = {}
    return {
        "status": "verified_descriptive_only",
        "classification": evidence.get("classification"),
        "gate_eligible": False,
        "reliability_gate_effect": "none",
        "gate_ineligible_reason": evidence.get("gate_ineligible_reason"),
        "evidence_sha256": evidence.get("evidence_sha256"),
        "strategy_version": bindings.get("strategy_version"),
        "strategy_manifest_sha256": bindings.get("strategy_manifest_sha256"),
        "snapshot_sha256": bindings.get("snapshot_sha256"),
        "policy_sha256": (evidence.get("policy") or {}).get("policy_sha256")
        if isinstance(evidence.get("policy"), Mapping)
        else None,
        "integrity": {
            "exact_saved_strategy_replayed": integrity.get(
                "exact_saved_strategy_replayed"
            ),
            "point_in_time_features_only": integrity.get("point_in_time_features_only"),
            "implementation_hashes_verified": integrity.get(
                "implementation_hashes_verified"
            ),
            "costed_r_from_saved_execution": integrity.get(
                "costed_r_from_saved_execution"
            ),
        },
        "regimes": regimes.get("results", []),
        "stability": {
            key: stability.get(key)
            for key in (
                "score",
                "positive_windows",
                "total_windows",
                "positive_window_ratio",
                "max_degradation_pct",
                "candidate_window_count",
                "cross_boundary_trade_exclusions",
                "window_policy_preregistered",
                "gate_eligible",
            )
        },
    }


def audit_saved_reliability(
    ticker: str,
    *,
    project_root: Path | str | None = None,
    as_of: Any | None = None,
    include_full_evidence: bool = False,
) -> Dict[str, Any]:
    """Verify and summarize one ticker's canonical reliability evidence.

    ``audit_ok`` means the artifact/snapshot/receipt chain verified.  It does
    not mean the strategy passed its gates.  Authority fields remain false even
    if a future research result reaches ``EVAL_READY``; account access still
    requires an independent review and explicit human approval outside this
    command.
    """
    trusted_as_of = _trusted_as_of(as_of)
    try:
        symbol = _normalise_ticker(ticker)
    except ValueError as exc:
        return _error_report(str(ticker or "").strip().upper(), as_of=trusted_as_of, exc=exc)

    root = (
        Path(project_root).expanduser().resolve()
        if project_root is not None
        else Path(__file__).resolve().parents[2]
    )
    artifact = root / "data" / "research" / "companies" / symbol / "strategy_backtests.json"
    snapshot_root = root / "reports" / "backtests" / symbol / "inputs"
    prospective_root = root / "data" / "research" / "prospective"
    paper_root = root / "data" / "research" / "paper"
    try:
        verified = build_verified_reliability_result(
            artifact,
            as_of=trusted_as_of,
            allowed_snapshot_root=snapshot_root,
            prospective_root=prospective_root,
            paper_root=paper_root,
        )
        receipt_verified = verify_reliability_receipt(
            verified,
            strategy_backtest_path=artifact,
            allowed_snapshot_root=snapshot_root,
            prospective_root=prospective_root,
            paper_root=paper_root,
        )
        if not receipt_verified:
            raise ValueError("content-bound reliability receipt did not verify")
    except (OSError, TypeError, ValueError, pd.errors.ParserError) as exc:
        return _error_report(symbol, as_of=trusted_as_of, exc=exc)

    result = verified["result"]
    packet = verified["packet"]
    receipt = verified["receipt"]
    failed = _failed_gate_rows(result)
    try:
        regime_stability = _regime_stability_summary(
            build_exact_strategy_regime_stability(
                artifact,
                as_of=trusted_as_of,
                allowed_snapshot_root=snapshot_root,
                strategy_source_root=root,
            )
        )
    except (OSError, TypeError, ValueError, pd.errors.ParserError) as exc:
        # This diagnostic has a stricter, complete implementation-manifest
        # requirement than the base historical receipt.  Its absence cannot
        # upgrade or invalidate the already verified reliability decision.
        regime_stability = {
            "status": "unavailable",
            "gate_eligible": False,
            "reliability_gate_effect": "none",
            "error": {"type": type(exc).__name__, "message": str(exc)},
        }
    report: Dict[str, Any] = {
        "schema_version": AUDIT_SCHEMA,
        "ticker": symbol,
        "status": result.get("status", STATUS_NOT_READY),
        "status_scope": result.get("status_scope", "research_evidence_only"),
        "evaluated_as_of": result.get("evaluated_as_of"),
        "policy_version": result.get("policy_version"),
        "audit_ok": True,
        "receipt_verified": True,
        "receipt": {
            "receipt_sha256": receipt.get("receipt_sha256"),
            "artifact_sha256": receipt.get("artifact_sha256"),
            "snapshot_sha256": receipt.get("snapshot_sha256"),
            "packet_sha256": receipt.get("packet_sha256"),
            "result_sha256": receipt.get("result_sha256"),
            "policy_sha256": receipt.get("policy_sha256"),
            "prospective_sources_sha256": receipt.get(
                "prospective_sources_sha256"
            ),
            "authentication_scope": receipt.get("authentication_scope"),
        },
        "strategy_version": (
            result.get("normalised_evidence", {})
            .get("methodology", {})
            .get("strategy_version")
        ),
        "passed_gate_count": result.get("passed_gate_count", 0),
        "total_gate_count": result.get("total_gate_count", 0),
        "failed_gate_count": len(failed),
        "failed_gates": failed,
        "missing_evidence": packet.get("missing_evidence", []),
        "prospective_evidence": {
            "status": packet.get("prospective_verification", {}).get("status"),
            "diagnostics": packet.get("prospective_verification", {}).get(
                "diagnostics", []
            ),
            "source_manifest_sha256": packet.get("builder", {}).get(
                "prospective_sources_sha256"
            ),
            "local_hash_chains_are_independently_immutable": False,
            "external_anchor_verified": False,
            "independent_reviewer_approved": False,
        },
        "regime_stability_diagnostic": regime_stability,
        "next_actions": result.get("next_actions", []),
        "research_only": True,
        "requires_human_approval": True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "certainty_possible": False,
        "disclaimer": result.get("disclaimer"),
    }
    if include_full_evidence:
        report["verified_evidence"] = verified
    return report


def audit_registered_reliability(
    *,
    project_root: Path | str | None = None,
    prospective_root: Path | str | None = None,
    as_of: Any | None = None,
) -> Dict[str, Any]:
    """Audit each unique active v2 prospective candidate's sealed history.

    This is a read-only supervisor adapter.  It does not observe a session,
    append to a prospective ledger, or turn a local hash chain into independent
    attestation.
    """
    from src.research.prospective_validation import audit_prospective_ledgers

    root = (
        Path(project_root).expanduser().resolve()
        if project_root is not None
        else Path(__file__).resolve().parents[2]
    )
    ledger_audit = audit_prospective_ledgers(
        prospective_root=(
            Path(prospective_root).expanduser().resolve()
            if prospective_root is not None
            else root / "data" / "research" / "prospective"
        )
    )
    active = [
        row
        for row in ledger_audit.get("candidates") or []
        if isinstance(row, Mapping) and row.get("lifecycle_status") == "active_v2"
    ]
    tickers = sorted(
        {
            str(row.get("ticker") or "").strip().upper()
            for row in active
            if str(row.get("ticker") or "").strip()
        }
    )
    reports = [
        audit_saved_reliability(
            ticker,
            project_root=root,
            as_of=as_of,
            include_full_evidence=False,
        )
        for ticker in tickers
    ]
    verified_count = sum(report.get("receipt_verified") is True for report in reports)
    ready_count = sum(report.get("status") == "EVAL_READY" for report in reports)
    if not reports:
        status = "not_started"
    elif verified_count != len(reports):
        status = "evidence_error"
    elif ready_count != len(reports):
        status = STATUS_NOT_READY
    else:
        status = "EVAL_READY_RESEARCH_EVIDENCE"
    return {
        "schema_version": PORTFOLIO_AUDIT_SCHEMA,
        "status": status,
        "candidate_count": len(reports),
        "verified_receipt_count": verified_count,
        "eval_ready_research_evidence_count": ready_count,
        "tickers": tickers,
        "reports": reports,
        "research_only": True,
        "requires_human_approval": True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
    }


__all__ = [
    "AUDIT_SCHEMA",
    "PORTFOLIO_AUDIT_SCHEMA",
    "audit_registered_reliability",
    "audit_saved_reliability",
]
