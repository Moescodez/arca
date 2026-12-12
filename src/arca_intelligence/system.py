"""Command Center reads: services, registry, studies, data seals, controller queue. Read only."""
from __future__ import annotations

import json
import socket
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Any

from src.arca_intelligence import API_VERSION, data, intelligence

ROOT = Path(__file__).resolve().parents[2]
QUEUE = ROOT / "reports/futures/controller/queue.sqlite"
TEST_RUNS = ROOT / "reports/arca_intelligence/test_runs.json"


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


def _git() -> dict[str, Any]:
    def run(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=5).stdout.strip()
    try:
        return {"branch": run("rev-parse", "--abbrev-ref", "HEAD"), "head": run("rev-parse", "--short", "HEAD"),
                "subject": run("log", "-1", "--format=%s"), "modified_tracked": len([l for l in run("status", "--porcelain", "-uno").splitlines() if l])}
    except Exception as exc:
        return {"error": str(exc)}


def _queue() -> dict[str, Any]:
    if not QUEUE.exists():
        return {"available": False}
    try:
        with sqlite3.connect(f"file:{QUEUE}?mode=ro", uri=True, timeout=1) as conn:
            states = dict(conn.execute("select coalesce(state,'unknown'), count(*) from jobs group by 1").fetchall())
        return {"available": True, "jobs_by_state": states, "source": str(QUEUE.relative_to(ROOT)), "mode": "read-only"}
    except sqlite3.Error as exc:
        return {"available": False, "error": str(exc)}


def status() -> dict[str, Any]:
    started = time.perf_counter()
    from src.arca_mcp import tools
    try:
        arca = tools.arca_status()
    except Exception as exc:
        arca = {"error": str(exc)}
    sources = data.sources()
    tests = json.loads(TEST_RUNS.read_text()) if TEST_RUNS.exists() else None
    services = [
        {"name": "Arca Intelligence API", "port": 8710, "state": "running", "detail": f"v{API_VERSION}"},
        {"name": "Arca terminal (webhook_server)", "port": 8000, "state": "running" if _port_open(8000) else "not reachable",
         "detail": "launchd com.thesisiq.server"},
        {"name": "Local model (Ollama)", "port": 11434, "state": "running" if _port_open(11434) else "not running",
         "detail": "Optional. Retrieval works without it"},
    ]
    return {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "services": services, "arca": arca, "git": _git(),
            "data_sources": [{k: s.get(k) for k in ("symbol", "asset_class", "available", "status", "first_session", "last_session", "sha256", "reason")} for s in sources],
            "controller_queue": _queue(), "providers": intelligence.providers(), "tests": tests,
            "guards": {"broker_execution_enabled": False, "tradingview_route": False, "registry_writes": False,
                       "reserved_windows": [{"from": a, "to": b, "reason": c} for a, b, c in data.RESERVED_WINDOWS]},
            "elapsed_ms": round((time.perf_counter() - started) * 1000)}
