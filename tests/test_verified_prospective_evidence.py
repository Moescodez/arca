"""Fail-closed tests for path-verified prospective reliability evidence."""

from __future__ import annotations

import copy
import base64
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from src.backtest.execution import METHOD_VERSION, data_fingerprint
from src.research.external_anchor import ANCHOR_SCHEMA
from src.research.paper_runtime import register_paper_runtime
from src.research.prospective_validation import (
    _is_market_session,
    _normalise_event,
    _session_close,
    register_shadow_candidate,
)
from src.research.reliability_evidence import (
    build_reliability_evidence,
    build_verified_reliability_result,
    canonical_sha256,
    verify_reliability_receipt,
)
from src.research.reviewer_attestation import (
    ATTESTATION_SCHEMA,
    canonical_payload_bytes,
)
import src.research.verified_prospective_evidence as prospective_adapter
from src.research.verified_prospective_evidence import (
    load_verified_prospective_evidence,
)


AS_OF = "2026-10-21"
REGISTERED_AT = "2026-10-20T18:00:00+00:00"
SIGNED_AS_OF = "2027-03-01"
PAPER_REGISTERED_AT = "2027-02-01T20:00:00+00:00"
PAPER_POLICY = Path(__file__).resolve().parents[1] / "configs" / "paper_research_policy.json"


def _frame() -> pd.DataFrame:
    index = pd.date_range(end="2026-10-19", periods=120, freq="B", tz="UTC")
    base = pd.Series(range(len(index)), dtype=float).to_numpy() / 10.0 + 100.0
    frame = pd.DataFrame(
        {
            "Open": base,
            "High": base + 1.0,
            "Low": base - 1.0,
            "Close": base + 0.25,
            "Volume": [1_000_000 + position for position in range(len(index))],
        },
        index=index,
    )
    frame.index.name = "Date"
    return frame


def _write_backtest_tree(tmp_path: Path) -> tuple[Path, Path, Path, dict]:
    """Create one canonical, implementation-bound backtest in an isolated root."""
    root = tmp_path / "project"
    ticker_dir = root / "data" / "research" / "companies" / "TEST"
    # Prospective registration accepts only the canonical sealed-backtest input
    # tree; the reliability verifier is given this same bounded directory.
    input_root = root / "reports" / "backtests" / "TEST" / "inputs"
    input_root.mkdir(parents=True)
    ticker_dir.mkdir(parents=True)

    frame = _frame()
    snapshot = input_root / "bars.csv"
    snapshot_bytes = frame.to_csv(float_format="%.17g").encode("utf-8")
    snapshot.write_bytes(snapshot_bytes)

    implementation_hashes: dict[str, str] = {}
    for relative, body in (
        ("src/backtest/pattern_backtester.py", "# frozen pattern engine\n"),
        ("src/backtest/execution.py", "# frozen execution contract\n"),
    ):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        implementation_hashes[relative] = hashlib.sha256(path.read_bytes()).hexdigest()

    def window(start: int, end: int, sample_size: int, expectancy: float) -> dict:
        return {
            "start": frame.index[start].isoformat(),
            "end": frame.index[end].isoformat(),
            "sample_size": sample_size,
            "expectancy_r": expectancy,
            "expectancy_ci95": [expectancy - 0.04, expectancy + 0.04],
            "closed_trade_drawdown_pct": -8.0,
        }

    source = {
        "ticker": "TEST",
        "asset_scope": "underlying_stock_etf_only",
        "methodology_version": METHOD_VERSION,
        "validation_status": "needs_more_evidence",
        "sample_size": 195,
        "max_drawdown": -12.5,
        "input_snapshot": {
            "path": str(snapshot),
            "sha256": hashlib.sha256(snapshot_bytes).hexdigest(),
            "index_timezone": "UTC",
            "data_hash_scheme": "canonical_v1",
        },
        "validation": {
            "methodology_version": METHOD_VERSION,
            "promotion_eligible": True,
            "checks": {
                "next_open_entry": True,
                "nonoverlapping_positions": True,
                "short_costs_complete": False,
            },
            "windows": {
                "development": window(0, 29, 90, 0.20),
                "validation": window(35, 64, 60, 0.16),
                "holdout": window(70, 119, 45, 0.12),
            },
            "purge_bars": 5,
            "cost_sensitivity": [
                {"cost_bps_per_side": 0.0, "expectancy_r": 0.18},
                {"cost_bps_per_side": 10.0, "expectancy_r": 0.15},
                {"cost_bps_per_side": 30.0, "expectancy_r": 0.08},
            ],
            "data_hash": data_fingerprint(frame),
            "implementation_hashes": implementation_hashes,
            "implementation_hashes_complete": True,
            "configuration": {
                "tickers": ["TEST"],
                "timeframes": ["1d"],
                "period": "1y",
                "lookback_bars": 30,
                "max_hold_bars": 5,
                "entry_rule": "next_open",
                "cost_bps_per_side": 10.0,
                "allow_overlapping_trades": False,
            },
        },
    }
    artifact = ticker_dir / "strategy_backtests.json"
    artifact.write_text(json.dumps(source, indent=2), encoding="utf-8")
    return root, artifact, input_root, source


