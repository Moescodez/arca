"""Arca Command Portal server: Python standard library only, 127.0.0.1 only.

- Binds the loopback address; a request from any other peer, carrying proxy headers, or with a Host header that is not
  this loopback address and port is refused (blocks DNS rebinding).
- GET serves a fixed whitelist of static files from src/portal/ui and the read-only JSON endpoints of
  src/portal/collect.py. No path parameter reaches the filesystem.
- v2.1: POST reaches exactly three actions (src/portal/actions.py): /api/desk/log, /api/desk/size, /api/desk/fetch.
  Every POST must carry Origin = this loopback origin, Sec-Fetch-Site = same-origin when the browser sends it,
  Content-Type application/json, and the per-start X-Arca-Token from GET /api/session (same-origin readable only: no
  CORS header is ever sent). The body is capped. Any other method or path is refused.
- The server itself makes no outbound call. Errors return the exception type or the action's own reason, never a path.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from src.portal import collect as C
from src.portal.actions import ActionError, Actions

UI = Path(__file__).resolve().parent / "ui"
STATIC = {"/": ("index.html", "text/html; charset=utf-8"), "/index.html": ("index.html", "text/html; charset=utf-8"),
          "/static/app.js": ("app.js", "text/javascript; charset=utf-8"), "/static/app.css": ("app.css", "text/css; charset=utf-8"),
          "/static/arca.svg": ("arca.svg", "image/svg+xml")}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "frame-ancestors 'self' vscode-webview:; base-uri 'none'; form-action 'none'")
PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-host", "forwarded", "x-real-ip")
LOOPBACK = {"127.0.0.1", "::1"}


POST_ROUTES = ("/api/desk/log", "/api/desk/size", "/api/desk/fetch")
ACTION_GETS = ("/api/session", "/api/desk/fetch-status")


def make_handler(reader: C.Reader, port: int, endpoints: Optional[Dict[str, Callable[[C.Reader], Any]]] = None,
                 actions: Optional[Actions] = None):
    eps = endpoints or C.ENDPOINTS
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    act = actions or Actions()
    max_body = int(act.acfg["max_body_bytes"])

    class Handler(BaseHTTPRequestHandler):
        server_version = "ArcaPortal/" + C.VERSION
        sys_version = ""

        def log_message(self, fmt: str, *args: Any) -> None:     # quiet: nothing is logged to disk
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code: int, obj: Any) -> None:
            self._send(code, json.dumps(obj, default=str, separators=(",", ":")).encode(), "application/json; charset=utf-8")

        def _refusal(self) -> Optional[Tuple[int, str]]:
            if self.client_address[0] not in LOOPBACK:
                return 403, "non-loopback peer"
            if any(h in self.headers for h in PROXY_HEADERS):
                return 403, "proxy headers"
            if (self.headers.get("Host") or "") not in hosts:
                return 403, "unexpected Host header"
            return None

        def do_GET(self) -> None:  # noqa: N802
            refused = self._refusal()
            if refused:
                return self._json(refused[0], {"error": "refused", "reason": refused[1]})
            path = self.path.split("?", 1)[0]
            if path == "/api/session":
                return self._json(200, act.session())
            if path == "/api/desk/fetch-status":
                return self._json(200, act.runner.status())
            if path in STATIC:
                name, ctype = STATIC[path]
                return self._send(200, (UI / name).read_bytes(), ctype)
            fn = eps.get(path)
            if fn is None:
                return self._json(404, {"error": "not found"})
            try:
                return self._json(200, fn(reader))
            except Exception as exc:                          # type only: never a path, a value or a key
                return self._json(500, {"error": type(exc).__name__})

        do_HEAD = do_GET

        def _csrf(self) -> Optional[str]:
            if (self.headers.get("Origin") or "") not in origins:
                return "Origin is not this portal"
            site = self.headers.get("Sec-Fetch-Site")
            if site is not None and site != "same-origin":
                return "cross-site request"
            if not (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() == "application/json":
                return "Content-Type must be application/json"
            if not act.valid_token(self.headers.get("X-Arca-Token")):
                return "missing or wrong session token"
            return None

        def _body(self) -> Dict[str, Any]:
            try:
                n = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                raise ActionError(400, "bad Content-Length") from None
            if n <= 0 or n > max_body:
                raise ActionError(413 if n > max_body else 400, f"body must be 1..{max_body} bytes")
            try:
                obj = json.loads(self.rfile.read(n).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise ActionError(400, "body is not JSON") from None
            if not isinstance(obj, dict):
                raise ActionError(400, "body must be a JSON object")
            return obj

        def do_POST(self) -> None:  # noqa: N802
            refused = self._refusal()
            if refused:
                return self._json(refused[0], {"error": "refused", "reason": refused[1]})
            path = self.path.split("?", 1)[0]
            if path not in POST_ROUTES:
                return self._not_allowed()
            bad = self._csrf()
            if bad:
                return self._json(403, {"error": "refused", "reason": bad})
            try:
                body = self._body()
                if path == "/api/desk/log":
                    return self._json(200, act.log(body))
                if path == "/api/desk/size":
                    return self._json(200, act.size(body))
                return self._json(202, act.runner.start(body.get("mode")))
            except ActionError as exc:
                return self._json(exc.status, {"error": "rejected", "reason": exc.reason})
            except Exception as exc:                          # type only: never a path, a value or a key
                return self._json(500, {"error": type(exc).__name__})

        def _not_allowed(self) -> None:
            self._json(405, {"error": "method not allowed: GET, or POST to /api/desk/log | size | fetch"})

        do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _not_allowed

    return Handler


def serve(port: int, reader: Optional[C.Reader] = None, host: str = "127.0.0.1",
          actions: Optional[Actions] = None) -> ThreadingHTTPServer:
    if host not in LOOPBACK:
        raise ValueError("the portal binds the loopback address only")
    srv = ThreadingHTTPServer((host, port), make_handler(reader or C.Reader(), port, actions=actions))
    srv.daemon_threads = True
    return srv


def serve_in_thread(port: int, reader: Optional[C.Reader] = None) -> Tuple[ThreadingHTTPServer, threading.Thread]:
    srv = serve(port, reader)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, t
