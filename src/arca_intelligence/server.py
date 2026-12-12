"""Arca Intelligence server. Loopback only.

    OMP_NUM_THREADS=1 .venv/bin/python -m src.arca_intelligence.server

Serves the built UI from apps/arca-intelligence/dist when present, the `/api/arca/v1` contract,
the existing historical replay router unchanged, and the gold (MGC) replay router.

Two loopback listeners, one process:
- 127.0.0.1:8710, the Mac's own port (full local use).
- 127.0.0.1:8711, the only port a private proxy (Tailscale Serve) may point at. Every request on it is REMOTE, whatever
  its headers, so a proxy mode that adds no headers fails closed instead of inheriting local trust.
Nothing listens beyond loopback. A request is also remote on 8710 if it carries proxy headers.

Remote policy (`remote_refusal`), an allowlist:
- GET or HEAD only; a Funnel (public) request is refused outright;
- a private-network identity (Tailscale-User-Login) that is on the owner's allowlist: ARCA_REMOTE_LOGINS or
  ~/.config/arca/remote_logins. With no allowlist configured, every remote request is refused (fail closed);
- only the app shell (/, /index.html, /manifest.webmanifest, /sw.js, /icons/*, /assets/* except source maps) and the
  read-only /api/arca/v1 contract, minus /history (it builds an on-disk cache) and /system (it runs git).
Every request must name an expected Host (loopback, *.ts.net), which defeats DNS rebinding.
API responses, including errors, are Cache-Control: no-store, so no browser or service worker keeps trading records.
"""
from __future__ import annotations

import logging
import mimetypes
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from src.arca_intelligence import API_VERSION
from src.arca_intelligence.api import router

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "apps/arca-intelligence/dist"
LOCAL_PORT, REMOTE_PORT = 8710, 8711
LOOPBACK = {"127.0.0.1", "::1", "testclient"}            # testclient: FastAPI's TestClient peer
PROXY_HEADERS = ("tailscale-user-login", "tailscale-funnel-request", "x-forwarded-for", "x-forwarded-host", "forwarded",
                 "x-real-ip")
# Expected Host values. testserver is TestClient's default host: a single-label name nobody can register publicly.
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "::1", "*.ts.net", "testserver"]
REMOTE_API = "/api/arca/v1/"
REMOTE_API_EXCLUDED = ("/api/arca/v1/history/", "/api/arca/v1/system")
REMOTE_SHELL = {"/", "/index.html", "/manifest.webmanifest", "/sw.js"}
REMOTE_STATIC = ("/icons/", "/assets/")
LOGINS_FILE = Path.home() / ".config/arca/remote_logins"
SHELL_NO_CACHE = {"", "index.html", "sw.js", "manifest.webmanifest"}
mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("text/javascript", ".js")
log = logging.getLogger("arca.server")


def is_remote(client_host: str | None, headers, server_port: int | None = None) -> bool:
    """On the remote port; or proxied (proxy headers); or, should the bind ever change, from a non-loopback peer."""
    return server_port == REMOTE_PORT or (client_host or "") not in LOOPBACK or any(h in headers for h in PROXY_HEADERS)


def remote_refusal(method: str, path: str, headers, allowed_logins: set[str]) -> tuple[int, str, str] | None:
    """None if a remote request may proceed, else (status, code, message). Read-only by construction; allowlist."""
    if method not in ("GET", "HEAD"):
        return 403, "READ_ONLY_REMOTE", "Remote access is read-only."
    if "tailscale-funnel-request" in headers:
        return 403, "PUBLIC_ACCESS_REFUSED", "Arca is never served publicly."
    login = (headers.get("tailscale-user-login") or "").strip().lower()
    if not login:
        return 403, "IDENTITY_REQUIRED", "Remote access needs an authenticated private-network identity."
    if not allowed_logins:
        return 403, "REMOTE_NOT_CONFIGURED", "Remote access has no allowed identity configured."
    if login not in allowed_logins:
        return 403, "NOT_ALLOWED", "This identity is not allowed."
    if path.startswith(REMOTE_API):
        if path.startswith(REMOTE_API_EXCLUDED):
            return 403, "NOT_AVAILABLE_REMOTELY", "This view is available on the Mac only."
        return None
    if path in REMOTE_SHELL or (path.startswith(REMOTE_STATIC) and not path.endswith(".map")):
        return None
    return 403, "NOT_AVAILABLE_REMOTELY", "Only the Arca app and its read-only contract are available remotely."


def allowed_logins() -> set[str]:
    names = {x.strip().lower() for x in os.environ.get("ARCA_REMOTE_LOGINS", "").split(",") if x.strip()}
    try:
        names |= {x.strip().lower() for x in LOGINS_FILE.read_text().splitlines() if x.strip() and not x.startswith("#")}
    except OSError:
        pass
    return names


def _no_store(response):
    response.headers["Cache-Control"] = "no-store"
    return response


def create_app() -> FastAPI:
    app = FastAPI(title="Arca Intelligence", version=API_VERSION, docs_url="/api/arca/docs", openapi_url="/api/arca/openapi.json",
                  redoc_url=None, swagger_ui_oauth2_redirect_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        server = request.scope.get("server") or (None, None)
        if is_remote(request.client.host if request.client else None, request.headers, server[1]):
            refused = remote_refusal(request.method, path, request.headers, allowed_logins())
            if refused:
                status, code, message = refused
                return _no_store(JSONResponse({"detail": {"code": code, "message": message}}, status_code=status))
        try:
            response = await call_next(request)
        except Exception:                                   # never leak a trace or a cacheable error
            log.exception("unhandled error on %s", path)
            return _no_store(JSONResponse({"detail": {"code": "INTERNAL_ERROR", "message": "Internal error"}}, status_code=500))
        if path.startswith("/api/"):
            _no_store(response)
        elif path.lstrip("/") in SHELL_NO_CACHE or "." not in path.rsplit("/", 1)[-1]:
            response.headers["Cache-Control"] = "no-cache"
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)
    app.include_router(router)
    from src.app.replay_routes import router as replay_router
    app.include_router(replay_router)
    from src.app.gold_replay_routes import router as gold_replay_router
    app.include_router(gold_replay_router)

    if DIST.exists():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                return JSONResponse({"detail": "Not found"}, status_code=404)
            try:
                candidate = (DIST / path).resolve()
                if path and candidate.is_file() and candidate.is_relative_to(DIST.resolve()):
                    return FileResponse(candidate)
            except (ValueError, OSError):                  # e.g. an embedded NUL byte
                pass
            return FileResponse(DIST / "index.html")
    return app


app = create_app()


def serve() -> None:
    """Both loopback listeners in one process: 8710 for the Mac, 8711 for a private proxy (always treated as remote)."""
    import socket

    import uvicorn
    local = int(os.environ.get("ARCA_INTELLIGENCE_PORT", str(LOCAL_PORT)))
    sockets = []
    for port in (local, REMOTE_PORT):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen(2048)
        sock.set_inheritable(True)
        sockets.append(sock)
    import threading

    from src.arca_intelligence import overview
    threading.Thread(target=overview.warm, name="arca-brief-warm", daemon=True).start()   # first Today screen without the cold wait
    uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=local, log_level="info")).run(sockets=sockets)


if __name__ == "__main__":
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    serve()
