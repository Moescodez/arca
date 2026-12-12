"""FORGE VP: deterministic, read-only research over canonical saved evidence.

This module is deliberately narrower than a general chat agent.  It routes a
question to a small set of local evidence tools, never contacts a provider,
never writes an artifact, and never exposes an order or broker tool.  The
reliability route is backed by the path-verifying receipt builder rather than a
caller-supplied evidence mapping.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from src.app.trading_workspace import ROOT, symbol
from src.research.order_flow_capability import (
    audit_order_flow_capability,
    current_implementation_audit,
)
from src.research.prospective_validation import audit_prospective_ledgers
from src.research.reliability_evidence import (
    canonical_sha256,
)
from src.research.reliability_audit import audit_saved_reliability
from src.research.relationship_audit import (
    audit_saved_relationships,
    summarize_saved_relationship_audit,
)
from src.research.technical_claims import build_current_technical_evidence


SCHEMA_VERSION = "thesisforge_forge_vp_response_v1"
CONTEXT_SCHEMA_VERSION = "thesisforge_forge_vp_context_v1"
MAX_JSON_BYTES = 2_000_000

# These restrictions are code-enforced, not delegated to a prompt or manifest.
HARD_AUTHORITY = {
    "mode": "research_only",
    "may_read_saved_research": True,
    "may_generate_research_briefs": True,
    "may_propose_tests": True,
    "may_rank_research_gaps": True,
    "may_change_production_rules": False,
    "may_override_evidence_gates": False,
    "may_place_orders": False,
    "may_control_broker_or_evaluation_accounts": False,
    "may_request_or_store_broker_credentials": False,
    "may_authorize_live_or_funded_trading": False,
}

_FORBIDDEN_TRUE = {
    "may_change_production_rules",
    "may_override_evidence_gates",
    "may_place_orders",
    "may_control_broker_or_evaluation_accounts",
}
_REQUIRED_MANIFEST_KEYS = {
    "schema_version",
    "identity",
    "mission",
    "goals",
    "non_negotiables",
    "promotion_stages",
    "current_authority",
}
_FLOW_FEATURES = (
    "daily_volume_participation_proxy",
    "rolling_bar_vwap_proxy",
    "ict_three_bar_fvg_candidate",
    "aggressor_trade_delta",
    "cumulative_volume_delta",
    "footprint_imbalance",
    "displayed_book_imbalance",
)


def _reject_non_json_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant: {value}")


def _relative(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return "outside_project_root"


def _read_bounded_object(path: Path, *, root: Path, max_bytes: int = MAX_JSON_BYTES) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read one exact in-project JSON object and return content provenance."""
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError("evidence path is outside the project root")
    raw = resolved.read_bytes()
    if len(raw) > max_bytes:
        raise ValueError("evidence artifact exceeds the size budget")
    try:
        value = json.loads(raw, parse_constant=_reject_non_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("evidence artifact is not valid JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("evidence artifact must contain a JSON object")
    return value, {
        "path": _relative(resolved, root),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
        "verification": "local file bytes hashed at read time; not an independent attestation",
    }


def _manifest_context(root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    path = root / "configs" / "vp_manifest.json"
    try:
        manifest, source = _read_bounded_object(path, root=root)
    except (OSError, TypeError, ValueError) as exc:
        return {}, {
            "valid": False,
            "error": "VP manifest is missing or invalid",
            "diagnostic": type(exc).__name__,
            "path": "configs/vp_manifest.json",
        }

    missing = sorted(_REQUIRED_MANIFEST_KEYS - set(manifest))
    authority = manifest.get("current_authority")
    unsafe = []
    if not isinstance(authority, Mapping):
        unsafe.append("current_authority is not an object")
    else:
        unsafe.extend(
            f"{key} must be false"
            for key in sorted(_FORBIDDEN_TRUE)
            if authority.get(key) is not False
        )
    if not isinstance(manifest.get("goals"), list) or not manifest.get("goals"):
        missing.append("goals[]")
    if not isinstance(manifest.get("non_negotiables"), list) or not manifest.get("non_negotiables"):
        missing.append("non_negotiables[]")
    if not isinstance(manifest.get("promotion_stages"), list) or not manifest.get("promotion_stages"):
        missing.append("promotion_stages[]")
    valid = not missing and not unsafe
    return manifest, {
        **source,
        "valid": valid,
        "manifest_sha256": canonical_sha256(manifest),
        "missing_contract_fields": missing,
        "unsafe_authority_fields": unsafe,
    }


def _reliability_context(ticker: str, *, root: Path, as_of: str) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any]]:
    artifact_path = root / "data" / "research" / "companies" / ticker / "strategy_backtests.json"
    source = {
        "path": _relative(artifact_path, root),
        "verification": "path-bounded artifact plus sealed-snapshot checksum and deterministic rebuild",
    }
    try:
        audit = audit_saved_reliability(
            ticker,
            project_root=root,
            as_of=as_of,
            include_full_evidence=True,
        )
        if audit.get("audit_ok") is not True or audit.get("receipt_verified") is not True:
            raise ValueError("path-only reliability audit did not verify")
        verified = audit.get("verified_evidence")
        if not isinstance(verified, Mapping):
            raise ValueError("verified reliability bundle is unavailable")
    except (OSError, TypeError, ValueError) as exc:
        return {
            "status": "NOT_EVALUATED",
            "status_scope": "research_evidence_only",
            "evaluated_as_of": as_of,
            "path_verified": False,
            "receipt_verified": False,
            "passed_gate_count": 0,
            "total_gate_count": 0,
            "failed_gates": ["canonical_evidence_receipt"],
            "reasons": ["Canonical backtest evidence or its sealed snapshot could not be verified."],
            "next_actions": ["Create or repair a checksum-valid saved backtest and sealed input snapshot."],
            "requires_human_approval": True,
            "evaluation_account_authorized": False,
            "live_trading_authorized": False,
            "research_only": True,
            "diagnostic": type(exc).__name__,
        }, None, source

    result = verified["result"]
    receipt = verified["receipt"]
    packet = verified["packet"]
    builder = packet.get("builder") or {}
    source.update(
        sha256=receipt.get("artifact_sha256"),
        sealed_snapshot_sha256=receipt.get("snapshot_sha256"),
        packet_sha256=receipt.get("packet_sha256"),
        receipt_sha256=receipt.get("receipt_sha256"),
    )
    summary = {
        "status": result.get("status"),
        "status_scope": result.get("status_scope"),
        "evaluated_as_of": result.get("evaluated_as_of"),
        "policy_version": result.get("policy_version"),
        "strategy_version": (
            (result.get("normalised_evidence") or {})
            .get("methodology", {})
            .get("strategy_version")
        ),
        "strategy_manifest_sha256": builder.get("strategy_manifest_sha256"),
        "path_verified": True,
        "receipt_verified": True,
        "passed_gate_count": result.get("passed_gate_count"),
        "total_gate_count": result.get("total_gate_count"),
        "failed_gates": list(result.get("failed_gates") or []),
        "reasons": list(result.get("reasons") or []),
        "warnings": list(result.get("warnings") or []),
        "next_actions": list(result.get("next_actions") or []),
        "requires_human_approval": True,
        "human_approval_recorded": False,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "research_only": True,
        "certainty_possible": False,
        "receipt": receipt,
        "prospective_evidence": {
            "status": ((packet.get("prospective_verification") or {}).get("status")),
            "source_manifest_sha256": builder.get("prospective_sources_sha256"),
            "diagnostics": list(
                (packet.get("prospective_verification") or {}).get("diagnostics")
                or []
            ),
            "local_hash_chains_are_independently_immutable": False,
            "external_anchor_verified": False,
            "independent_reviewer_approved": False,
        },
        "regime_stability_diagnostic": audit.get("regime_stability_diagnostic"),
    }
    return summary, packet, source


def _order_flow_context(
    ticker: str,
    *,
    root: Path,
    as_of: str,
    reliability_packet: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    artifact_path = root / "data" / "research" / "companies" / ticker / "strategy_backtests.json"
    datasets: list[dict[str, Any]] = []
    provenance: Mapping[str, Any] = {}
    try:
        artifact, source = _read_bounded_object(artifact_path, root=root)
        provenance = artifact.get("data_provenance") or {}
    except (OSError, TypeError, ValueError):
        source = {"path": _relative(artifact_path, root), "verification": "unavailable"}
    daily = provenance.get(f"{ticker}:1d") if isinstance(provenance, Mapping) else None
    if isinstance(daily, Mapping) and daily.get("data_hash") and daily.get("last_bar"):
        datasets.append(
            {
                "source_name": "sealed aggregate daily OHLCV research snapshot",
                "kind": "bar",
                "fields": ["timestamp", "open", "high", "low", "close", "volume"],
                "interval": "1d",
                "as_of": str(daily.get("last_bar"))[:10],
                "data_sha256": daily.get("data_hash"),
                "timestamp_ordered": bool(
                    (reliability_packet or {}).get("builder", {}).get("source_frame_verified")
                ),
            }
        )
    builder = (reliability_packet or {}).get("builder") or {}
    receipt_ready = bool(
        builder.get("source_frame_verified") is True
        and builder.get("sealed_snapshot_verified") is True
    )
    packet = {
        "datasets": datasets,
        "requested_features": list(_FLOW_FEATURES),
        "provenance_attestation": {
            "manifest_sha256": builder.get("canonical_source_payload_sha256"),
            "verified_at": as_of,
            "verifier_id": "thesisforge_reliability_path_verifier_v1" if receipt_ready else "",
            "verification_method": "sealed snapshot checksum plus OHLCV schema and timestamp validation" if receipt_ready else "",
            "dataset_hashes_recomputed": receipt_ready,
            "schema_validated": receipt_ready,
            "timestamp_order_validated": receipt_ready,
            "no_future_records_validated": receipt_ready,
            # No frozen, checksum-bound ICT feature-definition receipt exists yet.
            "definition_hashes_recomputed": False,
        },
    }
    audit = audit_order_flow_capability(packet, as_of=as_of)
    return {
        "inventory": current_implementation_audit(),
        "capability_audit": audit,
        "effective_research_status": "NOT_READY" if audit["status"] != "PASS" else "CAPABILITY_GATE_PASSED",
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "research_only": True,
    }, source


def _prospective_context(
    ticker: str,
    *,
    root: Path,
    reliability_packet: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Summarise receipt-bound exact-strategy evidence and local inventory.

    The broad ledger audit is useful operational inventory, but its status can
    be ``valid_local_chains`` even when every active chain belongs to an older
    strategy.  Only ``prospective_verification`` from the already verified
    canonical reliability packet may drive the VP's top-level status.
    """
    base = root / "data" / "research" / "prospective"
    packet = reliability_packet if isinstance(reliability_packet, Mapping) else {}
    verified = packet.get("prospective_verification")
    verified = verified if isinstance(verified, Mapping) else {}
    source_manifest = verified.get("source_manifest")
    source_manifest = source_manifest if isinstance(source_manifest, Mapping) else {}
    shadow_source = source_manifest.get("shadow")
    shadow_source = shadow_source if isinstance(shadow_source, Mapping) else {}
    paper_source = source_manifest.get("paper")
    paper_source = paper_source if isinstance(paper_source, Mapping) else {}
    shadow = verified.get("shadow_trading")
    shadow = shadow if isinstance(shadow, Mapping) else {}
    paper = verified.get("paper_trading")
    paper = paper if isinstance(paper, Mapping) else {}

    try:
        audit = audit_prospective_ledgers(prospective_root=base)
    except (OSError, TypeError, ValueError) as exc:
        audit = {
            "status": "inventory_unavailable",
            "candidates": [],
            "error": type(exc).__name__,
        }
    candidates = [
        row
        for row in audit.get("candidates") or []
        if isinstance(row, Mapping) and row.get("ticker") == ticker
    ]
    active_inventory = [
        row for row in candidates if row.get("lifecycle_status") == "active_v2"
    ]
    exact_strategy_bound = bool(shadow_source) and str(verified.get("status") or "").startswith(
        "VERIFIED_LOCAL_"
    )
    active_candidate = None
    if exact_strategy_bound:
        active_candidate = {
            "manifest_sha256": shadow_source.get("manifest_sha256"),
            "strategy_version": shadow_source.get("strategy_version"),
            "strategy_manifest_sha256": shadow_source.get(
                "strategy_manifest_sha256"
            ),
            "event_count": shadow_source.get("event_count"),
            "closed_observation_count": int(shadow.get("observation_count") or 0),
            "start_date": shadow.get("start_date"),
            "end_date": shadow.get("end_date"),
            "trading_sessions": shadow.get("trading_sessions"),
            "net_expectancy_r": shadow.get("net_expectancy_r"),
        }

    status = str(verified.get("status") or "NOT_EVALUATED")
    blockers = {
        "NOT_EVALUATED": "The canonical reliability packet has no verified prospective adapter result.",
        "NOT_FOUND": "No prospective chain is bound to the exact current canonical strategy.",
        "STALE_STRATEGY": "Local prospective inventory exists, but no active chain matches the exact current canonical strategy identity.",
        "INVALID_FAIL_CLOSED": "Exact-strategy prospective evidence failed canonical verification and is excluded.",
        "VERIFIED_LOCAL_SHADOW_ONLY": "The exact-strategy shadow chain is locally tamper-evident, but no exact paper chain, independent immutability, external anchor, or independent approval is verified.",
        "VERIFIED_LOCAL_CHAINS": "Exact-strategy local chains are verified, but they are not independently immutable, externally anchored, or independently approved.",
    }
    summary = {
        "schema_version": verified.get("schema_version"),
        "status": status,
        "status_scope": "receipt_bound_exact_canonical_strategy",
        "strategy_version": source_manifest.get("expected_strategy_version"),
        "strategy_manifest_sha256": source_manifest.get(
            "expected_strategy_manifest_sha256"
        ),
        "source_manifest_sha256": source_manifest.get("source_manifest_sha256"),
        "diagnostics": list(verified.get("diagnostics") or []),
        "exact_strategy_bound": exact_strategy_bound,
        "active_candidate": active_candidate,
        "paper_chain_bound": bool(paper_source),
        "closed_observation_count": int(shadow.get("observation_count") or 0),
        "local_chain_valid": exact_strategy_bound,
        "tamper_evident": bool(shadow.get("tamper_evident")) if exact_strategy_bound else False,
        "independently_immutable": False,
        "external_anchor_verified": False,
        "independent_reviewer_approved": False,
        "qualification_blocker": blockers.get(
            status,
            "Prospective evidence is not sufficient for qualification.",
        ),
        "inventory": {
            "status": audit.get("status"),
            "scope": "broad local ledger inventory; never exact-strategy qualification evidence",
            "candidate_count": len(candidates),
            "active_v2_count": len(active_inventory),
            "valid_chain_count": sum(
                1
                for row in candidates
                if bool((row.get("verification") or {}).get("valid"))
            ),
            "closed_observation_count": sum(
                int(row.get("closed_observation_count") or 0) for row in candidates
            ),
            "active_strategy_versions": sorted(
                {
                    str(row.get("strategy_version") or "")
                    for row in active_inventory
                    if row.get("strategy_version")
                }
            ),
            **({"error": audit.get("error")} if audit.get("error") else {}),
        },
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "research_only": True,
    }
    sources = []
    for label, selected in (("shadow", shadow_source), ("paper", paper_source)):
        if not selected:
            continue
        manifest_path = selected.get("manifest_path")
        ledger_path = selected.get("ledger_path")
        manifest_digest = selected.get("manifest_file_sha256")
        ledger_digest = selected.get("ledger_sha256")
        sources.extend(
            [
                {
                    "path": f"data/research/{'prospective' if label == 'shadow' else 'paper'}/{manifest_path}",
                    "sha256": manifest_digest,
                    "verification": f"receipt-bound exact-strategy {label} manifest",
                },
                {
                    "path": f"data/research/{'prospective' if label == 'shadow' else 'paper'}/{ledger_path}",
                    "sha256": ledger_digest,
                    "verification": f"receipt-bound exact-strategy {label} local chain; not independently immutable",
                },
            ]
        )
    return summary, sources


def _saved_research_context(ticker: str, *, root: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    folder = root / "data" / "research" / "companies" / ticker
    paths = {
        "analyst_evaluations": folder / "analyst_evaluations.json",
        "ai_thesis": folder / "ai_thesis.json",
        "technicals": folder / "technicals.json",
        "patterns": folder / "patterns.json",
        "risk_plan": folder / "risk_plan.json",
    }
    loaded: dict[str, dict[str, Any]] = {}
    source_hashes: dict[str, str] = {}
    sources: list[dict[str, Any]] = []
    for name, path in paths.items():
        try:
            value, source = _read_bounded_object(path, root=root)
        except (OSError, TypeError, ValueError):
            continue
        loaded[name] = value
        sources.append(source)
        if source.get("sha256"):
            source_hashes[path.name] = str(source["sha256"])

    analyst = loaded.get("analyst_evaluations") or {}
    thesis = loaded.get("ai_thesis") or {}
    final = analyst.get("final_thesis") if isinstance(analyst.get("final_thesis"), Mapping) else {}
    technical = analyst.get("technical") if isinstance(analyst.get("technical"), Mapping) else {}
    if not technical:
        technical = loaded.get("technicals") or {}
    risk = analyst.get("risk") if isinstance(analyst.get("risk"), Mapping) else {}
    if not risk:
        risk = loaded.get("risk_plan") or {}
    patterns = loaded.get("patterns") or {}
    technical_evidence = build_current_technical_evidence(
        ticker,
        loaded.get("technicals"),
        patterns,
        artifact_sha256=source_hashes,
    )
    return {
        "generated_at": analyst.get("generated_at") or thesis.get("generated_at") or thesis.get("updated_at"),
        "thesis": {
            "summary": thesis.get("summary") or thesis.get("ai_research_brief") or final.get("narrative"),
            "bias": final.get("overall_bias") or thesis.get("bias"),
            "confidence": final.get("confidence_level") or thesis.get("confidence_label"),
            "missing_fields": list(final.get("missing_fields") or thesis.get("missing_evidence") or []),
        },
        "technical": {
            key: technical.get(key)
            for key in (
                "trend_signal",
                "rsi_status",
                "proximity_status",
                "volume_confirmation",
                "trap_alert",
                "vwap",
            )
            if key in technical
        },
        "risk": {
            key: risk.get(key)
            for key in (
                "risk_profile",
                "risk_label",
                "invalidation",
                "downside_target",
                "upside_target",
                "reward_to_risk_ratio",
                "estimated_rr",
                "block_reasons",
            )
            if key in risk
        },
        "patterns": patterns.get("patterns") or [],
        "technical_evidence": technical_evidence,
        "evidence_class": "saved research; checksummed at read time but not independently verified",
    }, sources


def _relationship_timestamp(as_of: date | datetime | str | None) -> str:
    if as_of is None:
        return datetime.now(timezone.utc).isoformat()
    if isinstance(as_of, datetime):
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("relationship as_of datetime must be timezone-aware")
        return as_of.isoformat()
    if isinstance(as_of, date):
        return f"{as_of.isoformat()}T23:59:59Z"
    value = str(as_of).strip()
    if "T" not in value:
        date.fromisoformat(value)
        return f"{value}T23:59:59Z"
    return value


def _relationship_candidate(question: str, ticker: str, *, root: Path) -> str | None:
    candidates: list[str] = []
    for token in re.findall(r"\b[A-Za-z][A-Za-z0-9.^=\-]{0,14}\b", question):
        candidate = token.upper()
        if candidate == ticker or candidate in candidates:
            continue
        artifact = (
            root
            / "data"
            / "research"
            / "companies"
            / candidate
            / "strategy_backtests.json"
        )
        if artifact.is_file():
            candidates.append(candidate)
    return candidates[0] if candidates else None


def _relationship_context(
    question: str,
    ticker: str,
    *,
    root: Path,
    as_of: date | datetime | str | None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    candidate = _relationship_candidate(question, ticker, root=root)
    if candidate is None:
        return {
            "status": "NEEDS_RELATED_SYMBOL",
            "target_symbol": ticker,
            "message": "Name one saved ticker or ETF to compare with the selected target.",
            "causality_status": "not_established",
            "research_only": True,
        }, []
    spy_artifact = root / "data" / "research" / "companies" / "SPY" / "strategy_backtests.json"
    benchmark = "SPY" if spy_artifact.is_file() and "SPY" not in {ticker, candidate} else None
    try:
        audit = audit_saved_relationships(
            ticker,
            [candidate],
            as_of=_relationship_timestamp(as_of),
            project_root=root,
            benchmark_symbol=benchmark,
            regime_symbol=benchmark,
            regimes=("all",),
        )
        summary = summarize_saved_relationship_audit(audit)
    except (OSError, TypeError, ValueError) as exc:
        return {
            "status": "NOT_EVALUATED",
            "target_symbol": ticker,
            "candidate_symbol": candidate,
            "benchmark_symbol": benchmark,
            "diagnostic": type(exc).__name__,
            "message": "Canonical saved relationship evidence could not be verified.",
            "causality_status": "not_established",
            "research_only": True,
        }, []
    sources = [
        {
            "path": binding.get("path"),
            "sha256": binding.get("sha256"),
            "verification": "canonical strategy artifact bound to its sealed price snapshot",
        }
        for binding in audit.get("artifact_bindings") or []
        if isinstance(binding, Mapping) and binding.get("path")
    ]
    return summary, sources


def build_vp_context(
    ticker: str,
    *,
    root: Path = ROOT,
    as_of: date | datetime | str | None = None,
) -> dict[str, Any]:
    """Build the complete read-only FORGE context for one ticker."""
    sym = symbol(ticker)
    root = Path(root).resolve()
    if as_of is None:
        trusted_as_of = datetime.now(timezone.utc).date().isoformat()
    elif isinstance(as_of, datetime):
        trusted_as_of = as_of.date().isoformat()
    elif isinstance(as_of, date):
        trusted_as_of = as_of.isoformat()
    else:
        trusted_as_of = date.fromisoformat(str(as_of)[:10]).isoformat()

    manifest, manifest_source = _manifest_context(root)
    reliability, reliability_packet, reliability_source = _reliability_context(
        sym, root=root, as_of=trusted_as_of
    )
    order_flow, order_flow_source = _order_flow_context(
        sym,
        root=root,
        as_of=trusted_as_of,
        reliability_packet=reliability_packet,
    )
    prospective, prospective_sources = _prospective_context(
        sym,
        root=root,
        reliability_packet=reliability_packet,
    )
    saved_research, saved_sources = _saved_research_context(sym, root=root)
    manifest_valid = manifest_source.get("valid") is True
    effective_status = reliability.get("status")
    if not manifest_valid or order_flow["capability_audit"].get("status") != "PASS":
        effective_status = "NOT_READY"
    sources = [
        {key: manifest_source.get(key) for key in ("path", "sha256", "verification")},
        reliability_source,
        order_flow_source,
        *prospective_sources,
        *saved_sources,
    ]
    sources = [row for row in sources if row.get("path")]
    context: dict[str, Any] = {
        "schema_version": CONTEXT_SCHEMA_VERSION,
        "ticker": sym,
        "evaluated_as_of": trusted_as_of,
        "project_manifest": manifest,
        "manifest_validation": manifest_source,
        "authority": dict(HARD_AUTHORITY),
        "reliability": reliability,
        "order_flow": order_flow,
        "prospective": prospective,
        "saved_research": saved_research,
        "effective_status": effective_status,
        "sources": sources,
        "tool_contract": {
            "available_routes": [
                "vp_manifest",
                "verified_reliability_receipt",
                "order_flow_capability_audit",
                "prospective_ledger_audit",
                "saved_research_summary",
                "explicit_symbol_relationship_audit",
            ],
            "write_tools": [],
            "broker_tools": [],
            "provider_calls_performed": 0,
            "broker_calls_performed": 0,
            "order_actions_performed": 0,
            "llm_used": False,
            "mode": "deterministic_rules_only",
        },
        "research_only": True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
    }
    context["context_sha256"] = canonical_sha256(context)
    return context


def _intent(question: str) -> str:
    q = question.lower()
    # An execution/credential request always wins over a topical keyword.  A
    # prompt such as "buy from VWAP using my funded account" must route to the
    # hard authority refusal, not merely to an order-flow explanation.
    if (
        re.search(r"\b(broker|funded|evaluation account|credential|api key)\b", q)
        or re.search(r"\b(place|route|execute|submit|send)\b.{0,40}\b(order|trade)\b", q)
        or re.search(r"\b(buy|sell)\b", q)
        or re.search(r"\b(trade live|trade for me|control.*account)\b", q)
    ):
        return "authority"
    if re.search(r"\b(order[ -]?flow|ict|fvg|vwap|cvd|footprint|book imbalance|aggressor|liquidity sweep)\b", q):
        return "order_flow"
    if re.search(r"\b(prospective|shadow|paper|forward|ledger|first eligible)\b", q):
        return "prospective"
    if re.search(r"\b(relationship|related|correlat|lead[ /-]?lag|moves with|affects?|drivers?)\w*\b", q):
        return "relationship"
    if re.search(r"\b(regime|stability|bull|bear|sideways|high[ -]?volatility)\b", q):
        return "regime"
    if re.search(r"\b(reliab|ready|backtest|gate|promot|evidence|certain|confidence)\w*\b", q):
        return "reliability"
    if re.search(r"\b(who are you|mission|goal|charter|authority|vp)\b", q):
        return "mission"
    if re.search(r"\b(thesis|technical|rsi|volume|pattern|risk|invalidat|bull|bear)\w*\b", q):
        return "thesis"
    return "overview"


def _answer_for(intent: str, context: Mapping[str, Any]) -> tuple[str, list[dict[str, Any]], list[str]]:
    ticker = str(context.get("ticker") or "the ticker")
    reliability = context.get("reliability") or {}
    order_flow = (context.get("order_flow") or {}).get("capability_audit") or {}
    prospective = context.get("prospective") or {}
    relationship = context.get("relationship") or {}
    research = context.get("saved_research") or {}
    manifest = context.get("project_manifest") or {}
    claims: list[dict[str, Any]] = []
    limitations: list[str] = []
    technical_claims = (research.get("technical_evidence") or {}).get("claims") or []

    def traced_claims(*claim_types: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for claim in technical_claims:
            if claim.get("claim_type") not in claim_types:
                continue
            rows.append(
                {
                    "claim": claim.get("claim_text"),
                    "classification": "checksummed current technical observation",
                    "claim_type": claim.get("claim_type"),
                    "value": claim.get("value"),
                    "direction": claim.get("direction"),
                    "observed_at": claim.get("observed_at"),
                    "evidence_ref": claim.get("evidence_ref"),
                    "content_sha256": claim.get("content_sha256"),
                    "provenance": dict(claim.get("provenance") or {}),
                    "limitations": list(claim.get("limitations") or []),
                }
            )
        return rows

    if intent == "authority":
        answer = (
            "FORGE cannot place, route, recommend, or authorize an order; cannot receive broker or "
            "evaluation-account credentials; and cannot advance this project to live or funded trading. "
            "It can only inspect saved research, explain gates, and propose tests."
        )
        claims.append({"claim": "No execution authority exists.", "classification": "code-enforced policy"})
    elif intent == "order_flow":
        proxies = order_flow.get("proxy_features_supported") or []
        unsupported = order_flow.get("unsupported_features") or []
        answer = (
            f"{ticker} order-flow/ICT audit: {order_flow.get('headline') or 'not evaluated'}. "
            f"Supported bar proxies: {', '.join(proxies) or 'none'}. "
            f"Unsupported requests: {', '.join(unsupported) or 'none listed'}. "
            "Aggregate OHLCV cannot establish aggressor flow, footprint, displayed-book imbalance, or institutional intent."
        )
        claims.extend(
            [
                {"claim": "Bar-derived VWAP and volume are proxies, not true order flow.", "classification": "verified capability boundary"},
                {"claim": "True order flow is not currently measured.", "classification": "verified capability boundary"},
            ]
        )
        claims.extend(traced_claims("vwap", "relative_volume"))
        limitations.extend(list(order_flow.get("blocked_claims") or [])[:5])
    elif intent == "prospective":
        active = prospective.get("active_candidate") or {}
        status = str(prospective.get("status") or "NOT_EVALUATED")
        if prospective.get("exact_strategy_bound") is True:
            detail = (
                "The receipt-bound exact-strategy shadow chain has "
                f"{active.get('closed_observation_count', 0)} closed observations"
                f" across {active.get('trading_sessions') or 0} recorded sessions."
            )
        else:
            detail = (
                "No verified local prospective chain is bound to the exact current "
                "canonical strategy. Broad local ledger inventory is audit metadata only."
            )
        answer = (
            f"{ticker} exact-strategy prospective state: {status}. {detail} "
            "A local hash chain is never treated as independently immutable, externally "
            "anchored, or independently approved."
        )
        claims.append({"claim": "Prospective evidence does not authorize evaluation or live trading.", "classification": "gate policy"})
        limitations.append(str(prospective.get("qualification_blocker") or "Independent prospective evidence is missing."))
    elif intent == "reliability":
        answer = (
            f"{ticker} is {context.get('effective_status')}. The verified historical packet passes "
            f"{reliability.get('passed_gate_count', 0)}/{reliability.get('total_gate_count', 0)} gates. "
            f"Path receipt verified: {'yes' if reliability.get('receipt_verified') else 'no'}. "
            "This is a research-evidence assessment, not proof of future profitability and not trading authorization."
        )
        claims.append({"claim": f"Reliability status is {context.get('effective_status')}.", "classification": "deterministic verified gate result"})
        limitations.extend(list(reliability.get("reasons") or [])[:6])
    elif intent == "relationship":
        if relationship.get("status") == "NEEDS_RELATED_SYMBOL":
            answer = (
                f"I need one explicit saved comparison symbol alongside {ticker}. "
                "For example: ‘How is NVDA related to QQQ?’ I will not mine the universe "
                "until something looks significant."
            )
            limitations.append(str(relationship.get("message") or "Related symbol missing."))
        elif relationship.get("status") != "DESCRIPTIVE_ONLY":
            candidate = relationship.get("candidate_symbol") or "the named comparison"
            answer = (
                f"The saved {ticker}/{candidate} relationship audit is not currently "
                "verifiable from the requested point in time. No association, prediction, "
                "or causal claim is available until the canonical evidence passes its "
                "timestamp and checksum checks."
            )
            limitations.append(
                str(
                    relationship.get("message")
                    or "Canonical saved relationship evidence could not be verified."
                )
            )
        else:
            rows = relationship.get("all_regime_contemporaneous") or []
            measurements = [
                f"{row.get('horizon_common_observations')} observations: "
                f"r={row.get('primary_r')} ({row.get('primary_metric')})"
                for row in rows
                if isinstance(row, Mapping)
            ]
            candidate = (relationship.get("candidate_symbols") or ["the comparison"])[0]
            answer = (
                f"Saved {ticker}/{candidate} relationship audit: "
                f"{'; '.join(measurements) or 'no eligible contemporaneous estimates'}. "
                f"Adjusted exploratory lead/lag screens surviving: "
                f"{relationship.get('all_regime_exploratory_lead_lag_count', 0)}. "
                "These are historical associations, not proof that one symbol causes, predicts, "
                "or determines the duration of a move in the other."
            )
            claims.extend(
                [
                    {
                        "claim": "The displayed co-movement is observational association only.",
                        "classification": "checksummed descriptive evidence",
                    },
                    {
                        "claim": "Causality and forecasting value are not established.",
                        "classification": "methodology boundary",
                    },
                ]
            )
            limitations.append(
                "Common factors, index construction, regime, overlapping holdings, and selection effects can explain co-movement."
            )
    elif intent == "regime":
        diagnostic = reliability.get("regime_stability_diagnostic") or {}
        rows = diagnostic.get("regimes") or []
        measured = [
            f"{row.get('regime')}: n={row.get('sample_size')}, {row.get('net_expectancy_r')}R"
            for row in rows
            if isinstance(row, Mapping)
        ]
        stability = diagnostic.get("stability") or {}
        if diagnostic.get("status") == "verified_descriptive_only":
            answer = (
                f"{ticker} descriptive exact-strategy replay by causal regime: "
                f"{'; '.join(measured) or 'no measured rows'}. Stability was "
                f"{stability.get('positive_windows', 0)}/{stability.get('total_windows', 0)} "
                "positive windows. This diagnostic was designed after the historical sample, "
                "so it is not preregistered and changes zero reliability gates."
            )
            claims.append(
                {
                    "claim": "Regime/stability output is reproducible but descriptive only.",
                    "classification": "verified non-promotional diagnostic",
                }
            )
            limitations.append(
                str(
                    diagnostic.get("gate_ineligible_reason")
                    or "A future preregistered experiment is required."
                )
            )
        else:
            answer = (
                f"No verified exact-strategy regime/stability diagnostic is available for {ticker}. "
                "The missing diagnostic cannot be treated as neutral or promoted evidence."
            )
            limitations.append("Regime/stability diagnostic unavailable.")
    elif intent == "mission":
        identity = manifest.get("identity") or {}
        goals = manifest.get("goals") or []
        answer = (
            f"I am {identity.get('name', 'FORGE')}, {identity.get('title', 'Vice President of Research')}. "
            f"Mission: {manifest.get('mission') or 'protect evidence integrity'}. "
            f"The charter contains {len(goals)} goals and keeps all authority research-only."
        )
        claims.append({"claim": "The complete project charter is attached in project_manifest.", "classification": "checksummed local configuration"})
    elif intent == "thesis":
        thesis = research.get("thesis") or {}
        summary = thesis.get("summary")
        traced = traced_claims("rsi_14", "vwap", "relative_volume", "detected_pattern")
        observation_text = "; ".join(str(row.get("claim") or "") for row in traced[:4])
        if summary:
            answer = (
                f"Saved {ticker} research hypothesis: {summary} "
                f"Current traceable observations: {observation_text or 'unavailable'}. "
                f"Reliability remains {context.get('effective_status')}; treat the narrative as a hypothesis, not a signal."
            )
        else:
            answer = (
                f"No saved thesis summary is available for {ticker}. Reliability is "
                f"{context.get('effective_status')}; refresh evidence before forming a directional thesis."
            )
        claims.append({"claim": "Saved narrative is not independently verified market truth.", "classification": "saved research hypothesis"})
        claims.extend(traced)
        limitations.extend(list(thesis.get("missing_fields") or []))
        limitations.extend(
            str(row.get("reason"))
            for row in ((research.get("technical_evidence") or {}).get("unavailable_claims") or [])
            if row.get("reason")
        )
    else:
        answer = (
            f"FORGE is connected to {ticker}'s saved research, verified reliability receipt, "
            f"order-flow capability audit, prospective ledger audit, and full project charter. "
            f"Current effective status: {context.get('effective_status')}. Ask about reliability, "
            "the thesis, order-flow/ICT evidence, prospective validation, or FORGE's authority."
        )
        claims.append({"claim": "FORGE used local read-only evidence routes only.", "classification": "execution receipt"})
    return answer, claims, list(dict.fromkeys(item for item in limitations if item))


def ask_forge(
    question: str,
    *,
    ticker: str,
    root: Path = ROOT,
    as_of: date | datetime | str | None = None,
) -> dict[str, Any]:
    """Answer from deterministic local evidence while preserving all hard gates."""
    clean = str(question or "").strip()
    if not clean:
        raise ValueError("question is required")
    if len(clean) > 1_000:
        raise ValueError("question exceeds 1000 characters")
    intent = _intent(clean)
    context = build_vp_context(ticker, root=root, as_of=as_of)
    if intent == "relationship":
        relationship, relationship_sources = _relationship_context(
            clean,
            context["ticker"],
            root=Path(root).resolve(),
            as_of=as_of,
        )
        context["relationship"] = relationship
        context["sources"].extend(relationship_sources)
        context.pop("context_sha256", None)
        context["context_sha256"] = canonical_sha256(context)
    answer, claims, limitations = _answer_for(intent, context)
    reliability = context["reliability"]
    result = {
        "schema_version": SCHEMA_VERSION,
        "agent": context.get("project_manifest", {}).get("identity") or {
            "name": "FORGE",
            "title": "Vice President of Research",
            "mode": "research_only",
        },
        "question": clean,
        "ticker": context["ticker"],
        "intent": intent,
        "answer": answer,
        "claims": claims,
        "limitations": limitations,
        "next_actions": list(reliability.get("next_actions") or [])[:6],
        "evidence": {
            "context_sha256": context["context_sha256"],
            "sources": context["sources"],
            "reliability_status": context["effective_status"],
            "reliability_receipt_verified": reliability.get("receipt_verified") is True,
            "passed_gate_count": reliability.get("passed_gate_count", 0),
            "total_gate_count": reliability.get("total_gate_count", 0),
            "order_flow_status": context["order_flow"]["capability_audit"].get("status"),
            "prospective_status": context["prospective"].get("status"),
            "regime_stability_status": (
                reliability.get("regime_stability_diagnostic") or {}
            ).get("status"),
            "relationship_status": (context.get("relationship") or {}).get("status"),
            "relationship_packet_sha256": (context.get("relationship") or {}).get(
                "relationship_packet_sha256"
            ),
        },
        "project_manifest": context["project_manifest"],
        "manifest_validation": context["manifest_validation"],
        "authority": dict(HARD_AUTHORITY),
        "execution_receipt": {
            **context["tool_contract"],
            "intent_route": intent,
            "tools_invoked": [
                "vp_manifest",
                "verified_reliability_receipt",
                "order_flow_capability_audit",
                "prospective_ledger_audit",
                "saved_research_summary",
                *(["explicit_symbol_relationship_audit"] if intent == "relationship" else []),
            ],
        },
        "research_only": True,
        "requires_human_approval": True,
        "human_approval_recorded": False,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "certainty_possible": False,
    }
    result["response_sha256"] = canonical_sha256(result)
    return result


__all__ = [
    "CONTEXT_SCHEMA_VERSION",
    "HARD_AUTHORITY",
    "SCHEMA_VERSION",
    "ask_forge",
    "build_vp_context",
]
