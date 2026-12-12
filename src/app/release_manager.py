"""
Release discipline — version, changelog, release status (no auto git writes).
"""

from __future__ import annotations

import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[2]
VERSION_FILE = ROOT / "VERSION"
CHANGELOG_FILE = ROOT / "CHANGELOG.md"

DEFAULT_VERSION = "1.0.0-professional-research-lab"
MILESTONE = "Professional Research Lab Release"


def read_version() -> str:
    if VERSION_FILE.exists():
        return VERSION_FILE.read_text(encoding="utf-8").strip()
    return DEFAULT_VERSION


def build_release_status() -> Dict[str, Any]:
    dirty = False
    commit = None
    try:
        r = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if r.returncode == 0:
            commit = r.stdout.strip()
        r2 = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=5,
        )
        dirty = bool(r2.stdout.strip()) if r2.returncode == 0 else False
    except Exception:
        pass

    latest_report = None
    reports = ROOT / "reports"
    if reports.exists():
        finals = sorted(reports.glob("final_release_report_*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        if finals:
            latest_report = str(finals[0])

    return {
        "milestone": MILESTONE,
        "version": read_version(),
        "git_commit": commit,
        "dirty_working_tree": dirty,
        "latest_final_report": latest_report,
        "suggested_git_commands": [
            "git add .",
            'git commit -m "Finalize professional research lab"',
            "git tag v1.0.0-professional-research-lab",
        ],
        "note": "Run git commands manually — not executed by this tool.",
    }


def format_release_status_console(status: Dict[str, Any]) -> str:
    lines = [
        "",
        "RELEASE STATUS",
        f"Milestone: {status.get('milestone')}",
        f"Version: {status.get('version')}",
        f"Git commit: {status.get('git_commit') or 'n/a'}",
        f"Dirty tree: {status.get('dirty_working_tree')}",
    ]
    if status.get("dirty_working_tree"):
        lines.append("  ⚠️  Uncommitted changes — commit before tagging release")
    lines.append("\nSuggested commands (manual):")
    for c in status.get("suggested_git_commands") or []:
        lines.append(f"  {c}")
    return "\n".join(lines)


def ensure_changelog() -> str:
    if CHANGELOG_FILE.exists():
        return str(CHANGELOG_FILE)
    CHANGELOG_FILE.write_text(
        f"# Changelog\n\n## {read_version()} — {MILESTONE}\n\n- Professional validation lab\n"
        "- Multi-source data intelligence\n- Ten professional completion gaps\n",
        encoding="utf-8",
    )
    return str(CHANGELOG_FILE)
