"""TERMINAL-6 — private deployment, auth, storage, Docker, scheduler tests."""

from __future__ import annotations

import io
import os
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]

FORBIDDEN = ("buy now", "sell now", "trade now", "place order", "robinhood execution")


@pytest.fixture
def client():
    from src.webhook_server import app

    return TestClient(app)


class TestHealthEndpoints:
    def test_health_ok_without_auth(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json().get("status") == "ok"

    def test_healthz_ok_without_auth(self, client):
        resp = client.get("/healthz")
        assert resp.status_code == 200
        assert resp.json().get("probe") == "healthz"

    def test_ready_returns_json(self, client):
        resp = client.get("/ready")
        assert resp.status_code in (200, 503)
        data = resp.json()
        assert "ready" in data
        assert "optional_providers" in data


class TestAuth:
    def test_research_accessible_when_auth_disabled(self, client):
        with patch.dict(os.environ, {"THESIQ_AUTH_ENABLED": "false"}, clear=False):
            from src.webhook_server import app
            from src.app.auth import install_auth_middleware

            # middleware already installed; env read per request
            c = TestClient(app)
            resp = c.get("/research")
            assert resp.status_code == 200

    def test_protected_route_requires_auth_when_enabled(self, client):
        with patch.dict(
            os.environ,
            {"THESIQ_AUTH_ENABLED": "true", "THESIQ_APP_PASSWORD": "test-secret-123"},
            clear=False,
        ):
            resp = client.get("/research")
            assert resp.status_code == 401

    def test_auth_check_never_prints_password(self):
        from src.app.auth import format_auth_check_console, run_auth_check

        with patch.dict(
            os.environ,
            {"THESIQ_AUTH_ENABLED": "true", "THESIQ_APP_PASSWORD": "super-secret-pw"},
            clear=False,
        ):
            buf = io.StringIO()
            with redirect_stdout(buf):
                report = run_auth_check()
                print(format_auth_check_console(report))
        out = buf.getvalue()
        assert "super-secret-pw" not in out
        assert report.get("secrets_printed") is False


class TestStorage:
    def test_storage_check_temp_dirs(self, tmp_path):
        from src.app.storage import run_storage_check

        with patch.dict(
            os.environ,
            {
                "THESIQ_DATA_DIR": str(tmp_path / "data"),
                "THESIQ_REPORTS_DIR": str(tmp_path / "reports"),
                "THESIQ_LOGS_DIR": str(tmp_path / "logs"),
                "THESIQ_CACHE_DIR": str(tmp_path / "cache"),
            },
            clear=False,
        ):
            report = run_storage_check()
        assert report.get("status") in ("OK", "WARNING")


class TestDockerCheck:
    def test_docker_check_files_exist(self):
        from src.app.docker_check import run_docker_check

        report = run_docker_check()
        assert report.get("status") in ("OK", "WARNING")
        assert (ROOT / "Dockerfile").exists()
        assert (ROOT / ".dockerignore").exists()

    def test_dockerignore_excludes_env_and_data(self):
        text = (ROOT / ".dockerignore").read_text(encoding="utf-8")
        assert ".env" in text
        assert "data/" in text


class TestScheduler:
    def test_scheduler_disabled_by_default(self):
        from src.app.scheduler import get_scheduler_status

        with patch.dict(os.environ, {"THESIQ_SCHEDULER_ENABLED": "false"}, clear=False):
            status = get_scheduler_status()
        assert status.get("enabled") is False

    def test_scheduler_run_once_skipped_when_disabled(self):
        from src.app.scheduler import run_scheduler_once

        with patch.dict(os.environ, {"THESIQ_SCHEDULER_ENABLED": "false"}, clear=False):
            result = run_scheduler_once(safe=True)
        assert result.get("status") == "SKIPPED"
        assert result.get("heavy_scans_run") is False


class TestDeploymentReadiness:
    def test_deployment_readiness_report_creates_files(self, tmp_path):
        from src.app.deployment_health import run_deployment_readiness_report

        with patch("src.app.deployment_health.REPORTS", tmp_path):
            payload = run_deployment_readiness_report()
        assert payload.get("readiness_label") in (
            "READY_FOR_PRIVATE_DEPLOYMENT",
            "READY_WITH_WARNINGS",
            "NOT_READY",
        )
        paths = payload.get("report_paths") or {}
        assert Path(paths["json"]).exists()


class TestDocsAndSafety:
    @pytest.mark.parametrize(
        "rel",
        [
            "docs/PRIVATE_DEPLOYMENT_RUNBOOK.md",
            "deploy/README.md",
            "Dockerfile",
            ".dockerignore",
            ".env.example",
        ],
    )
    def test_deployment_docs_exist(self, rel):
        assert (ROOT / rel).exists()

    def test_no_forbidden_trading_language_in_readme(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8").lower()
        for phrase in FORBIDDEN:
            if phrase == "place order":
                assert phrase not in text.replace("does not place orders", "")
            else:
                assert phrase not in text

    def test_no_broker_execution_module(self):
        assert not (ROOT / "src" / "broker").exists()
        assert not (ROOT / "src" / "execution").exists()
