"""TERMINAL-6 — optional HTTP Basic auth for private hosted deployment."""

from __future__ import annotations

import base64
import secrets
from typing import Any, Dict, List, Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from src.app.deployment_config import auth_enabled, auth_password_configured, get_app_env

PUBLIC_PATHS = frozenset({"/health", "/healthz", "/ready", "/openapi.json", "/docs", "/redoc"})
PROTECTED_PREFIXES = ("/terminal", "/app", "/research", "/api", "/webhook")


def get_app_password() -> str:
    return ""  # never expose via getter used externally; internal only below


def _password_from_env() -> str:
    import os

    return os.getenv("THESIQ_APP_PASSWORD", "").strip()


def verify_basic_authorization(value: str) -> bool:
    """Validate an HTTP Basic header against the configured operator password."""
    password = _password_from_env()
    if not password or not value.startswith("Basic "):
        return False
    try:
        decoded = base64.b64decode(value[6:], validate=True).decode("utf-8")
        _, supplied = decoded.split(":", 1)
    except (ValueError, UnicodeDecodeError):
        return False
    return secrets.compare_digest(supplied, password)


def is_protected_path(path: str) -> bool:
    if path in PUBLIC_PATHS:
        return False
    for prefix in PROTECTED_PREFIXES:
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def protected_routes_configured() -> List[str]:
    return list(PROTECTED_PREFIXES)


class ThesisIQAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        if not auth_enabled():
            return await call_next(request)
        path = request.url.path
        if not is_protected_path(path):
            return await call_next(request)
        password = _password_from_env()
        if not password:
            return JSONResponse(
                {"error": "Auth enabled but THESIQ_APP_PASSWORD not configured"},
                status_code=503,
            )
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Basic "):
            return JSONResponse(
                {"error": "Authentication required"},
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="ThesisIQ"'},
            )
        if not verify_basic_authorization(auth_header):
            return JSONResponse({"error": "Invalid credentials"}, status_code=401)
        return await call_next(request)


def install_auth_middleware(app) -> None:
    app.add_middleware(ThesisIQAuthMiddleware)


def run_auth_check() -> Dict[str, Any]:
    app_env = get_app_env()
    enabled = auth_enabled()
    pwd_ok = auth_password_configured()
    production_warning = app_env == "production" and not enabled

    blockers: List[str] = []
    if enabled and not pwd_ok:
        blockers.append("THESIQ_AUTH_ENABLED=true but THESIQ_APP_PASSWORD is missing")

    if blockers:
        status = "FAIL"
    elif production_warning:
        status = "WARNING"
    elif enabled and pwd_ok:
        status = "OK"
    else:
        status = "OK"

    return {
        "title": "ThesisIQ Auth Check",
        "status": status,
        "auth_enabled": enabled,
        "password_configured": pwd_ok,
        "protected_routes": protected_routes_configured(),
        "production_auth_disabled_warning": production_warning,
        "production_warning_message": (
            "APP_ENV=production with THESIQ_AUTH_ENABLED=false — enable auth before public URL"
            if production_warning
            else ""
        ),
        "blockers": blockers,
        "secrets_printed": False,
    }


def format_auth_check_console(report: Dict[str, Any]) -> str:
    lines = [
        f"\n🔐 AUTH CHECK — {report.get('status')}",
        f"  Auth enabled: {report.get('auth_enabled')}",
        f"  Password configured: {report.get('password_configured')}",
        f"  Protected routes: {', '.join(report.get('protected_routes') or [])}",
    ]
    if report.get("production_auth_disabled_warning"):
        lines.append(f"  ⚠️ {report.get('production_warning_message')}")
    for b in report.get("blockers") or []:
        lines.append(f"  ❌ {b}")
    return "\n".join(lines)