def _register_shadow(
    root: Path,
    artifact: Path,
    prospective_root: Path,
) -> dict:
    return register_shadow_candidate(
        "TEST",
        artifact,
        selection_reason=(
            "Freeze the exact TEST strategy for path-verifier integration testing."
        ),
        root=root,
        prospective_root=prospective_root,
        _testing_registration_now=REGISTERED_AT,
    )


def _add_qualified_shadow_evidence(registered: dict, count: int = 50) -> None:
    manifest = registered["manifest"]
    ledger = Path(registered["ledger_path"])
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    previous = rows[-1]["event_sha256"]
    next_day = date(2026, 10, 21)
    completed = 0
    while completed < count:
        if not _is_market_session(next_day):
            next_day += timedelta(days=1)
            continue
        trade_id = f"shadow-{completed + 1}"
        stamp = _session_close(next_day).replace(microsecond=0).isoformat()
        decision = _normalise_event(
            {
                "event_id": f"decision:{trade_id}",
                "event_type": "decision",
                "ticker": "TEST",
                "observed_at": stamp,
                "session_date": next_day.isoformat(),
                "trade_id": trade_id,
                "direction": "long",
                "entry_assumption": 100.0,
                "invalidation": 95.0,
                "target": 110.0,
            },
            manifest,
            stamp,
        )
        entry = _normalise_event(
            {
                "event_id": f"entry:{trade_id}",
                "event_type": "entry",
                "ticker": "TEST",
                "observed_at": stamp,
                "trade_id": trade_id,
                "parent_event_id": f"decision:{trade_id}",
                "parent_event_sha256": "0" * 64,
            },
            manifest,
            stamp,
        )
        exit_row = _normalise_event(
            {
                "event_id": f"exit:{trade_id}",
                "event_type": "exit",
                "ticker": "TEST",
                "observed_at": stamp,
                "trade_id": trade_id,
                "parent_event_id": f"entry:{trade_id}",
                "parent_event_sha256": "0" * 64,
                "realized_r": 0.5,
            },
            manifest,
            stamp,
        )
        for payload in (decision, entry, exit_row):
            if payload["event_type"] in {"entry", "exit"}:
                payload["parent_event_sha256"] = rows[-1]["event_sha256"]
            payload["sequence"] = len(rows) + 1
            payload["previous_event_sha256"] = previous
            payload["event_sha256"] = canonical_sha256(payload)
            previous = payload["event_sha256"]
            rows.append(payload)
        completed += 1
        next_day += timedelta(days=1)
    ledger.write_text(
        "".join(
            json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n"
            for row in rows
        ),
        encoding="utf-8",
    )


