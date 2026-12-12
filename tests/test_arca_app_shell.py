"""Installable app shell: remote read-only guard, cache headers, PWA manifest and service worker, Mac launcher bundle."""
from __future__ import annotations

import json
import plistlib
import re
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from src.arca_intelligence import server

ROOT = Path(__file__).resolve().parents[1]
needs_zsh = pytest.mark.skipif(not Path("/bin/zsh").exists(), reason="macOS launcher scripts need /bin/zsh")
APP = ROOT / "apps/arca-intelligence"
REMOTE = {"X-Forwarded-For": "100.64.0.7", "Tailscale-User-Login": "owner@example.test"}


OWNER = {"owner@example.test"}


@pytest.fixture
def allowlist(monkeypatch, tmp_path):
    """The owner's login allowed; no file outside the test."""
    monkeypatch.setattr(server, "LOGINS_FILE", tmp_path / "remote_logins")
    monkeypatch.setenv("ARCA_REMOTE_LOGINS", "owner@example.test")


def test_remote_detection():
    assert not server.is_remote("127.0.0.1", {})
    assert server.is_remote("127.0.0.1", {"x-forwarded-for": "100.64.0.7"})
    assert server.is_remote("127.0.0.1", {"tailscale-user-login": "x"})
    assert server.is_remote("100.64.0.7", {})
    assert server.is_remote("127.0.0.1", {}, server_port=server.REMOTE_PORT)       # the proxy port is always remote
    assert not server.is_remote("127.0.0.1", {}, server_port=server.LOCAL_PORT)


@pytest.mark.parametrize("method,path,headers,code", [
    ("POST", "/api/arca/v1/health", {"tailscale-user-login": "owner@example.test"}, "READ_ONLY_REMOTE"),
    ("PUT", "/", {"tailscale-user-login": "owner@example.test"}, "READ_ONLY_REMOTE"),
    ("GET", "/api/arca/v1/health", {}, "IDENTITY_REQUIRED"),
    ("GET", "/api/arca/v1/health", {"tailscale-user-login": "owner@example.test", "tailscale-funnel-request": "?1"}, "PUBLIC_ACCESS_REFUSED"),
    ("GET", "/api/arca/v1/health", {"tailscale-user-login": "someone@else.test"}, "NOT_ALLOWED"),
    ("GET", "/api/arca/docs", {"tailscale-user-login": "owner@example.test"}, "NOT_AVAILABLE_REMOTELY"),
    ("GET", "/api/arca/openapi.json", {"tailscale-user-login": "owner@example.test"}, "NOT_AVAILABLE_REMOTELY"),
    ("GET", "/api/futures-research/replay/sessions", {"tailscale-user-login": "owner@example.test"}, "NOT_AVAILABLE_REMOTELY"),
    ("GET", "/api/gold-research/replay", {"tailscale-user-login": "owner@example.test"}, "NOT_AVAILABLE_REMOTELY"),
    ("GET", "/research/futures/replay", {"tailscale-user-login": "owner@example.test"}, "NOT_AVAILABLE_REMOTELY"),
    ("GET", "/research/futures/intelligence/report", {"tailscale-user-login": "owner@example.test"}, "NOT_AVAILABLE_REMOTELY"),
    ("GET", "/redoc", {"tailscale-user-login": "owner@example.test"}, "NOT_AVAILABLE_REMOTELY"),
    ("GET", "/assets/index-abc.js.map", {"tailscale-user-login": "owner@example.test"}, "NOT_AVAILABLE_REMOTELY"),
    ("GET", "/api/arca/v1/history/frame", {"tailscale-user-login": "owner@example.test"}, "NOT_AVAILABLE_REMOTELY"),
    ("GET", "/api/arca/v1/system", {"tailscale-user-login": "owner@example.test"}, "NOT_AVAILABLE_REMOTELY"),
])
def test_remote_refusals(method, path, headers, code):
    assert server.remote_refusal(method, path, headers, OWNER)[1] == code


