"""TERMINAL-6 — Docker and deployment file verification."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]

REQUIRED_DOCKERIGNORE_PATTERNS = (
    ".env",
    "data/",
    "logs/",
    ".cache/",
    "reports/",
)

APP_ENTRYPOINT = "uvicorn src.webhook_server:app --host 0.0.0.0 --port ${PORT:-8000}"


def run_docker_check() -> Dict[str, Any]:
    dockerfile = ROOT / "Dockerfile"
    dockerignore = ROOT / ".dockerignore"
    checks: List[Dict[str, Any]] = []
    blockers: List[str] = []

    checks.append(
        {
            "check": "Dockerfile",
            "status": "OK" if dockerfile.exists() else "FAIL",
            "path": str(dockerfile),
        }
    )
    if not dockerfile.exists():
        blockers.append("Dockerfile missing")

    checks.append(
        {
            "check": ".dockerignore",
            "status": "OK" if dockerignore.exists() else "FAIL",
            "path": str(dockerignore),
        }
    )
    if not dockerignore.exists():
        blockers.append(".dockerignore missing")

    if dockerignore.exists():
        text = dockerignore.read_text(encoding="utf-8")
        for pat in REQUIRED_DOCKERIGNORE_PATTERNS:
            ok = pat in text or pat.rstrip("/") in text
            checks.append(
                {
                    "check": f"dockerignore_excludes_{pat}",
                    "status": "OK" if ok else "FAIL",
                }
            )
            if not ok:
                blockers.append(f".dockerignore missing exclusion: {pat}")

    if dockerfile.exists():
        df_text = dockerfile.read_text(encoding="utf-8")
        entry_ok = "src.webhook_server:app" in df_text or "webhook_server:app" in df_text
        checks.append({"check": "app_entrypoint", "status": "OK" if entry_ok else "WARNING"})
        if not entry_ok:
            blockers.append("Dockerfile entrypoint may not reference src.webhook_server:app")

    docker_available = shutil.which("docker") is not None
    docker_daemon = False
    if docker_available:
        try:
            r = subprocess.run(
                ["docker", "info"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            docker_daemon = r.returncode == 0
        except Exception:
            docker_daemon = False

    checks.append(
        {
            "check": "docker_cli",
            "status": "OK" if docker_available else "WARNING",
            "detail": "available" if docker_available else "not installed",
        }
    )
    checks.append(
        {
            "check": "docker_daemon",
            "status": "OK" if docker_daemon else "WARNING",
            "detail": "running" if docker_daemon else "unavailable",
        }
    )

    if blockers:
        status = "FAIL"
    elif not docker_available:
        status = "WARNING"
    else:
        status = "OK"

    return {
        "title": "ThesisIQ Docker Check",
        "status": status,
        "checks": checks,
        "app_entrypoint": APP_ENTRYPOINT,
        "blockers": blockers,
        "docker_available": docker_available,
    }


def format_docker_check_console(report: Dict[str, Any]) -> str:
    lines = [
        f"\n🐳 DOCKER CHECK — {report.get('status')}",
        f"  Entrypoint: {report.get('app_entrypoint')}",
    ]
    for c in report.get("checks") or []:
        icon = {"OK": "✅", "WARNING": "⚠️", "FAIL": "❌"}.get(c["status"], "·")
        lines.append(f"  {icon} {c['check']}: {c['status']}")
    return "\n".join(lines)