def _register_paper_chain(
    root: Path,
    artifact: Path,
    prospective_root: Path,
    paper_root: Path,
) -> dict:
    shadow = _register_shadow(root, artifact, prospective_root)
    _add_qualified_shadow_evidence(shadow)
    return register_paper_runtime(
        Path(shadow["manifest_path"]),
        shadow_ledger_path=Path(shadow["ledger_path"]),
        operator_id="human-operator-1",
        registration_reason=(
            "Start exact-strategy paper research for signed-attestation integration testing."
        ),
        paper_root=paper_root,
        policy_path=PAPER_POLICY,
        _testing_now=PAPER_REGISTERED_AT,
    )


def _raw_public_key(private_key: Ed25519PrivateKey) -> bytes:
    return private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )


def _trust_key(key_id: str, subject_id: str, public_key: bytes) -> dict:
    return {
        "key_id": key_id,
        "subject_id": subject_id,
        "algorithm": "ed25519",
        "public_key_base64": base64.b64encode(public_key).decode("ascii"),
        "public_key_sha256": hashlib.sha256(public_key).hexdigest(),
        "valid_from": "2026-01-01T00:00:00+00:00",
        "valid_until": "2028-01-01T00:00:00+00:00",
        "revoked": False,
    }


def _signed_document(
    schema_version: str,
    payload: dict,
    *,
    key_id: str,
    private_key: Ed25519PrivateKey,
) -> dict:
    return {
        "schema_version": schema_version,
        "payload": payload,
        "payload_sha256": canonical_sha256(payload),
        "signature": {
            "algorithm": "ed25519",
            "key_id": key_id,
            "signature_base64": base64.b64encode(
                private_key.sign(canonical_payload_bytes(payload))
            ).decode("ascii"),
        },
    }


