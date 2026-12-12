"""TERMINAL-5 — environment and dependency validation (never prints secrets)."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]

REQUIRED_PACKAGES = ("pandas", "numpy", "fastapi", "uvicorn")
OPTIONAL_PACKAGES = (
    "yfinance",
    "plotly",
    "scipy",
    "openpyxl",
    "sklearn",
    "yaml",
    "google.genai",
)

API_KEY_VARS = (
    "FINNHUB_API_KEY",
    "POLYGON_API_KEY",
    "MASSIVE_API_KEY",
    "ALPHA_VANTAGE_API_KEY",
    "NEWS_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "NOTION_API_KEY",
)

PROVIDER_KEYS = {
    "yahoo_yfinance": None,
    "alpha_vantage": "ALPHA_VANTAGE_API_KEY",
    "finnhub": "FINNHUB_API_KEY",
    "polygon_massive": ("POLYGON_API_KEY", "MASSIVE_API_KEY"),
}


def _check(name: str, status: str, detail: str = "", fix: str = "") -> Dict[str, Any]:
    return {"check": name, "status": status, "detail": detail, "fix_command": fix}


def _pkg_installed(name: str) -> bool:
    alias = {"yaml": "yaml", "sklearn": "sklearn"}
    mod = alias.get(name, name)
    return importlib.util.find_spec(mod) is not None


def _venv_active() -> bool:
    return bool(os.environ.get("VIRTUAL_ENV")) or sys.prefix != sys.base_prefix


def _env_tracked_by_git() -> bool:
    try:
        r = subprocess.run(
            ["git", "ls-files", "--error-unmatch", ".env"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=5,
        )
        return r.returncode == 0
    except Exception:
        return False


def _probe_yahoo() -> str:
    if not _pkg_installed("yfinance"):
        return "MISSING_PACKAGE"
    try:
        import yfinance as yf

        t = yf.Ticker("SPY")
        info = t.fast_info
        if info and getattr(info, "last_price", None):
            return "OK"
        return "WARNING"
    except Exception:
        return "WARNING"


def run_env_check() -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []
    py = sys.version_info
    py_ok = py.major >= 3 and (py.major > 3 or py.minor >= 11)
    checks.append(
        _check(
            "python_version",
            "OK" if py_ok else "MISSING_REQUIRED",
            f"{py.major}.{py.minor}.{py.micro}",
            "Use Python 3.11+ (project targets 3.14)",
        )
    )

    venv = _venv_active()
    checks.append(
        _check(
            "virtualenv",
            "OK" if venv else "WARNING",
            "active" if venv else "not detected",
            "source .venv/bin/activate",
        )
    )

    for pkg in REQUIRED_PACKAGES:
        ok = _pkg_installed(pkg)
        checks.append(
            _check(
                f"package_{pkg}",
                "OK" if ok else "MISSING_REQUIRED",
                "installed" if ok else "missing",
                f"pip install {pkg}",
            )
        )

    for pkg in OPTIONAL_PACKAGES:
        ok = _pkg_installed(pkg)
        checks.append(
            _check(
                f"package_{pkg}",
                "OK" if ok else "MISSING_OPTIONAL",
                "installed" if ok else "optional — not installed",
                f"pip install {pkg}" if not ok else "",
            )
        )

    env_path = ROOT / ".env"
    checks.append(
        _check(
            ".env_file",
            "OK" if env_path.exists() else "WARNING",
            "present" if env_path.exists() else "missing (optional keys only)",
            "cp .env.example .env  # then add optional API keys",
        )
    )

    tracked = _env_tracked_by_git()
    checks.append(
        _check(
            ".env_git_tracked",
            "FAIL" if tracked else "OK",
            "TRACKED — remove from git" if tracked else "not tracked",
            "git rm --cached .env" if tracked else "",
        )
    )

    for var in API_KEY_VARS:
        present = bool(os.getenv(var, "").strip())
        checks.append(
            _check(
                f"api_key_{var.lower()}",
                "OK" if present else "MISSING_OPTIONAL",
                "configured" if present else "not set",
                f"Add {var} to .env (optional)",
            )
        )

    yahoo = _probe_yahoo()
    checks.append(
        _check(
            "provider_yahoo",
            "OK" if yahoo == "OK" else ("WARNING" if yahoo == "WARNING" else "MISSING_OPTIONAL"),
            yahoo,
            "pip install yfinance",
        )
    )

    for prov, keys in PROVIDER_KEYS.items():
        if prov == "yahoo_yfinance":
            continue
        if isinstance(keys, tuple):
            present = any(os.getenv(k, "").strip() for k in keys)
            label = "/".join(keys)
        else:
            present = bool(os.getenv(keys or "", "").strip()) if keys else True
            label = keys or ""
        checks.append(
            _check(
                f"provider_{prov}",
                "OK" if present else "MISSING_OPTIONAL",
                "configured" if present else "not configured",
                f"Add {label} to .env" if label and not present else "",
            )
        )

    fails = [c for c in checks if c["status"] in ("FAIL", "MISSING_REQUIRED")]
    warns = [c for c in checks if c["status"] in ("WARNING", "MISSING_OPTIONAL")]

    if fails:
        overall = "FAIL"
    elif warns:
        overall = "WARNING"
    else:
        overall = "OK"

    return {
        "title": "ThesisIQ Environment Check",
        "overall_status": overall,
        "checks": checks,
        "research_only": True,
        "secrets_printed": False,
    }


def format_env_check_console(report: Dict[str, Any]) -> str:
    lines = [
        f"\n🔧 ENV CHECK — {report.get('overall_status')}",
        "",
    ]
    for c in report.get("checks") or []:
        icon = {"OK": "✅", "WARNING": "⚠️", "MISSING_OPTIONAL": "○", "MISSING_REQUIRED": "❌", "FAIL": "❌"}.get(
            c["status"], "·"
        )
        fix = f" → {c['fix_command']}" if c.get("fix_command") else ""
        lines.append(f"  {icon} {c['check']}: {c['status']} ({c.get('detail', '')}){fix}")
    return "\n".join(lines)