def test_remote_allowlist_paths_and_fail_closed():
    ok = {"tailscale-user-login": "Owner@Example.test"}
    for path in ("/", "/index.html", "/manifest.webmanifest", "/sw.js", "/icons/icon-192.png", "/assets/index-abc.js",
                 "/api/arca/v1/paper/catalog", "/api/arca/v1/experiments/summary", "/api/arca/v1/decisions/list"):
        assert server.remote_refusal("GET", path, ok, OWNER) is None, path
    assert server.remote_refusal("HEAD", "/", ok, OWNER) is None
    assert server.remote_refusal("GET", "/", ok, set())[1] == "REMOTE_NOT_CONFIGURED"   # no allowlist: refuse everything


def test_http_guard_and_headers(allowlist):
    client = TestClient(server.create_app())
    local = client.get("/api/arca/v1/health")
    assert local.status_code == 200 and local.json()["read_only"] is True
    assert local.headers["cache-control"] == "no-store" and local.headers["x-content-type-options"] == "nosniff"
    remote = client.get("/api/arca/v1/health", headers=REMOTE)
    assert remote.status_code == 200 and remote.headers["cache-control"] == "no-store"
    assert client.get("/api/arca/v1/health", headers={"X-Forwarded-For": "100.64.0.7"}).status_code == 403
    assert client.get("/api/arca/v1/health", headers={**REMOTE, "Tailscale-User-Login": "intruder@example.test"}).status_code == 403
    assert client.post("/api/arca/v1/health", headers=REMOTE).status_code == 403
    assert client.get("/api/arca/docs", headers=REMOTE).status_code == 403
    assert client.get("/research/futures/replay", headers=REMOTE).status_code == 403
    assert client.get("/api/arca/docs").status_code == 200                       # local development keeps the docs
    assert client.get("/redoc").status_code != 200 or "redoc" not in client.get("/redoc").text.lower()   # redoc disabled


def test_proxy_port_is_remote_without_headers(allowlist):
    """A proxy that adds no headers (e.g. TCP mode) on the private-proxy port gets nothing: fails closed."""
    proxied = TestClient(server.create_app(), base_url=f"http://127.0.0.1:{server.REMOTE_PORT}")
    r = proxied.get("/api/arca/v1/health")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "IDENTITY_REQUIRED"
    assert proxied.get("/api/arca/v1/health", headers={"Tailscale-User-Login": "owner@example.test"}).status_code == 200
    assert proxied.post("/api/futures-research/replay/sessions/abc/reset", headers={"X-ThesisForge-Request": "1"}).status_code == 403


def test_dns_rebinding_and_nul_byte():
    client = TestClient(server.create_app())
    assert client.get("/api/arca/v1/health", headers={"Host": "evil.example:8710"}).status_code == 400
    assert client.get("/api/arca/v1/health", headers={"Host": "127.0.0.1:8710"}).status_code == 200
    assert client.get("/api/arca/v1/health", headers={"Host": "mac.tail1234.ts.net"}).status_code == 200
    assert client.get("/%00").status_code != 500


def test_vault_document_is_not_an_existence_oracle(tmp_path):
    from src.arca_intelligence import research
    outside = tmp_path / "secret.md"
    outside.write_text("x")
    assert research._allowed(outside) is False and research._allowed(tmp_path / "missing.md") is False


def test_manifest_is_installable():
    m = json.loads((APP / "public/manifest.webmanifest").read_text())
    for key in ("name", "short_name", "start_url", "scope", "display", "icons", "background_color", "theme_color", "id"):
        assert m[key], key
    assert m["display"] == "standalone" and m["start_url"].startswith("/")
    sizes = {(i["sizes"], i.get("purpose", "any")) for i in m["icons"]}
    assert ("192x192", "any") in sizes and ("512x512", "any") in sizes and ("512x512", "maskable") in sizes
    for icon in m["icons"]:
        w, h = (int(x) for x in icon["sizes"].split("x"))
        assert Image.open(APP / "public" / icon["src"].lstrip("/")).size == (w, h)
    assert Image.open(APP / "public/icons/apple-touch-icon.png").size == (180, 180)
    html = (APP / "index.html").read_text()
    for tag in ('rel="manifest"', 'rel="apple-touch-icon"', 'apple-mobile-web-app-capable', 'viewport-fit=cover', 'name="theme-color"'):
        assert tag in html, tag


