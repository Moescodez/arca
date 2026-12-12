"""TERMINAL-6 — deployment environment configuration (never logs secrets)."""

from __future__ import annotations

import os
from typing import Literal

AppEnv = Literal["local", "production", "staging", "test"]


def _bool_env(name: str, default: bool = False) -> bool:
    val = os.getenv(name, str(default).lower()).strip().lower()
    return val in ("1", "true", "yes", "on")


def get_app_env() -> str:
    return os.getenv("APP_ENV", "local").strip().lower() or "local"


def auth_enabled() -> bool:
    return _bool_env("THESIQ_AUTH_ENABLED", False)


def auth_password_configured() -> bool:
    return bool(os.getenv("THESIQ_APP_PASSWORD", "").strip())


def scheduler_enabled() -> bool:
    return _bool_env("THESIQ_SCHEDULER_ENABLED", False)


def get_port(default: int = 8001) -> int:
    try:
        return int(os.getenv("PORT", str(default)))
    except (TypeError, ValueError):
        return default


def get_uvicorn_bind(default_port: int = 8001) -> tuple[str, int]:
    """Resolve a safe bind; non-loopback listeners require app authentication."""
    port = get_port(default_port)
    explicit_host = os.getenv("THESIQ_BIND_HOST", "").strip()
    allowed_hosts = {"127.0.0.1", "localhost", "0.0.0.0"}
    if explicit_host and explicit_host not in allowed_hosts:
        raise ValueError(
            "THESIQ_BIND_HOST must be 127.0.0.1, localhost, or 0.0.0.0"
        )
    host = explicit_host or ("0.0.0.0" if os.getenv("PORT") else "127.0.0.1")
    if host == "0.0.0.0" and (not auth_enabled() or not auth_password_configured()):
        raise ValueError(
            "THESIQ_BIND_HOST=0.0.0.0 requires THESIQ_AUTH_ENABLED=true "
            "and THESIQ_APP_PASSWORD"
        )
    return host, port