def _install_signed_attestations(
    tmp_path: Path,
    monkeypatch,
    *,
    adapter_result: dict,
    paper_root: Path,
) -> tuple[Path, Path]:
    owner_id = "thesisforge-owner"
    provider_id = "external-anchor-lab"
    reviewer_id = "independent-review-lab"
    provider_key_id = "anchor-key-2027"
    reviewer_key_id = "review-key-2027"
    provider_private = Ed25519PrivateKey.generate()
    reviewer_private = Ed25519PrivateKey.generate()
    trust_store = {
        "schema_version": "thesisforge_trusted_public_keys_v1",
        "owner_id": owner_id,
        "reviewer_keys": [
            _trust_key(
                reviewer_key_id,
                reviewer_id,
                _raw_public_key(reviewer_private),
            )
        ],
        "anchor_provider_keys": [
            _trust_key(
                provider_key_id,
                provider_id,
                _raw_public_key(provider_private),
            )
        ],
    }
    pinned_store = tmp_path / "configs" / "trusted_reviewer_keys.json"
    pinned_store.parent.mkdir(parents=True, exist_ok=True)
    pinned_store.write_text(json.dumps(trust_store, sort_keys=True), encoding="utf-8")
    monkeypatch.setattr(prospective_adapter, "PINNED_TRUST_STORE", pinned_store)

    paper_source = adapter_result["source_manifest"]["paper"]
    anchor_bindings, reviewer_bindings, _ = prospective_adapter._attestation_bindings(
        ticker="TEST",
        paper_source=paper_source,
    )
    anchor_payload = {
        "receipt_id": "anchor-test-20270202",
        "provider_id": provider_id,
        "owner_id": owner_id,
        "issued_at": "2027-02-02T12:05:00+00:00",
        "anchored_at": "2027-02-02T12:00:00+00:00",
        "bindings": anchor_bindings,
        "external_proof": {
            "proof_type": "transparency_log_inclusion",
            "provider_reference": "entry-test-20270202",
            "evidence_locator": "https://transparency.example/entry/test-20270202",
            "proof_sha256": "f" * 64,
        },
        "research_only": True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "order_authority": False,
    }
    reviewer_payload = {
        "attestation_id": "review-test-20270203",
        "reviewer_id": reviewer_id,
        "owner_id": owner_id,
        "issued_at": "2027-02-03T16:00:00+00:00",
        "reviewed_at": "2027-02-03T15:30:00+00:00",
        "decision": "APPROVED",
        "coverage": reviewer_bindings,
        "review_method": {
            "source_hashes_recomputed": True,
            "strategy_replayed": True,
            "policy_reviewed": True,
            "ledger_chain_recomputed": True,
            "coverage_recomputed": True,
        },
        "conflict_disclosure": {
            "disclosed": True,
            "independent_of_owner": True,
            "financial_interest": False,
            "details": "No financial, employment, ownership, or control relationship.",
        },
        "research_only": True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "order_authority": False,
    }
    attestation_paths = adapter_result["source_manifest"]["future_attestations"]
    anchor_path = paper_root / attestation_paths["external_anchor_path"]
    reviewer_path = paper_root / attestation_paths["reviewer_attestation_path"]
    anchor_path.parent.mkdir(parents=True, exist_ok=True)
    anchor_path.write_text(
        json.dumps(
            _signed_document(
                ANCHOR_SCHEMA,
                anchor_payload,
                key_id=provider_key_id,
                private_key=provider_private,
            ),
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    reviewer_path.write_text(
        json.dumps(
            _signed_document(
                ATTESTATION_SCHEMA,
                reviewer_payload,
                key_id=reviewer_key_id,
                private_key=reviewer_private,
            ),
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    return anchor_path, reviewer_path


def _assert_no_authority(result: dict) -> None:
    assert result["research_only"] is True
    assert result["evaluation_account_authorized"] is False
    assert result["live_trading_authorized"] is False
    assert result["system_order_authority"] is False


def _diagnostic_text(result: dict) -> str:
    return json.dumps(result["diagnostics"], sort_keys=True).lower()


def test_no_artifacts_returns_typed_empty_fail_closed_result(tmp_path: Path) -> None:
    _, _, _, source = _write_backtest_tree(tmp_path)
    prospective_root = tmp_path / "prospective"
    paper_root = tmp_path / "paper"

    result = load_verified_prospective_evidence(
        source,
        ticker="TEST",
        as_of=AS_OF,
        prospective_root=prospective_root,
        paper_root=paper_root,
    )

    assert result["schema_version"]
    assert result["status"]
    assert result["methodology"]
    assert result["shadow_trading"] == {}
    assert result["paper_trading"] == {}
    assert isinstance(result["diagnostics"], list)
    assert set(result["source_manifest"]) >= {
        "shadow",
        "paper",
        "future_attestations",
    }
    _assert_no_authority(result)


def test_embedded_positive_booleans_never_substitute_for_path_evidence(
    tmp_path: Path,
) -> None:
    _, _, _, source = _write_backtest_tree(tmp_path)
    forged = copy.deepcopy(source)
    forged["reliability_evidence"] = {
        "shadow_trading": {
            "prospective": True,
            "immutable_ledger": True,
            "ledger_sha256": "a" * 64,
        },
        "paper_trading": {
            "prospective": True,
            "immutable_ledger": True,
            "independent_reviewer_approved": True,
            "ledger_sha256": "b" * 64,
        },
    }

    adapter = load_verified_prospective_evidence(
        forged,
        ticker="TEST",
        as_of=AS_OF,
        prospective_root=tmp_path / "missing-prospective",
        paper_root=tmp_path / "missing-paper",
    )
    historical_packet = build_reliability_evidence(forged, as_of=AS_OF)

    assert adapter["shadow_trading"] == {}
    assert adapter["paper_trading"] == {}
    assert historical_packet["shadow_trading"] == {}
    assert historical_packet["paper_trading"] == {}
    assert historical_packet["builder"]["unverified_extension_present_and_ignored"] is True
    _assert_no_authority(adapter)


def test_stale_strategy_identity_is_rejected_with_diagnostic(tmp_path: Path) -> None:
    root, artifact, _, source = _write_backtest_tree(tmp_path)
    prospective_root = tmp_path / "prospective"
    _register_shadow(root, artifact, prospective_root)
    changed = copy.deepcopy(source)
    changed["validation"]["configuration"]["max_hold_bars"] = 8

    result = load_verified_prospective_evidence(
        changed,
        ticker="TEST",
        as_of=AS_OF,
        prospective_root=prospective_root,
        paper_root=tmp_path / "paper",
    )

    assert result["shadow_trading"] == {}
    assert result["paper_trading"] == {}
    diagnostic = _diagnostic_text(result)
    assert "strategy" in diagnostic
    assert any(word in diagnostic for word in ("identity", "mismatch", "drift"))
    _assert_no_authority(result)


def test_exact_manifest_tamper_fails_closed(tmp_path: Path) -> None:
    root, artifact, _, source = _write_backtest_tree(tmp_path)
    prospective_root = tmp_path / "prospective"
    registered = _register_shadow(root, artifact, prospective_root)
    manifest_path = Path(registered["manifest_path"])
    tampered = json.loads(manifest_path.read_text(encoding="utf-8"))
    tampered["selection_reason"] = "Tampered after registration without resealing the manifest."
    manifest_path.write_text(json.dumps(tampered), encoding="utf-8")

    result = load_verified_prospective_evidence(
        source,
        ticker="TEST",
        as_of=AS_OF,
        prospective_root=prospective_root,
        paper_root=tmp_path / "paper",
    )

    assert result["shadow_trading"] == {}
    assert result["paper_trading"] == {}
    diagnostic = _diagnostic_text(result)
    assert "manifest" in diagnostic
    assert any(word in diagnostic for word in ("checksum", "hash", "invalid", "tamper"))
    _assert_no_authority(result)


def test_receipt_rebuild_detects_prospective_source_change(tmp_path: Path) -> None:
    root, artifact, input_root, _ = _write_backtest_tree(tmp_path)
    prospective_root = tmp_path / "prospective"
    paper_root = tmp_path / "paper"
    registered = _register_shadow(root, artifact, prospective_root)

    issued = build_verified_reliability_result(
        artifact,
        as_of=AS_OF,
        allowed_snapshot_root=input_root,
        prospective_root=prospective_root,
        paper_root=paper_root,
    )
    assert issued["result"]["status"] == "NOT_READY"
    assert issued["result"]["evaluation_account_authorized"] is False
    assert issued["result"]["live_trading_authorized"] is False
    prospective = issued["packet"]["prospective_verification"]
    assert prospective["status"] == "VERIFIED_LOCAL_SHADOW_ONLY"
    assert prospective["shadow_trading"]["immutable_ledger"] is False
    assert prospective["shadow_trading"]["external_anchor_verified"] is False
    assert prospective["independent_reviewer_approved"] is False
    assert issued["receipt"]["prospective_sources_sha256"] == (
        prospective["source_manifest"]["source_manifest_sha256"]
    )
    assert verify_reliability_receipt(
        issued,
        strategy_backtest_path=artifact,
        allowed_snapshot_root=input_root,
        prospective_root=prospective_root,
        paper_root=paper_root,
    )

    # The local chain is content-bound. Even a byte-only mutation must make an
    # already-issued receipt unverifiable; it must never be treated as an
    # immutable or independently attested ledger.
    ledger_path = Path(registered["ledger_path"])
    ledger_path.write_bytes(ledger_path.read_bytes() + b"\n")

    assert not verify_reliability_receipt(
        issued,
        strategy_backtest_path=artifact,
        allowed_snapshot_root=input_root,
        prospective_root=prospective_root,
        paper_root=paper_root,
    )


def test_signed_exact_paper_attestations_upgrade_only_evidence_flags(
    tmp_path: Path,
    monkeypatch,
) -> None:
    root, artifact, _, source = _write_backtest_tree(tmp_path)
    prospective_root = tmp_path / "prospective"
    paper_root = tmp_path / "paper"
    paper = _register_paper_chain(root, artifact, prospective_root, paper_root)

    unsigned = load_verified_prospective_evidence(
        source,
        ticker="TEST",
        as_of=SIGNED_AS_OF,
        prospective_root=prospective_root,
        paper_root=paper_root,
    )
    assert unsigned["status"] == "VERIFIED_LOCAL_CHAINS"
    assert unsigned["paper_trading"]["immutable_ledger"] is False
    assert unsigned["paper_trading"]["independent_reviewer_approved"] is False
    attestation_source = unsigned["source_manifest"]["future_attestations"]
    assert attestation_source["paper_manifest_sha256"] == paper["manifest"][
        "manifest_sha256"
    ]
    assert attestation_source["external_anchor_path"].endswith(
        f"{paper['manifest']['manifest_sha256']}.external-anchor.json"
    )
    assert attestation_source["reviewer_attestation_path"].endswith(
        f"{paper['manifest']['manifest_sha256']}.reviewer-attestation.json"
    )

    _install_signed_attestations(
        tmp_path,
        monkeypatch,
        adapter_result=unsigned,
        paper_root=paper_root,
    )
    verified = load_verified_prospective_evidence(
        source,
        ticker="TEST",
        as_of=SIGNED_AS_OF,
        prospective_root=prospective_root,
        paper_root=paper_root,
    )

    assert verified["status"] == "VERIFIED_LOCAL_CHAINS"
    assert verified["external_anchor_verified"] is True
    assert verified["independent_reviewer_approved"] is True
    assert verified["paper_trading"]["immutable_ledger"] is True
    assert verified["paper_trading"]["external_anchor_verified"] is True
    assert verified["paper_trading"]["independent_reviewer_approved"] is True
    assert verified["shadow_trading"]["immutable_ledger"] is False
    source_attestations = verified["source_manifest"]["future_attestations"]
    assert source_attestations["external_anchor_receipt_sha256"]
    assert source_attestations["reviewer_attestation_sha256"]
    assert source_attestations["trust_store_file_sha256"]
    assert source_attestations["external_anchor_verification"]["verified"] is True
    assert source_attestations["reviewer_attestation_verification"]["approved"] is True
    _assert_no_authority(verified)
    _assert_no_authority(verified["paper_trading"])


def test_signed_attestation_tamper_fails_closed_and_breaks_issued_receipt(
    tmp_path: Path,
    monkeypatch,
) -> None:
    root, artifact, input_root, source = _write_backtest_tree(tmp_path)
    prospective_root = tmp_path / "prospective"
    paper_root = tmp_path / "paper"
    _register_paper_chain(root, artifact, prospective_root, paper_root)
    unsigned = load_verified_prospective_evidence(
        source,
        ticker="TEST",
        as_of=SIGNED_AS_OF,
        prospective_root=prospective_root,
        paper_root=paper_root,
    )
    anchor_path, _ = _install_signed_attestations(
        tmp_path,
        monkeypatch,
        adapter_result=unsigned,
        paper_root=paper_root,
    )
    issued = build_verified_reliability_result(
        artifact,
        as_of=SIGNED_AS_OF,
        allowed_snapshot_root=input_root,
        prospective_root=prospective_root,
        paper_root=paper_root,
    )
    assert issued["packet"]["prospective_verification"][
        "external_anchor_verified"
    ] is True
    assert issued["packet"]["builder"]["prospective_external_anchor_verified"] is True
    assert issued["packet"]["builder"][
        "prospective_independent_reviewer_approved"
    ] is True
    assert verify_reliability_receipt(
        issued,
        strategy_backtest_path=artifact,
        allowed_snapshot_root=input_root,
        prospective_root=prospective_root,
        paper_root=paper_root,
    )

    tampered = json.loads(anchor_path.read_text(encoding="utf-8"))
    tampered["payload"]["bindings"]["ledger_event_count"] += 1
    anchor_path.write_text(json.dumps(tampered, sort_keys=True), encoding="utf-8")

    rebuilt = load_verified_prospective_evidence(
        source,
        ticker="TEST",
        as_of=SIGNED_AS_OF,
        prospective_root=prospective_root,
        paper_root=paper_root,
    )
    assert rebuilt["status"] == "INVALID_FAIL_CLOSED"
    assert rebuilt["external_anchor_verified"] is False
    assert rebuilt["independent_reviewer_approved"] is False
    assert rebuilt["paper_trading"] == {}
    _assert_no_authority(rebuilt)
    assert not verify_reliability_receipt(
        issued,
        strategy_backtest_path=artifact,
        allowed_snapshot_root=input_root,
        prospective_root=prospective_root,
        paper_root=paper_root,
    )

