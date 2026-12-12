from pathlib import Path

import pytest

from src.app.deployment_config import get_uvicorn_bind


ROOT = Path(__file__).resolve().parents[1]


def test_explicit_loopback_bind_wins_when_port_is_set(monkeypatch):
    monkeypatch.setenv("PORT", "8123")
    monkeypatch.setenv("THESIQ_BIND_HOST", "127.0.0.1")
    assert get_uvicorn_bind() == ("127.0.0.1", 8123)


def test_invalid_bind_host_is_rejected(monkeypatch):
    monkeypatch.setenv("THESIQ_BIND_HOST", "example.com")
    with pytest.raises(ValueError, match="THESIQ_BIND_HOST"):
        get_uvicorn_bind()


def test_non_loopback_bind_requires_application_auth(monkeypatch):
    monkeypatch.setenv("THESIQ_BIND_HOST", "0.0.0.0")
    monkeypatch.setenv("THESIQ_AUTH_ENABLED", "false")
    monkeypatch.delenv("THESIQ_APP_PASSWORD", raising=False)
    with pytest.raises(ValueError, match="requires THESIQ_AUTH_ENABLED"):
        get_uvicorn_bind()

    monkeypatch.setenv("THESIQ_AUTH_ENABLED", "true")
    monkeypatch.setenv("THESIQ_APP_PASSWORD", "test-only-password")
    assert get_uvicorn_bind() == ("0.0.0.0", 8001)


def test_launcher_is_local_first_and_opens_standalone_route():
    script = (ROOT / "scripts/mac/thesisforge_app.sh").read_text(encoding="utf-8")
    assert 'BIND_HOST="${THESIQ_BIND_HOST:-127.0.0.1}"' in script
    assert 'THESIQ_BIND_HOST="$BIND_HOST"' in script
    assert "/app" in script
    assert "THESISFORGE_MAX_AGENT_CONCURRENCY" in script
    assert "--app=" in script

