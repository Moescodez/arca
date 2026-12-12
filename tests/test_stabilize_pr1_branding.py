"""STABILIZE-PR1 — ThesisIQ branding tests."""

from __future__ import annotations

import io
from contextlib import redirect_stdout
from unittest.mock import patch

from configs.branding import DASHBOARD_TITLE, ENGINE_NAME, ENGINE_TAGLINE
from src.app.about import format_about_console


def test_about_includes_thesisiq():
    text = format_about_console()
    assert "ARCA" in text
    assert "Research-only" in text or "research-only" in text.lower()
    assert "localhost:8000/research" in text


def test_banner_not_old_product_name():
    import main

    buf = io.StringIO()
    with redirect_stdout(buf):
        main.banner()
    out = buf.getvalue()
    assert "ARCA" in out
    assert "Options Opportunity Engine" not in out
    assert "SOXL/SOXS are watchlist" not in out


def test_branding_constants():
    assert ENGINE_NAME == "ARCA"
    assert "company research" in ENGINE_TAGLINE.lower()
    assert "ARCA" in DASHBOARD_TITLE


def test_dashboard_title_includes_thesisiq():
    from fastapi.testclient import TestClient
    from src.webhook_server import app

    client = TestClient(app)
    r = client.get("/research")
    assert r.status_code == 200
    assert "Research workspace" in r.text
    assert "Options Opportunity Engine" not in r.text


def test_supervisor_route_still_loads():
    from fastapi.testclient import TestClient
    from src.webhook_server import app

    client = TestClient(app)
    r = client.get("/research/supervisor", follow_redirects=True)
    assert r.status_code == 200
    assert "ARCA Supervisor" in r.text
