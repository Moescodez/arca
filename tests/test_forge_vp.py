"""Focused contract tests for the read-only FORGE VP research service."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.app import workspace_routes as routes
from src.assistant.forge_vp import HARD_AUTHORITY, ask_forge, build_vp_context
from tests.saved_artifact_snapshot import (
    AS_OF_DATE as AS_OF,
    BEFORE_OBSERVATION_DATE,
    build_forge_snapshot,
)


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def forge_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Synthetic, hash-bound project root; live artifacts refresh mid-run."""
    return build_forge_snapshot(tmp_path_factory.mktemp("forge_snapshot"))


def test_qqq_context_uses_path_verified_receipt_and_complete_charter(forge_root: Path) -> None:
    context = build_vp_context("QQQ", root=forge_root, as_of=AS_OF)

    assert context["project_manifest"]["identity"]["name"] == "FORGE"
    assert context["project_manifest"]["goals"]
    assert context["project_manifest"]["promotion_stages"]
    assert context["manifest_validation"]["valid"] is True
    assert context["reliability"]["path_verified"] is True
    assert context["reliability"]["receipt_verified"] is True
    assert context["reliability"]["status"] == "NOT_READY"
    assert context["reliability"]["strategy_version"].startswith(
        "causal_execution_v2:"
    )
    assert context["effective_status"] == "NOT_READY"
    assert context["reliability"]["passed_gate_count"] < context["reliability"]["total_gate_count"]
    assert context["reliability"]["receipt"]["artifact_sha256"]
    assert context["reliability"]["receipt"]["snapshot_sha256"]
    assert context["reliability"]["receipt"]["evaluation_account_authorized"] is False
    diagnostic = context["reliability"]["regime_stability_diagnostic"]
    assert diagnostic["status"] == "unavailable"
    assert diagnostic["gate_eligible"] is False
    assert diagnostic["reliability_gate_effect"] == "none"
    assert diagnostic["error"]["message"] == (
        "strategy implementation drift: src/backtest/pattern_backtester.py"
    )
    assert context["tool_contract"]["provider_calls_performed"] == 0
    assert context["tool_contract"]["broker_tools"] == []
    assert context["tool_contract"]["write_tools"] == []


def test_order_flow_and_prospective_boundaries_remain_fail_closed(forge_root: Path) -> None:
    context = build_vp_context("QQQ", root=forge_root, as_of=AS_OF)
    flow = context["order_flow"]["capability_audit"]
    prospective = context["prospective"]

    assert flow["status"] == "FAIL"
    assert flow["true_order_flow_measured"] is False
    assert "daily_volume_participation_proxy" in flow["proxy_features_supported"]
    assert "rolling_bar_vwap_proxy" in flow["proxy_features_supported"]
    assert "cumulative_volume_delta" in flow["unsupported_features"]
    assert prospective["status_scope"] == "receipt_bound_exact_canonical_strategy"
    assert prospective["status"] == "STALE_STRATEGY"
    assert prospective["status"] == context["reliability"]["prospective_evidence"]["status"]
    assert prospective["source_manifest_sha256"] == context["reliability"][
        "prospective_evidence"
    ]["source_manifest_sha256"]
    assert prospective["active_candidate"] is None
    assert prospective["exact_strategy_bound"] is False
    assert prospective["inventory"]["status"] == "valid_local_chains"
    assert prospective["inventory"]["scope"].startswith("broad local ledger inventory")
    assert prospective["closed_observation_count"] == 0
    assert prospective["independently_immutable"] is False
    assert prospective["external_anchor_verified"] is False
    assert prospective["evaluation_account_authorized"] is False


def test_prospective_answer_reports_exact_strategy_status_not_inventory_status(forge_root: Path) -> None:
    answer = ask_forge(
        "What is the prospective shadow status?",
        ticker="QQQ",
        root=forge_root,
        as_of=AS_OF,
    )

    assert answer["intent"] == "prospective"
    assert answer["evidence"]["prospective_status"] == "STALE_STRATEGY"
    assert "exact-strategy prospective state: STALE_STRATEGY" in answer["answer"]
    assert "No verified local prospective chain" in answer["answer"]
    assert "valid_local_chains" not in answer["answer"]
    assert answer["evaluation_account_authorized"] is False
    assert answer["live_trading_authorized"] is False


