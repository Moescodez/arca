"""TERMINAL-6 — centralized runtime storage paths."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict

from src.app.deployment_config import get_app_env

ROOT = Path(__file__).resolve().parents[2]


def _resolve_dir(env_name: str, default: str) -> Path:
    raw = os.getenv(env_name, default).strip() or default
    p = Path(raw)
    if not p.is_absolute():
        p = ROOT / p
    return p


_RUNTIME_DIR_ENV = {"data": "THESIQ_DATA_DIR", "reports": "THESIQ_REPORTS_DIR", "logs": "THESIQ_LOGS_DIR"}


def runtime_path(path: Any) -> Path:
    """`path` with a leading data/, reports/ or logs/ (relative, or under the repository) moved into
    THESIQ_DATA_DIR / THESIQ_REPORTS_DIR / THESIQ_LOGS_DIR when that variable is set. Unset: `path` unchanged.
    The test suite sets all three to a temporary folder (tests/conftest.py)."""
    p = Path(path)
    rel = p
    if p.is_absolute():
        try:
            rel = p.relative_to(ROOT)
        except ValueError:
            return p
    if not rel.parts or rel.parts[0] not in _RUNTIME_DIR_ENV:
        return p
    configured = os.getenv(_RUNTIME_DIR_ENV[rel.parts[0]], "").strip()
    if not configured:
        return p
    return _resolve_dir(_RUNTIME_DIR_ENV[rel.parts[0]], rel.parts[0]).joinpath(*rel.parts[1:])


def get_storage_paths() -> Dict[str, Path]:
    return {
        "data": _resolve_dir("THESIQ_DATA_DIR", "data"),
        "reports": _resolve_dir("THESIQ_REPORTS_DIR", "reports"),
        "logs": _resolve_dir("THESIQ_LOGS_DIR", "logs"),
        "cache": _resolve_dir("THESIQ_CACHE_DIR", ".cache"),
    }


def ensure_storage_dirs() -> Dict[str, Path]:
    paths = get_storage_paths()
    for p in paths.values():
        p.mkdir(parents=True, exist_ok=True)
    return paths


def check_storage_writable() -> Dict[str, Any]:
    paths = ensure_storage_dirs()
    checks = []
    for name, p in paths.items():
        test_file = p / ".write_test"
        ok = False
        issue = ""
        try:
            test_file.write_text("ok", encoding="utf-8")
            test_file.unlink(missing_ok=True)
            ok = True
        except Exception as exc:
            issue = str(exc)[:200]
        checks.append({"name": name, "path": str(p), "writable": ok, "issue": issue})

    app_env = get_app_env()
    repo_relative = any(
        str(p.resolve()).startswith(str(ROOT.resolve())) for p in paths.values()
    )
    volume_warning = app_env == "production" and repo_relative

    fails = [c for c in checks if not c["writable"]]
    status = "FAIL" if fails else ("WARNING" if volume_warning else "OK")

    return {
        "status": status,
        "checks": checks,
        "volume_warning": volume_warning,
        "volume_warning_message": (
            "APP_ENV=production with storage inside repo — mount a persistent volume for data/"
            if volume_warning
            else ""
        ),
    }


def run_storage_check() -> Dict[str, Any]:
    result = check_storage_writable()
    result["title"] = "ThesisIQ Storage Check"
    return result


def format_storage_check_console(report: Dict[str, Any]) -> str:
    lines = [f"\n💾 STORAGE CHECK — {report.get('status')}", ""]
    for c in report.get("checks") or []:
        icon = "✅" if c.get("writable") else "❌"
        lines.append(f"  {icon} {c.get('name')}: {c.get('path')}")
    if report.get("volume_warning"):
        lines.append(f"  ⚠️ {report.get('volume_warning_message')}")
    return "\n".join(lines)
