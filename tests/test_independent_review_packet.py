"""Tests for the deterministic external-review handoff packet."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
from datetime import date
from pathlib import Path

import pytest

from src.research import independent_review_packet as review_packet
from src.research import prospective_validation
from src.research import regime_stability_evidence, reliability_evidence
from src.research.independent_review_packet import (
    ReviewPacketBuildError,
    build_independent_review_packet,
    redact_sensitive_values,
    verify_review_packet,
    write_review_packet,
)
from src.research.reliability_evidence import canonical_sha256


SOURCE_ROOT = Path(__file__).resolve().parents[1]
ROOT = SOURCE_ROOT
AS_OF = "2026-10-23"

if not (SOURCE_ROOT / "data/research/companies/QQQ/strategy_backtests.json").exists():
    # data/ is gitignored; every test here depends on the module-wide QQQ fixture below.
    pytest.skip("QQQ strategy_backtests.json not present (data/ is gitignored)", allow_module_level=True)


@pytest.fixture(scope="module", autouse=True)
def isolated_qqq_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build a fresh, content-bound QQQ review root for this test module.

    The repository's canonical QQQ artifact and prospective registration are
    deliberately mutable operational state.  Binding this suite directly to
    them made otherwise deterministic verifier tests fail whenever research
    refreshed the sealed snapshot.  The isolated root preserves the exact
    loaded builder/strategy bytes while creating a new registration bound to
    the copied canonical artifact.
    """
    project_root = tmp_path_factory.mktemp("independent-review-root")
    artifact_relative = Path(
        "data/research/companies/QQQ/strategy_backtests.json"
    )
    source_artifact = json.loads(
        (SOURCE_ROOT / artifact_relative).read_text(encoding="utf-8")
    )
    required = set(review_packet._BUILDER_SOURCE_PATHS)
    required.update(source_artifact["validation"]["implementation_hashes"])
    required.add("configs/vp_manifest.json")
    for relative in sorted(required):
        destination = project_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SOURCE_ROOT / relative, destination)

    # This is a disposable valid-path fixture, not a copy of the historical
    # artifact's execution claim.  Bind its strategy identity to the exact
    # implementation bytes copied above so later source changes do not turn
    # every module test into a setup error.  Drift/rejection tests below mutate
    # these independently computed bindings and must continue to fail closed.
    source_artifact["validation"]["implementation_hashes"] = {
        relative: hashlib.sha256((project_root / relative).read_bytes()).hexdigest()
        for relative in sorted(
            source_artifact["validation"]["implementation_hashes"]
        )
    }

    snapshot_sha = source_artifact["input_snapshot"]["sha256"]
    source_snapshot = Path(source_artifact["input_snapshot"]["path"])
    copied_snapshot = (
        project_root
        / "reports/backtests/QQQ/inputs"
        / f"{snapshot_sha}.csv"
    )
    copied_snapshot.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source_snapshot, copied_snapshot)
    source_artifact["input_snapshot"]["path"] = str(copied_snapshot)

    copied_artifact = project_root / artifact_relative
    copied_artifact.parent.mkdir(parents=True, exist_ok=True)
    copied_artifact.write_text(
        json.dumps(source_artifact, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    prospective_validation.register_shadow_candidate(
        "QQQ",
        copied_artifact,
        selection_reason=(
            "Exercise an immutable, content-bound prospective review fixture "
            "without relying on mutable production research state."
        ),
        root=project_root,
        prospective_root=project_root / "data/research/prospective",
        _testing_registration_now="2026-10-23T00:00:00+00:00",
    )

    global ROOT
    previous_root = ROOT
    ROOT = project_root
    try:
        yield project_root
    finally:
        ROOT = previous_root


@pytest.fixture(scope="module")
def qqq_packet(isolated_qqq_root: Path) -> dict:
    return build_independent_review_packet(
        "QQQ", as_of=AS_OF, project_root=ROOT
    )


def test_qqq_review_packet_is_deterministic_bound_and_not_ready(
    qqq_packet: dict,
) -> None:
    second = build_independent_review_packet(
        "qqq", as_of=AS_OF, project_root=ROOT
    )

    assert qqq_packet == second
    assert qqq_packet["status"] == "NOT_READY"
    assert qqq_packet["classification"] == (
        "LOCAL_EXPORT_NOT_INDEPENDENT_ATTESTATION"
    )
    assert qqq_packet["review_state"] == {
        "reviewer_identity": None,
        "reviewed_at": None,
        "decision": "NOT_REVIEWED",
        "reviewer_approval_present": False,
        "independent_attestation_present": False,
        "digital_signature_present": False,
        "external_anchor_verified": False,
        "conflict_of_interest_reviewed": False,
    }
    assert qqq_packet["authority"]["evaluation_account_authorized"] is False
    assert qqq_packet["authority"]["live_trading_authorized"] is False
    assert qqq_packet["authority"]["may_place_orders"] is False
    assert qqq_packet["authority"][
        "may_control_broker_or_evaluation_accounts"
    ] is False
    assert qqq_packet["packet_sha256"] == canonical_sha256(
        {key: value for key, value in qqq_packet.items() if key != "packet_sha256"}
    )
    assert verify_review_packet(qqq_packet, project_root=ROOT) is True


def test_packet_binds_every_required_evidence_class(qqq_packet: dict) -> None:
    evidence = qqq_packet["evidence"]
    assert set(evidence) == {
        "vp_charter",
        "verified_reliability",
        "descriptive_regime_stability",
        "prospective_ledger",
        "order_flow_capability",
    }
    assert evidence["vp_charter"]["validation"]["mode"] == "research_only"

    reliability = evidence["verified_reliability"]
    assert reliability["receipt_verified_against_paths"] is True
    assert reliability["local_status"] == "NOT_READY"
    assert reliability["bundle"]["receipt"]["authentication_scope"] == (
        "content-integrity receipt; not a signature or independent attestation"
    )

    regime = evidence["descriptive_regime_stability"]
    assert regime["classification"] == "retrospective_descriptive_only"
    assert regime["gate_eligible"] is False
    assert regime["promotion_authorized"] is False

    prospective = evidence["prospective_ledger"]
    assert prospective["status"] == "valid_local_chains"
    assert prospective["active_v2_count"] == 1
    assert prospective["independently_immutable"] is False
    assert prospective["external_anchor_verified"] is False

    order_flow = evidence["order_flow_capability"]
    assert order_flow["capability_audit"]["status"] == "FAIL"
    assert order_flow["capability_audit"]["true_order_flow_measured"] is False
    assert order_flow["implementation_inventory"]["implemented"][
        "true_order_flow_research_ready"
    ] is False

    component_hashes = qqq_packet["bindings"]["component_sha256"]
    assert component_hashes == {
        key: canonical_sha256(value) for key, value in sorted(evidence.items())
    }
    assert len(qqq_packet["bindings"]["source_files"]) >= 20
    assert qqq_packet["external_reviewer_requirements"]


def test_source_file_manifest_matches_exact_local_bytes(qqq_packet: dict) -> None:
    records = qqq_packet["bindings"]["source_files"]
    assert records == sorted(records, key=lambda row: row["path"])
    for record in records:
        path = (ROOT / record["path"]).resolve()
        assert path.is_relative_to(ROOT)
        payload = path.read_bytes()
        assert record["bytes"] == len(payload)
        assert record["sha256"] == hashlib.sha256(payload).hexdigest()


def test_secret_redaction_is_recursive_and_idempotent() -> None:
    original = {
        "api_key": "sk-not-for-review",
        "nested": {
            "password": "hunter2",
            "safe_hash": "a" * 64,
            "header": "Bearer abcdefghijklmnop",
            "url": "https://user:pass@example.test/path?token=hidden&x=1",
        },
    }

    cleaned = redact_sensitive_values(original)

    assert cleaned["api_key"] == "[REDACTED]"
    assert cleaned["nested"]["password"] == "[REDACTED]"
    assert cleaned["nested"]["safe_hash"] == "a" * 64
    assert cleaned["nested"]["header"] == "Bearer [REDACTED]"
    assert "user:pass" not in cleaned["nested"]["url"]
    assert "token=hidden" not in cleaned["nested"]["url"]
    assert redact_sensitive_values(cleaned) == cleaned


def test_tampering_and_failed_receipt_verification_fail_closed(
    qqq_packet: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    tampered = copy.deepcopy(qqq_packet)
    tampered["status"] = "EVAL_READY"
    assert verify_review_packet(tampered, project_root=ROOT) is False

    monkeypatch.setattr(review_packet, "verify_reliability_receipt", lambda *a, **k: False)
    with pytest.raises(ReviewPacketBuildError, match="did not validate"):
        build_independent_review_packet("QQQ", as_of=AS_OF, project_root=ROOT)


def test_builder_does_not_write_and_writer_requires_explicit_destination(
    qqq_packet: dict, tmp_path: Path
) -> None:
    destination = tmp_path / "handoff" / "QQQ_review_packet.json"
    assert not destination.exists()

    receipt = write_review_packet(
        qqq_packet,
        destination,
        project_root=ROOT,
        allowed_output_root=tmp_path,
    )

    assert destination.is_file()
    assert receipt["packet_sha256"] == qqq_packet["packet_sha256"]
    assert receipt["file_sha256"] == hashlib.sha256(destination.read_bytes()).hexdigest()
    assert json.loads(destination.read_text(encoding="utf-8")) == qqq_packet
    with pytest.raises(FileExistsError):
        write_review_packet(
            qqq_packet,
            destination,
            project_root=ROOT,
            allowed_output_root=tmp_path,
        )

    invalid = copy.deepcopy(qqq_packet)
    invalid["authority"]["live_trading_authorized"] = True
    with pytest.raises(ReviewPacketBuildError, match="invalid review packet"):
        write_review_packet(
            invalid,
            tmp_path / "unsafe.json",
            project_root=ROOT,
            allowed_output_root=tmp_path,
        )


def _rehash(packet: dict) -> None:
    packet["bindings"]["component_sha256"] = {
        key: canonical_sha256(value)
        for key, value in sorted(packet["evidence"].items())
    }
    packet["packet_sha256"] = canonical_sha256(
        {key: value for key, value in packet.items() if key != "packet_sha256"}
    )


def test_rehashed_false_attestation_and_nested_authority_are_rejected(
    qqq_packet: dict,
) -> None:
    false_attestation = copy.deepcopy(qqq_packet)
    false_attestation["classification"] = "INDEPENDENT_ATTESTATION_APPROVED"
    _rehash(false_attestation)
    assert verify_review_packet(false_attestation, project_root=ROOT) is False

    unsafe_nested = copy.deepcopy(qqq_packet)
    unsafe_nested["evidence"]["vp_charter"]["manifest"]["current_authority"][
        "may_place_orders"
    ] = True
    unsafe_nested["evidence"]["vp_charter"]["manifest_sha256"] = canonical_sha256(
        unsafe_nested["evidence"]["vp_charter"]["manifest"]
    )
    _rehash(unsafe_nested)
    assert verify_review_packet(unsafe_nested, project_root=ROOT) is False


def test_vp_manifest_schema_is_closed_and_secret_scanner_is_broad(
    qqq_packet: dict,
) -> None:
    unsafe = copy.deepcopy(qqq_packet["evidence"]["vp_charter"]["manifest"])
    unsafe["current_authority"]["may_execute_trades"] = True
    with pytest.raises(ReviewPacketBuildError, match="exact_safe_contract"):
        review_packet._validate_vp_manifest(unsafe)

    invalid_lists = copy.deepcopy(qqq_packet["evidence"]["vp_charter"]["manifest"])
    invalid_lists["goals"] = {"goal": "not a closed list"}
    with pytest.raises(ReviewPacketBuildError, match=r"goals\[\]"):
        review_packet._validate_vp_manifest(invalid_lists)

    invalid_stage = copy.deepcopy(qqq_packet["evidence"]["vp_charter"]["manifest"])
    invalid_stage["promotion_stages"][0]["may_place_orders"] = True
    with pytest.raises(ReviewPacketBuildError, match="closed_schema"):
        review_packet._validate_vp_manifest(invalid_stage)

    original = {
        "clientSecret": "not-for-export",
        "accessToken": "also-secret",
        "github_token": "secret-github-token",
        "authToken": "secret-auth-token",
        "id_token": "secret-id-token",
        "aws_secret_access_key": "secret-aws-value",
        "discord_webhook_url": "https://example.test/secret-webhook",
        "authorizationHeader": "Basic abcdefghijklmnop",
        "cookie": "session=value",
        "note": "OPENAI_API_KEY=sk-secret password=hunter2",
        "raw_tokens": [
            "sk-proj-abcdefghijklmnop",
            "ghp_abcdefghijklmnopqrstuvwxyz123456",
            "Authorization: opaque-token-value-123456",
            "Cookie: session=super-secret-cookie",
            "https://discord.com/api/webhooks/123456789/abcdefghijklmnopqrstuvwxyz",
            "whsec_abcdefghijklmnopqrstuvwxyz123456",
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJub3QtZm9yLWV4cG9ydCJ9.abcdefghijklmnopqrstuvwxyz",
            (
                "-----BEGIN PRIVATE KEY-----\n"
                "do-not-export-this-private-key-body\n"
                "-----END PRIVATE KEY-----"
            ),
            (
                "-----BEGIN DSA PRIVATE KEY-----\n"
                "do-not-export-this-dsa-private-key-body\n"
                "-----END DSA PRIVATE KEY-----"
            ),
            (
                "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
                "do-not-export-this-pgp-private-key-body\n"
                "-----END PGP PRIVATE KEY BLOCK-----"
            ),
        ],
    }
    cleaned = redact_sensitive_values(original)
    assert "not-for-export" not in str(cleaned)
    assert "also-secret" not in str(cleaned)
    assert "abcdefghijklmnop" not in str(cleaned)
    assert "sk-secret" not in str(cleaned)
    assert "hunter2" not in str(cleaned)
    assert "secret-github-token" not in str(cleaned)
    assert "secret-auth-token" not in str(cleaned)
    assert "secret-id-token" not in str(cleaned)
    assert "secret-aws-value" not in str(cleaned)
    assert "secret-webhook" not in str(cleaned)
    assert "abcdefghijklmnop" not in str(cleaned)
    assert "ghp_" not in str(cleaned)
    assert "opaque-token-value" not in str(cleaned)
    assert "super-secret-cookie" not in str(cleaned)
    assert "discord.com/api/webhooks" not in str(cleaned)
    assert "private-key-body" not in str(cleaned)
    assert "whsec_" not in str(cleaned)
    assert "eyJhbGci" not in str(cleaned)
    assert "dsa-private-key-body" not in str(cleaned)
    assert "pgp-private-key-body" not in str(cleaned)


def test_regime_time_and_research_only_contract_fail_closed(qqq_packet: dict) -> None:
    receipt = qqq_packet["evidence"]["verified_reliability"]["bundle"]["receipt"]

    unsafe = copy.deepcopy(qqq_packet["evidence"]["descriptive_regime_stability"])
    unsafe["research_only"] = False
    unsafe["evidence_sha256"] = canonical_sha256(
        {key: value for key, value in unsafe.items() if key != "evidence_sha256"}
    )
    with pytest.raises(ReviewPacketBuildError, match="descriptive-only"):
        review_packet._validate_regime_receipt(
            unsafe,
            reliability_receipt=receipt,
            strategy_version=qqq_packet["strategy_version"],
            trusted_as_of=date.fromisoformat(AS_OF),
        )

    wrong_time = copy.deepcopy(
        qqq_packet["evidence"]["descriptive_regime_stability"]
    )
    wrong_time["trusted_as_of"] = "2026-10-19"
    wrong_time["evidence_sha256"] = canonical_sha256(
        {key: value for key, value in wrong_time.items() if key != "evidence_sha256"}
    )
    with pytest.raises(ReviewPacketBuildError, match="descriptive-only"):
        review_packet._validate_regime_receipt(
            wrong_time,
            reliability_receipt=receipt,
            strategy_version=qqq_packet["strategy_version"],
            trusted_as_of=date.fromisoformat(AS_OF),
        )


def test_prospective_and_order_flow_defense_in_depth(
    qqq_packet: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    unsafe_packet = copy.deepcopy(qqq_packet)
    active = next(
        candidate
        for candidate in unsafe_packet["evidence"]["prospective_ledger"]["candidates"]
        if candidate["lifecycle_status"] == "active_v2"
    )
    active["reliability_contract"]["prospective"] = False
    prospective = unsafe_packet["evidence"]["prospective_ledger"]
    prospective["audit_sha256"] = canonical_sha256(
        {key: value for key, value in prospective.items() if key != "audit_sha256"}
    )
    _rehash(unsafe_packet)
    assert verify_review_packet(unsafe_packet, project_root=ROOT) is False

    unsafe_order_flow = copy.deepcopy(qqq_packet)
    unsafe_order_flow["evidence"]["order_flow_capability"][
        "implementation_inventory"
    ]["broker_calls_performed"] = 1
    _rehash(unsafe_order_flow)
    assert verify_review_packet(unsafe_order_flow, project_root=ROOT) is False

    audit = review_packet.audit_prospective_ledgers(
        prospective_root=ROOT / "data" / "research" / "prospective"
    )
    active_audit = next(
        candidate
        for candidate in audit["candidates"]
        if candidate.get("lifecycle_status") == "active_v2"
    )
    active_audit["reliability_contract"]["strategy_frozen"] = False
    monkeypatch.setattr(review_packet, "audit_prospective_ledgers", lambda **_: audit)
    artifact = json.loads(
        (ROOT / "data/research/companies/QQQ/strategy_backtests.json").read_text(
            encoding="utf-8"
        )
    )
    snapshot_record = next(
        row
        for row in qqq_packet["bindings"]["source_files"]
        if row.get("role") == "sealed_ohlcv_snapshot"
    )
    with pytest.raises(ReviewPacketBuildError, match="reliability contract"):
        review_packet._prospective_section(
            "QQQ",
            root=ROOT,
            as_of=date.fromisoformat(AS_OF),
            strategy_version=qqq_packet["strategy_version"],
            artifact=artifact,
            snapshot_sha256=snapshot_record["sha256"],
            snapshot_size_bytes=snapshot_record["bytes"],
        )

    inventory = copy.deepcopy(
        qqq_packet["evidence"]["order_flow_capability"]["implementation_inventory"]
    )
    inventory["provider_calls_performed"] = 1
    monkeypatch.setattr(review_packet, "current_implementation_audit", lambda: inventory)
    reliability_packet = qqq_packet["evidence"]["verified_reliability"]["bundle"][
        "packet"
    ]
    with pytest.raises(ReviewPacketBuildError, match="unsafe authority"):
        review_packet._order_flow_section(
            "QQQ",
            as_of=date.fromisoformat(AS_OF),
            artifact=artifact,
            reliability_packet=reliability_packet,
        )


def test_prospective_manifest_authority_and_empty_chain_fail_closed(
    tmp_path: Path,
) -> None:
    manifest_path = next(
        path
        for path in (ROOT / "data/research/prospective/manifests").glob("*.json")
        if json.loads(path.read_text(encoding="utf-8"))["schema_version"]
        == prospective_validation.SCHEMA_VERSION_V2
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["evaluation_account_authorized"] = True
    with pytest.raises(ValueError, match="closed schema"):
        prospective_validation._validate_v2_manifest(manifest)

    mismatched_configuration = json.loads(manifest_path.read_text(encoding="utf-8"))
    mismatched_configuration["configuration"]["cost_bps_per_side"] = 47.0
    mismatched_configuration["configuration_sha256"] = canonical_sha256(
        mismatched_configuration["configuration"]
    )
    with pytest.raises(ValueError, match="canonical strategy identity"):
        prospective_validation._validate_v2_manifest(mismatched_configuration)

    wrong_calendar = json.loads(manifest_path.read_text(encoding="utf-8"))
    wrong_calendar["session_calendar"]["market"] = "ALWAYS_OPEN"
    with pytest.raises(ValueError, match="session calendar"):
        prospective_validation._validate_v2_manifest(wrong_calendar)

    contradictory_history = json.loads(manifest_path.read_text(encoding="utf-8"))
    contradictory_history["historically_qualified_at_registration"] = True
    contradictory_history["status"] = "registered_for_prospective_observation"
    with pytest.raises(ValueError, match="contradicts"):
        prospective_validation._validate_v2_manifest(contradictory_history)

    empty_ledger = tmp_path / "empty.jsonl"
    empty_ledger.write_bytes(b"")
    verification = prospective_validation.verify_shadow_ledger(
        manifest_path,
        ledger_path=empty_ledger,
    )
    assert verification["valid"] is False
    assert "registration event" in verification["error"]

    loaded = prospective_validation._load_manifest(manifest_path)
    ledger_path = (
        ROOT
        / "data/research/prospective/ledgers"
        / f"{loaded['manifest_sha256']}.jsonl"
    )
    unsafe_row = copy.deepcopy(prospective_validation._ledger_rows(ledger_path)[0])
    unsafe_row["authority"] = {"evaluation_account_authorized": True}
    with pytest.raises(ValueError, match="unsafe authority"):
        prospective_validation._verify_rows(loaded, [unsafe_row])


def test_active_prospective_source_is_bound_to_canonical_artifact() -> None:
    manifest_path = next(
        path
        for path in (ROOT / "data/research/prospective/manifests").glob("*.json")
        if json.loads(path.read_text(encoding="utf-8"))["schema_version"]
        == prospective_validation.SCHEMA_VERSION_V2
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    artifact = json.loads(
        (ROOT / "data/research/companies/QQQ/strategy_backtests.json").read_text(
            encoding="utf-8"
        )
    )
    snapshot = Path(artifact["input_snapshot"]["path"])
    review_packet._validate_active_prospective_source_binding(
        manifest,
        ticker="QQQ",
        artifact=artifact,
        snapshot_sha256=artifact["input_snapshot"]["sha256"],
        snapshot_size_bytes=snapshot.stat().st_size,
    )

    forged = copy.deepcopy(manifest)
    forged["source_backtest"]["sample_size"] += 1
    with pytest.raises(ReviewPacketBuildError, match="canonical artifact"):
        review_packet._validate_active_prospective_source_binding(
            forged,
            ticker="QQQ",
            artifact=artifact,
            snapshot_sha256=artifact["input_snapshot"]["sha256"],
            snapshot_size_bytes=snapshot.stat().st_size,
        )


def test_loaded_strategy_code_must_match_verified_disk_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relative = "src/backtest/pattern_backtester.py"
    monkeypatch.setitem(
        regime_stability_evidence._LOADED_STRATEGY_SHA256,
        relative,
        "0" * 64,
    )
    with pytest.raises(ReviewPacketBuildError, match="regime/stability"):
        build_independent_review_packet("QQQ", as_of=AS_OF, project_root=ROOT)


def test_source_preflight_rejects_secret_shaped_prospective_material(
    tmp_path: Path,
) -> None:
    manifests = tmp_path / "data/research/prospective/manifests"
    ledgers = tmp_path / "data/research/prospective/ledgers"
    manifests.mkdir(parents=True)
    ledgers.mkdir(parents=True)
    (manifests / "unsafe.json").write_text(
        json.dumps({"note": "ghp_abcdefghijklmnopqrstuvwxyz123456"}),
        encoding="utf-8",
    )

    with pytest.raises(ReviewPacketBuildError, match="secret-shaped"):
        review_packet._preflight_prospective_sources(
            tmp_path / "data/research/prospective",
            root=tmp_path,
        )


def test_prospective_writers_reject_symlinks_and_size_overflow(
    tmp_path: Path,
) -> None:
    manifest_path = next(
        path
        for path in (ROOT / "data/research/prospective/manifests").glob("*.json")
        if json.loads(path.read_text(encoding="utf-8"))["schema_version"]
        == prospective_validation.SCHEMA_VERSION_V2
    )
    manifest = prospective_validation._load_manifest(manifest_path)
    event = {
        "event_id": "registration:adversarial-writer-test",
        "event_type": "registration",
        "ticker": manifest["ticker"],
        "observed_at": manifest["created_at"],
    }

    target = tmp_path / "outside.txt"
    target.write_text("do-not-touch", encoding="utf-8")
    ledger = tmp_path / "linked.jsonl"
    ledger.symlink_to(target)
    with pytest.raises(OSError):
        prospective_validation.append_shadow_event(
            manifest_path,
            event,
            recorded_at=manifest["created_at"],
            ledger_path=ledger,
        )
    assert target.read_text(encoding="utf-8") == "do-not-touch"

    oversized_manifest = tmp_path / "oversized" / "manifest.json"
    with pytest.raises(ValueError, match="manifest exceeds"):
        prospective_validation._write_once(
            oversized_manifest,
            {"payload": "x" * prospective_validation.MAX_MANIFEST_BYTES},
        )
    assert not oversized_manifest.exists()

    oversized_ledger = tmp_path / "oversized-ledger.jsonl"
    oversized_event = {
        **event,
        "event_id": "registration:oversized-writer-test",
        "note": "x" * prospective_validation.MAX_LEDGER_EVENT_BYTES,
    }
    with pytest.raises(ValueError, match="event exceeds"):
        prospective_validation.append_shadow_event(
            manifest_path,
            oversized_event,
            recorded_at=manifest["created_at"],
            ledger_path=oversized_ledger,
        )
    assert not oversized_ledger.exists()


@pytest.mark.parametrize(
    "line",
    [
        b'{"observed_at":"2026-10-20T00:00:00+00:00","recorded_at":"2026-10-20T00:00:00+00:00","x":1,"x":2}\n',
        b'{"observed_at":"2026-10-20T00:00:00+00:00","recorded_at":"2026-10-20T00:00:00+00:00","x":NaN}\n',
        b'{"observed_at":"2026-10-20T00:00:00+00:00","recorded_at":"2026-10-20T00:00:00+00:00","x":1e999}\n',
    ],
)
def test_jsonl_is_strict_for_duplicate_keys_and_nonfinite_values(
    line: bytes, tmp_path: Path
) -> None:
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_bytes(line)
    with pytest.raises(ReviewPacketBuildError, match="invalid JSON"):
        review_packet._ledger_rows_and_source(
            ledger,
            root=tmp_path,
            as_of=date.fromisoformat(AS_OF),
            expected_sha256=hashlib.sha256(line).hexdigest(),
        )
    with pytest.raises(ValueError, match="invalid ledger JSON"):
        prospective_validation._ledger_rows(ledger)


def test_jsonl_rejects_blank_rows(tmp_path: Path) -> None:
    line = (
        b'{"observed_at":"2026-10-20T00:00:00+00:00",'
        b'"recorded_at":"2026-10-20T00:00:00+00:00"}\n\n'
    )
    ledger = tmp_path / "blank-row.jsonl"
    ledger.write_bytes(line)
    with pytest.raises(ReviewPacketBuildError, match="is blank"):
        review_packet._ledger_rows_and_source(
            ledger,
            root=tmp_path,
            as_of=date.fromisoformat(AS_OF),
            expected_sha256=hashlib.sha256(line).hexdigest(),
        )
    with pytest.raises(ValueError, match="blank row"):
        prospective_validation._ledger_rows(ledger)


def test_nonfinite_packet_verification_and_write_fail_closed(
    qqq_packet: dict, tmp_path: Path
) -> None:
    invalid = copy.deepcopy(qqq_packet)
    invalid["limitations"].append(float("nan"))

    assert verify_review_packet(invalid, project_root=ROOT) is False
    with pytest.raises(ReviewPacketBuildError, match="invalid review packet"):
        write_review_packet(
            invalid,
            tmp_path / "nonfinite.json",
            project_root=ROOT,
            allowed_output_root=tmp_path,
        )
    assert not (tmp_path / "nonfinite.json").exists()

    nonfinite_receipt = copy.deepcopy(
        qqq_packet["evidence"]["verified_reliability"]["bundle"]
    )
    nonfinite_receipt["result"]["thresholds"]["minimum_sample"] = float("nan")
    assert reliability_evidence.verify_reliability_receipt(
        nonfinite_receipt,
        strategy_backtest_path=(
            ROOT / "data/research/companies/QQQ/strategy_backtests.json"
        ),
        allowed_snapshot_root=ROOT / "reports/backtests/QQQ/inputs",
    ) is False

    malformed = copy.deepcopy(qqq_packet)
    malformed["bindings"]["source_files"] = [1]
    malformed["bindings"]["source_manifest_sha256"] = canonical_sha256([1])
    malformed["packet_sha256"] = canonical_sha256(
        {key: value for key, value in malformed.items() if key != "packet_sha256"}
    )
    assert verify_review_packet(malformed, project_root=ROOT) is False
    with pytest.raises(ReviewPacketBuildError, match="invalid review packet"):
        write_review_packet(
            malformed,
            tmp_path / "malformed.json",
            project_root=ROOT,
            allowed_output_root=tmp_path,
        )


def test_atomic_writer_removes_temp_and_publication_on_fsync_failure(
    qqq_packet: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = tmp_path / "atomic" / "review.json"
    real_fsync = os.fsync
    calls = 0

    def fail_second_fsync(descriptor: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise OSError("injected directory fsync failure")
        real_fsync(descriptor)

    monkeypatch.setattr(review_packet.os, "fsync", fail_second_fsync)
    with pytest.raises(ReviewPacketBuildError, match="could not be opened safely"):
        write_review_packet(
            qqq_packet,
            destination,
            project_root=ROOT,
            allowed_output_root=tmp_path,
        )

    assert not destination.exists()
    assert not list(destination.parent.glob(".review.json.*.tmp"))


def test_atomic_writer_cleans_publication_when_stream_close_fails(
    qqq_packet: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = tmp_path / "close-failure" / "review.json"
    real_fdopen = os.fdopen

    class CloseFailure:
        def __init__(self, descriptor: int, mode: str) -> None:
            self._stream = real_fdopen(descriptor, mode)

        def __enter__(self):
            self._stream.__enter__()
            return self

        def __exit__(self, exc_type, exc, traceback):
            self._stream.__exit__(exc_type, exc, traceback)
            raise OSError("injected stream close failure")

        def write(self, payload: bytes) -> int:
            return self._stream.write(payload)

        def flush(self) -> None:
            self._stream.flush()

        def fileno(self) -> int:
            return self._stream.fileno()

    monkeypatch.setattr(review_packet.os, "fdopen", CloseFailure)
    with pytest.raises(ReviewPacketBuildError, match="could not be opened safely"):
        write_review_packet(
            qqq_packet,
            destination,
            project_root=ROOT,
            allowed_output_root=tmp_path,
        )
    assert not destination.exists()
    assert not list(destination.parent.glob(".review.json.*.tmp"))


def test_atomic_writer_rejects_parent_rename_during_successful_stream_close(
    qqq_packet: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = tmp_path / "close-rename" / "review.json"
    moved_parent = tmp_path / "renamed-during-close"
    real_fdopen = os.fdopen

    class RenameOnSuccessfulClose:
        def __init__(self, descriptor: int, mode: str) -> None:
            self._stream = real_fdopen(descriptor, mode)

        def __enter__(self):
            self._stream.__enter__()
            return self

        def __exit__(self, exc_type, exc, traceback):
            result = self._stream.__exit__(exc_type, exc, traceback)
            if exc_type is None:
                destination.parent.rename(moved_parent)
                destination.parent.mkdir()
            return result

        def write(self, payload: bytes) -> int:
            return self._stream.write(payload)

        def flush(self) -> None:
            self._stream.flush()

        def fileno(self) -> int:
            return self._stream.fileno()

    monkeypatch.setattr(review_packet.os, "fdopen", RenameOnSuccessfulClose)
    with pytest.raises(
        ReviewPacketBuildError,
        match="destination parent changed during publication",
    ):
        write_review_packet(
            qqq_packet,
            destination,
            project_root=ROOT,
            allowed_output_root=tmp_path,
        )

    assert not destination.exists()
    assert not (moved_parent / destination.name).exists()
    assert not list(moved_parent.glob(".review.json.*.tmp"))


def test_bounded_reader_rejects_symlinked_source(tmp_path: Path) -> None:
    target = tmp_path / "target.json"
    target.write_text("{}", encoding="utf-8")
    link = tmp_path / "source.json"
    link.symlink_to(target)

    with pytest.raises(ReviewPacketBuildError, match="missing or unreadable"):
        review_packet._read_bounded(
            link,
            root=tmp_path,
            maximum_bytes=100,
            label="adversarial source",
        )
    with pytest.raises(ValueError, match="missing or unreadable"):
        prospective_validation._ledger_rows(link)

    fifo = tmp_path / "blocking.fifo"
    os.mkfifo(fifo)
    with pytest.raises(ReviewPacketBuildError, match="not a regular file"):
        review_packet._read_bounded(
            fifo,
            root=tmp_path,
            maximum_bytes=100,
            label="adversarial fifo",
        )
    with pytest.raises(ValueError, match="not a regular file"):
        prospective_validation._ledger_rows(fifo)


def test_standalone_evidence_readers_reject_duplicate_json_keys(
    tmp_path: Path,
) -> None:
    artifact = tmp_path / "strategy_backtests.json"
    artifact.write_text(
        '{"ticker":"QQQ","ticker":"SPY"}', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="strict JSON"):
        reliability_evidence.build_reliability_evidence_from_files(
            artifact,
            as_of=AS_OF,
            allowed_snapshot_root=tmp_path,
        )
    with pytest.raises(ValueError, match="not valid JSON"):
        regime_stability_evidence._load_verified_inputs(
            artifact,
            allowed_snapshot_root=tmp_path,
            strategy_source_root=tmp_path,
            as_of=AS_OF,
            max_artifact_bytes=1_000,
            max_snapshot_bytes=1_000,
        )


def test_transitive_preflight_enforces_count_budgets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifests = tmp_path / "data/research/prospective/manifests"
    ledgers = tmp_path / "data/research/prospective/ledgers"
    manifests.mkdir(parents=True)
    ledgers.mkdir(parents=True)
    (manifests / "ignored-a.tmp").write_text("a", encoding="utf-8")
    (manifests / "ignored-b.tmp").write_text("b", encoding="utf-8")
    monkeypatch.setattr(review_packet, "MAX_PROSPECTIVE_DIRECTORY_ENTRIES", 1)
    with pytest.raises(ReviewPacketBuildError, match="entry budget"):
        review_packet._preflight_prospective_sources(
            tmp_path / "data/research/prospective",
            root=tmp_path,
        )

    monkeypatch.setattr(review_packet, "MAX_IMPLEMENTATION_FILES", 1)
    artifact = {
        "validation": {
            "implementation_hashes": {
                "first.py": "0" * 64,
                "second.py": "1" * 64,
            }
        }
    }
    with pytest.raises(ReviewPacketBuildError, match="file-count budget"):
        review_packet._preflight_implementation_sources(artifact, root=tmp_path)


def test_packet_is_identical_after_safe_root_and_snapshot_relocation(
    qqq_packet: dict, tmp_path: Path
) -> None:
    copied_root = tmp_path / "copied_project"
    artifact_relative = Path(
        "data/research/companies/QQQ/strategy_backtests.json"
    )
    artifact = json.loads((ROOT / artifact_relative).read_text(encoding="utf-8"))
    required = set(review_packet._BUILDER_SOURCE_PATHS)
    required.update(artifact["validation"]["implementation_hashes"])
    required.update({"configs/vp_manifest.json", artifact_relative.as_posix()})
    for relative in sorted(required):
        destination = copied_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)

    shutil.copytree(
        ROOT / "data/research/prospective",
        copied_root / "data/research/prospective",
    )
    snapshot_sha = artifact["input_snapshot"]["sha256"]
    copied_snapshot = (
        copied_root
        / "reports/backtests/QQQ/inputs"
        / f"{snapshot_sha}.csv"
    )
    copied_snapshot.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(Path(artifact["input_snapshot"]["path"]), copied_snapshot)

    relocated = build_independent_review_packet(
        "QQQ", as_of=AS_OF, project_root=copied_root
    )

    assert relocated == qqq_packet
    assert verify_review_packet(relocated, project_root=copied_root) is True

    copied_builder = copied_root / "src/research/order_flow_capability.py"
    copied_builder.write_text(
        copied_builder.read_text(encoding="utf-8") + "\n# unexecuted copied-root drift\n",
        encoding="utf-8",
    )
    with pytest.raises(ReviewPacketBuildError, match="loaded evidence builder code"):
        build_independent_review_packet(
            "QQQ", as_of=AS_OF, project_root=copied_root
        )


def test_writer_rejects_symlink_and_overwrite(
    qqq_packet: dict, tmp_path: Path
) -> None:
    target = tmp_path / "target.json"
    target.write_text("keep", encoding="utf-8")
    link = tmp_path / "review.json"
    link.symlink_to(target)
    with pytest.raises(ReviewPacketBuildError, match="symlink"):
        write_review_packet(
            qqq_packet,
            link,
            project_root=ROOT,
            allowed_output_root=tmp_path,
        )
    assert target.read_text(encoding="utf-8") == "keep"

    with pytest.raises(ReviewPacketBuildError, match="immutable exports"):
        write_review_packet(
            qqq_packet,
            tmp_path / "new.json",
            project_root=ROOT,
            allowed_output_root=tmp_path,
            overwrite=True,
        )


@pytest.mark.parametrize(
    "bad",
    ["2026-10-20garbage", "2026-10-20T25:99:99", "2026-10-20/../../etc"],
)
def test_review_packet_rejects_truncated_dates(bad: str) -> None:
    with pytest.raises(ReviewPacketBuildError, match="explicit valid date"):
        build_independent_review_packet("QQQ", as_of=bad, project_root=ROOT)
    with pytest.raises(ValueError, match="explicit valid date"):
        reliability_evidence._parse_date(bad)
    with pytest.raises(ValueError, match="explicit valid date"):
        regime_stability_evidence._parse_date(bad)
