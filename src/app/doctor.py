"""
Phase A — Local environment doctor: Python, venv, deps, .env, folders, latest artifacts.
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]

_PACKAGE_IMPORT_MAP = {
    "yfinance": "yfinance",
    "pandas": "pandas",
    "numpy": "numpy",
    "scipy": "scipy",
    "fastapi": "fastapi",
    "uvicorn": "uvicorn",
    "openpyxl": "openpyxl",
    "plotly": "plotly",
    "requests": "requests",
    "python-dotenv": "dotenv",
    "schedule": "schedule",
    "notion-client": "notion_client",
    "pytest": "pytest",
    "scikit-learn": "sklearn",
    "praw": "praw",
    "vaderSentiment": "vaderSentiment",
    "matplotlib": "matplotlib",
    "jinja2": "jinja2",
    "openai-agents": "agents",
    "google-genai": "google.genai",
}


def _in_venv() -> bool:
    return getattr(sys, "prefix", "") != getattr(sys, "base_prefix", sys.prefix)


def _parse_requirements() -> List[str]:
    req_path = ROOT / "requirements.txt"
    if not req_path.exists():
        return []
    names: List[str] = []
    for line in req_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name = line.split(">=")[0].split("==")[0].split("[")[0].strip()
        if name:
            names.append(name)
    return names


def _check_packages() -> Tuple[List[str], List[str]]:
    missing: List[str] = []
    ok: List[str] = []
    for pkg in _parse_requirements():
        mod = _PACKAGE_IMPORT_MAP.get(pkg, pkg.replace("-", "_"))
        try:
            importlib.import_module(mod)
            ok.append(pkg)
        except Exception:
            missing.append(pkg)
    return ok, missing


def _mask_key(val: str) -> str:
    val = (val or "").strip()
    if not val or val.lower().startswith("your_"):
        return "NOT_SET"
    return f"SET ({len(val)} chars)"


def _api_key_status() -> Dict[str, str]:
    from src.config.settings import get_settings

    s = get_settings()
    return {
        "MASSIVE_API_KEY": _mask_key(s.massive_api_key),
        "POLYGON_API_KEY": _mask_key(s.polygon_api_key),
        "FINNHUB_API_KEY": _mask_key(s.finnhub_api_key),
        "NEWSAPI_KEY": _mask_key(s.news_api_key),
        "OPENAI_API_KEY": _mask_key(s.openai_api_key),
        "GEMINI_API_KEY": _mask_key(s.gemini_api_key),
        "GOOGLE_API_KEY": _mask_key(s.google_api_key),
        "NOTION_API_KEY": _mask_key(s.notion_api_key),
        "NOTION_RESEARCH_DATABASE_ID": _mask_key(s.notion_research_database_id),
    }


def _latest_file(directory: Path, pattern: str) -> Optional[Path]:
    if not directory.exists():
        return None
    files = sorted(directory.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def _latest_health_summary() -> Optional[str]:
    p = _latest_file(ROOT / "reports", "system_health_*.json")
    if not p:
        return None
    try:
        import json

        data = json.loads(p.read_text(encoding="utf-8"))
        return str(data.get("overall_status", "unknown"))
    except Exception:
        return None


def run_doctor() -> Dict[str, Any]:
    """Run all doctor checks; never prints secret values."""
    env_path = ROOT / ".env"
    folders = {
        "reports": (ROOT / "reports").exists(),
        "outputs": (ROOT / "outputs").exists(),
        "logs": (ROOT / "logs").exists(),
    }
    ok_pkgs, missing_pkgs = _check_packages()
    watchlist = _latest_file(ROOT / "outputs", "opportunity_watchlist_*.json")
    rb_csv = _latest_file(ROOT / "reports", "research_board_export_*.csv")
    excel = _latest_file(ROOT / "reports", "Opportunity_Categories_*.xlsx")
    api_keys = _api_key_status()

    warnings: List[str] = []
    if not env_path.exists():
        warnings.append("Missing .env file")
    if not _in_venv():
        warnings.append("Virtual env may not be active — consider: source .venv/bin/activate")
    if missing_pkgs:
        warnings.append(f"Missing packages: {', '.join(missing_pkgs)}")
    if api_keys.get("NOTION_API_KEY") == "NOT_SET":
        warnings.append("NOTION_API_KEY not set (optional)")
    if api_keys.get("NOTION_RESEARCH_DATABASE_ID") == "NOT_SET":
        warnings.append("NOTION_RESEARCH_DATABASE_ID not set (optional)")

    if missing_pkgs or not env_path.exists():
        overall = "FAIL"
    elif warnings:
        overall = "WARNING"
    else:
        overall = "PASS"

    return {
        "overall_status": overall,
        "python_executable": sys.executable,
        "python_version": sys.version.split()[0],
        "venv_active": _in_venv(),
        "env_file_present": env_path.exists(),
        "packages_ok": ok_pkgs,
        "packages_missing": missing_pkgs,
        "api_keys": api_keys,
        "notion_configured": api_keys.get("NOTION_API_KEY") != "NOT_SET" and api_keys.get("NOTION_RESEARCH_DATABASE_ID") != "NOT_SET",
        "folders": folders,
        "warnings": warnings,
        "latest_system_health_status": _latest_health_summary(),
        "latest_watchlist": str(watchlist) if watchlist else None,
        "latest_research_board_export": str(rb_csv) if rb_csv else None,
        "latest_excel_report": str(excel) if excel else None,
        "healthy": overall == "PASS",
        "fix_commands": {
            "missing_packages": "python3 -m pip install -r requirements.txt",
            "missing_env": "cp .env.example .env  # then edit keys",
            "missing_folders": "mkdir -p reports outputs logs",
        },
    }


def format_doctor_console(report: Dict[str, Any]) -> str:
    lines = [
        "",
        "DOCTOR — LOCAL ENVIRONMENT CHECK",
        "=" * 50,
        f"Python: {report.get('python_version')} ({report.get('python_executable')})",
        f"Virtual env active: {'yes' if report.get('venv_active') else 'no'}",
        f".env present: {'yes' if report.get('env_file_present') else 'no'}",
        "",
        "Folders:",
    ]
    for name, ok in (report.get("folders") or {}).items():
        lines.append(f"  · {name}/: {'OK' if ok else 'MISSING'}")
    missing = report.get("packages_missing") or []
    if missing:
        lines.append("")
        lines.append("Missing packages:")
        for pkg in missing:
            lines.append(f"  · {pkg}")
        lines.append("")
        lines.append("Run: python3 -m pip install -r requirements.txt")
    else:
        lines.append("")
        lines.append(f"Packages: all {len(report.get('packages_ok') or [])} required packages installed")
    lines.append("")
    lines.append("API keys (status only — secrets never shown):")
    for key, status in (report.get("api_keys") or {}).items():
        lines.append(f"  · {key}: {status}")
    lines.append("")
    lines.append(f"Latest system health: {report.get('latest_system_health_status') or 'none'}")
    if report.get("latest_watchlist"):
        lines.append(f"Latest watchlist: {report.get('latest_watchlist')}")
    if report.get("latest_excel_report"):
        lines.append(f"Latest Excel: {report.get('latest_excel_report')}")
    lines.append(f"Notion configured: {'yes' if report.get('notion_configured') else 'no'}")
    for w in report.get("warnings") or []:
        lines.append(f"  ⚠️  {w}")
    lines.append("")
    status = report.get("overall_status", "UNKNOWN")
    lines.append(f"Overall: {status}")
    if status == "FAIL" and report.get("packages_missing"):
        lines.append("Fix: python3 -m pip install -r requirements.txt")
    elif status == "WARNING" and not report.get("venv_active"):
        lines.append("Fix: source .venv/bin/activate")
    return "\n".join(lines)
