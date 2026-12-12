"""The paper runtime is reachable without adding execution authority."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.app import paper_research_cli, workspace_routes
from src.app.trading_workspace import WorkspaceStore
from src.research import paper_status


def _audit(results=None):
    rows = list(results or [])
    return {
        "schema_version": "paper_research_audit_v1",
        "manifest_count": len(rows),
        "valid_count": sum(row.get("status") == "VALID_RESEARCH_ONLY" for row in rows),
        "invalid_count": sum(row.get("status") != "VALID_RESEARCH_ONLY" for row in rows),
        "results": rows,
        "research_only": True,
        "system_order_authority": False,
    }


def test_cli_audit_status_and_register_delegate_to_closed_runtime(tmp_path, monkeypatch):
    calls = []

    def fake_audit(*, paper_root):
        calls.append(("audit", paper_root))
        return _audit()

    def fake_status(manifest):
        calls.append(("status", manifest))
        return {"status": "VALID_RESEARCH_ONLY", "authority": {"system_order_authority": False}}

    def fake_register(shadow_manifest, **kwargs):
        calls.append(("register", shadow_manifest, kwargs))
        return {
            "status": {"status": "VALID_RESEARCH_ONLY"},
            "authority": {"system_order_authority": False},
        }

    monkeypatch.setattr(paper_research_cli.paper_runtime, "audit_paper_runtime", fake_audit)
    monkeypatch.setattr(paper_research_cli.paper_runtime, "status_paper_runtime", fake_status)
    monkeypatch.setattr(paper_research_cli.paper_runtime, "register_paper_runtime", fake_register)

    root = tmp_path / "paper"
    manifest = tmp_path / "paper.json"
    shadow = tmp_path / "shadow.json"
    assert paper_research_cli.dispatch_paper_research(
        ["audit", "--paper-root", str(root)]
    )["system_order_authority"] is False
    assert paper_research_cli.dispatch_paper_research(
        ["status", "--manifest", str(manifest)]
    )["status"] == "VALID_RESEARCH_ONLY"
    result = paper_research_cli.dispatch_paper_research(
        [
            "register",
            "--shadow-manifest",
            str(shadow),
            "--operator-id",
            "local-human",
            "--reason",
            "Begin a separate causal human-manual paper observation stage.",
            "--paper-root",
            str(root),
        ]
    )
    assert result["authority"]["system_order_authority"] is False
    assert calls[0] == ("audit", root)
    assert calls[1] == ("status", manifest)
    assert calls[2][0:2] == ("register", shadow)
    assert calls[2][2]["operator_id"] == "local-human"
    assert calls[2][2]["paper_root"] == root


def test_cli_exposes_manual_lifecycle_but_no_execution_command(tmp_path, monkeypatch):
    captured = {}

    def fake_prepare(manifest, **kwargs):
        captured.update(manifest=manifest, **kwargs)
        return {"event_type": "research_decision", "research_only": True}

    monkeypatch.setattr(
        paper_research_cli.paper_runtime,
        "prepare_research_decision",
        fake_prepare,
    )
    manifest = tmp_path / "paper.json"
    result = paper_research_cli.dispatch_paper_research(
        [
            "prepare",
            "--manifest",
            str(manifest),
            "--event-id",
            "decision:1",
            "--trade-id",
            "trade-1",
            "--observed-at",
            "2026-10-20T20:00:00+00:00",
            "--session-date",
            "2026-10-20",
            "--direction",
            "long",
            "--regime",
            "neutral",
            "--thesis",
            "VWAP reclaim with RSI and expanding relative volume.",
            "--signal-snapshot-sha256",
            "a" * 64,
            "--planned-entry",
            "100",
            "--invalidation",
            "95",
            "--target",
            "110",
            "--max-risk-r",
            "1",
        ]
    )
    assert result == {"event_type": "research_decision", "research_only": True}
    assert captured["manifest"] == manifest
    assert captured["planned_entry"] == 100.0
    assert captured["direction"] == "long"

    for forbidden in ("execute", "order", "connect-broker"):
        with pytest.raises(SystemExit):
            paper_research_cli.build_parser().parse_args([forbidden])


def test_status_builder_filters_ticker_and_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setattr(
        paper_status,
        "audit_paper_runtime",
        lambda **_: _audit(
            [
                {"ticker": "QQQ", "status": "VALID_RESEARCH_ONLY"},
                {"ticker": "AMD", "status": "VALID_RESEARCH_ONLY"},
            ]
        ),
    )
    payload = paper_status.build_paper_status("qqq", paper_root=tmp_path)
    assert payload["status"] == "VALID_RESEARCH_ONLY"
    assert payload["manifest_count"] == 1
    assert payload["provider_calls"] == payload["order_actions"] == 0
    assert payload["authority"]["research_only"] is True
    assert not any(
        value for key, value in payload["authority"].items() if key != "research_only"
    )

    monkeypatch.setattr(
        paper_status,
        "audit_paper_runtime",
        lambda **_: (_ for _ in ()).throw(ValueError("tampered ledger")),
    )
    failed = paper_status.build_paper_status("QQQ", paper_root=tmp_path)
    assert failed["status"] == "INVALID_FAIL_CLOSED"
    assert failed["error"] == "tampered ledger"


def test_both_get_routes_are_read_only(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace_routes, "ROOT", tmp_path)
    monkeypatch.setattr(
        workspace_routes, "store", WorkspaceStore(tmp_path / "workspace.sqlite")
    )
    monkeypatch.setattr(paper_status, "audit_paper_runtime", lambda **_: _audit())

    local_app = FastAPI()
    local_app.include_router(workspace_routes.router)
    workspace_client = TestClient(local_app)
    workspace_payload = workspace_client.get(
        "/api/workspace/paper-status/QQQ"
    ).json()
    assert workspace_payload["status"] == "NOT_REGISTERED"
    assert workspace_payload["read_only"] is True
    assert workspace_payload["work_started"] is False
    assert not (tmp_path / "data" / "research" / "paper").exists()

    from src.webhook_server import app

    monkeypatch.setenv("THESIQ_AUTH_ENABLED", "false")
    research_payload = TestClient(app).get(
        "/api/research/paper-status/QQQ"
    ).json()
    assert research_payload["status"] == "NOT_REGISTERED"
    assert research_payload["provider_calls"] == 0
    assert research_payload["order_actions"] == 0