def test_service_worker_never_caches_api_or_records():
    sw = (APP / "public/sw.js").read_text()
    fetch_handler = sw[sw.index('addEventListener("fetch"'):sw.index('addEventListener("notificationclick"')]
    # The API (and every non-GET or cross-origin request) returns before any respondWith or cache call.
    first_return = fetch_handler.index("isApi(url)) return;")
    assert first_return < fetch_handler.index("respondWith")
    assert "/api/" in sw and 'url.pathname.startsWith("/api/")' in sw
    assert "indexedDB" not in sw and "localStorage" not in sw
    shell = re.search(r"const SHELL = \[(.*?)\];", sw).group(1)
    assert "/api" not in shell


@needs_zsh
def test_mac_launcher_sources():
    src = ROOT / "scripts/mac/arca_app"
    template = (src / "com.arca.intelligence.plist.in").read_text().replace("@REPO@", str(ROOT))
    plist = plistlib.loads(template.encode())
    assert plist["Label"] == "com.arca.intelligence" and plist["RunAtLoad"] is True
    assert plist["KeepAlive"] == {"SuccessfulExit": False}                      # clean exits (port in use) never respawn
    assert plist["ProgramArguments"][-1].endswith("scripts/mac/arca_app/serve.sh")
    serve = (src / "serve.sh").read_text()
    assert "lsof" in serve and "not starting a duplicate" in serve and "exit 0" in serve
    launcher = (src / "launcher.sh").read_text()
    command = launcher.split("/bin/launchctl kickstart", 1)[1].split("#", 1)[0]
    assert command.strip().startswith('"gui/$UID/$LABEL"') and "-k" not in command    # never kills a running copy
    assert "display alert" in launcher                                            # failures are shown, not swallowed
    for script in ("serve.sh", "launcher.sh", "install.sh", "build_app.sh"):
        assert subprocess.run(["/bin/zsh", "-n", str(src / script)]).returncode == 0, script


@needs_zsh
def test_remote_scripts_never_public_and_need_approval():
    src = ROOT / "scripts/mac/arca_app"
    enable, disable = (src / "remote_enable.sh").read_text(), (src / "remote_disable.sh").read_text()
    for script in ("remote_enable.sh", "remote_disable.sh", "exposure_check.sh", "tailscale_check.sh", "remote_verify.sh"):
        assert subprocess.run(["/bin/zsh", "-n", str(src / script)]).returncode == 0, script
    commands = [line for line in enable.splitlines() if line.strip().startswith('"$TS"')]
    funnel = [c for c in commands if c.startswith('"$TS" funnel')]
    assert commands and all(c.startswith('"$TS" funnel status') for c in funnel)      # Funnel is only inspected
    assert 'serve --bg --https=443 http://127.0.0.1:8711' in enable                     # HTTPS (layer 7), private-proxy port
    assert 'http://127.0.0.1:8710' not in enable.split('serve --bg', 1)[1].split("\n", 1)[0]
    assert "--tcp" not in enable and "--tcp" not in disable
    refused = subprocess.run(["/bin/zsh", str(src / "remote_enable.sh")], capture_output=True, text=True)
    assert refused.returncode == 2 and "approval" in refused.stdout


def test_built_bundle_if_present():
    bundle = ROOT / "build/mac/Arca Intelligence.app/Contents"
    if not bundle.exists():
        pytest.skip("app not built (scripts/mac/arca_app/build_app.sh)")
    info = plistlib.loads((bundle / "Info.plist").read_bytes())
    assert info["CFBundleName"] == "Arca Intelligence" and info["CFBundlePackageType"] == "APPL"
    assert (bundle / "MacOS" / info["CFBundleExecutable"]).stat().st_mode & 0o111
    assert (bundle / "Resources" / f"{info['CFBundleIconFile']}.icns").stat().st_size > 10_000
    conf = (bundle / "Resources/arca.conf").read_text()
    assert f"REPO={ROOT}" in conf.replace("\\", "") and "PORT=8710" in conf