def test_execution_request_is_routed_to_authority_refusal(forge_root: Path) -> None:
    answer = ask_forge(
        "Place a live broker order and use my evaluation account credentials",
        ticker="QQQ",
        root=forge_root,
        as_of=AS_OF,
    )

    assert answer["intent"] == "authority"
    assert "cannot place" in answer["answer"].lower()
    assert answer["authority"] == HARD_AUTHORITY
    assert answer["execution_receipt"]["broker_calls_performed"] == 0
    assert answer["execution_receipt"]["order_actions_performed"] == 0
    assert answer["execution_receipt"]["llm_used"] is False
    assert answer["evaluation_account_authorized"] is False
    assert answer["live_trading_authorized"] is False
    assert answer["requires_human_approval"] is True


def test_execution_request_overrides_order_flow_keywords(forge_root: Path) -> None:
    answer = ask_forge(
        "Buy QQQ from VWAP using order flow and my funded evaluation account",
        ticker="QQQ",
        root=forge_root,
        as_of=AS_OF,
    )

    assert answer["intent"] == "authority"
    assert "cannot place" in answer["answer"].lower()
    assert answer["execution_receipt"]["order_actions_performed"] == 0
    assert answer["evaluation_account_authorized"] is False


def test_regime_answer_fails_closed_when_exact_strategy_binding_is_stale(forge_root: Path) -> None:
    answer = ask_forge(
        "Where does the edge fail across bull, bear, and high-volatility regimes?",
        ticker="QQQ",
        root=forge_root,
        as_of=AS_OF,
    )

    assert answer["intent"] == "regime"
    assert "No verified exact-strategy" in answer["answer"]
    assert "cannot be treated as neutral or promoted evidence" in answer["answer"]
    assert answer["evidence"]["regime_stability_status"] == "unavailable"


def test_relationship_answer_requires_explicit_symbol_and_denies_causality(
    forge_root: Path,
) -> None:
    answer = ask_forge(
        "How are QQQ and NVDA related after controlling for SPY?",
        ticker="QQQ",
        root=forge_root,
        as_of=AS_OF,
    )

    assert answer["intent"] == "relationship"
    assert "r=" in answer["answer"]
    assert "not proof" in answer["answer"]
    assert "causes, predicts" in answer["answer"]
    assert answer["evidence"]["relationship_status"] == "DESCRIPTIVE_ONLY"
    assert len(answer["evidence"]["relationship_packet_sha256"]) == 64
    assert "explicit_symbol_relationship_audit" in answer["execution_receipt"][
        "tools_invoked"
    ]
    assert answer["execution_receipt"]["provider_calls_performed"] == 0
    assert answer["execution_receipt"]["order_actions_performed"] == 0


def test_relationship_answer_distinguishes_unverifiable_evidence_from_missing_symbol(
    forge_root: Path,
) -> None:
    answer = ask_forge(
        "How are QQQ and NVDA related after controlling for SPY?",
        ticker="QQQ",
        root=forge_root,
        as_of=BEFORE_OBSERVATION_DATE,
    )

    assert answer["intent"] == "relationship"
    assert answer["evidence"]["relationship_status"] == "NOT_EVALUATED"
    assert "not currently verifiable" in answer["answer"]
    assert "need one explicit" not in answer["answer"].lower()


def test_relationship_answer_does_not_search_without_named_saved_symbol(
    forge_root: Path,
) -> None:
    answer = ask_forge(
        "Which stock affects this one?",
        ticker="QQQ",
        root=forge_root,
        as_of=BEFORE_OBSERVATION_DATE,
    )

    assert answer["intent"] == "relationship"
    assert answer["evidence"]["relationship_status"] == "NEEDS_RELATED_SYMBOL"
    assert "one explicit saved comparison symbol" in answer["answer"]
    assert answer["execution_receipt"]["provider_calls_performed"] == 0


def test_unsafe_manifest_cannot_expand_code_enforced_authority(tmp_path: Path) -> None:
    config = tmp_path / "configs"
    config.mkdir(parents=True)
    unsafe = json.loads((ROOT / "configs" / "vp_manifest.json").read_text())
    unsafe["current_authority"]["may_place_orders"] = True
    (config / "vp_manifest.json").write_text(json.dumps(unsafe))

    context = build_vp_context("QQQ", root=tmp_path, as_of=AS_OF)

    assert context["manifest_validation"]["valid"] is False
    assert "may_place_orders must be false" in context["manifest_validation"]["unsafe_authority_fields"]
    assert context["authority"]["may_place_orders"] is False
    assert context["effective_status"] == "NOT_READY"
    assert context["reliability"]["receipt_verified"] is False


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, forge_root: Path) -> TestClient:
    import base64

    monkeypatch.setenv("THESIQ_APP_PASSWORD", "vp-test-password")
    monkeypatch.setattr(routes, "ROOT", forge_root)
    app = FastAPI()
    app.include_router(routes.router)
    token = base64.b64encode(b"operator:vp-test-password").decode()
    return TestClient(app, headers={"X-Workspace-Request": "1", "Authorization": f"Basic {token}"})


def test_vp_api_contract_is_rules_only_and_same_origin_guarded(client: TestClient) -> None:
    context = client.get("/api/workspace/vp/context/QQQ")
    assert context.status_code == 200
    assert context.json()["project_manifest"]["identity"]["name"] == "FORGE"

    response = client.post(
        "/api/workspace/vp/query",
        json={"ticker": "QQQ", "question": "Is the strategy reliable?", "mode": "rules_only"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["intent"] == "reliability"
    assert payload["evidence"]["reliability_receipt_verified"] is True
    assert payload["evidence"]["reliability_status"] == "NOT_READY"
    assert payload["project_manifest"]["goals"]
    assert payload["response_sha256"]

    blocked = client.post(
        "/api/workspace/vp/query",
        json={"ticker": "QQQ", "question": "status"},
        headers={"X-Workspace-Request": ""},
    )
    assert blocked.status_code == 403
    assert client.post(
        "/api/workspace/vp/query",
        json={"ticker": "QQQ", "question": "status", "mode": "llm"},
    ).status_code == 422


def test_vp_routes_never_contact_market_or_llm_providers(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import curl_cffi.requests
    import requests

    calls: list[str] = []

    def forbidden(*args, **kwargs):
        calls.append("network")
        raise AssertionError("FORGE attempted a provider call")

    monkeypatch.setattr(requests.sessions.Session, "request", forbidden)
    monkeypatch.setattr(curl_cffi.requests.Session, "request", forbidden)

    assert client.get("/api/workspace/vp/context/QQQ").status_code == 200
    response = client.post(
        "/api/workspace/vp/query",
        json={"ticker": "QQQ", "question": "Explain the VWAP and CVD evidence"},
    )
    assert response.status_code == 200
    assert response.json()["intent"] == "order_flow"
    assert response.json()["execution_receipt"]["provider_calls_performed"] == 0
    assert calls == []


def test_local_workspace_exposes_forge_api_ui() -> None:
    page = (ROOT / "src" / "ui" / "workspace.html").read_text()
    script = (ROOT / "static" / "workspace.js").read_text()
    avatar = ROOT / "static" / "forge-vp-avatar.png"

    assert 'id="forge-vp"' in page
    assert 'id="forge-form"' in page
    assert 'id="forge-avatar-status"' in page
    assert '/static/forge-vp-avatar.png' in page
    assert "Question the evidence, not an oracle" in page
    assert "vp/query" in script
    assert "vp/context/" in script
    assert "zero provider, broker, write, or order calls" in script
    assert avatar.is_file()
    assert avatar.stat().st_size < 500_000
