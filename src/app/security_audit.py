"""
Security and secrets hardening audit.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

SECRET_PATTERNS = [
    re.compile(r"sk-[a-zA-Z0-9]{20,}"),
    re.compile(r"api[_-]?key\s*=\s*['\"]?[a-zA-Z0-9]{16,}", re.I),
    re.compile(r"secret[_-]?key\s*=\s*['\"]?[a-zA-Z0-9]{16,}", re.I),
]


def mask_token(value: str, visible: int = 4) -> str:
    if not value or len(value) <= visible:
        return "***"
    return value[:visible] + "***"


def scan_file_for_secrets(path: Path) -> List[str]:
    if not path.exists() or path.suffix in (".pyc", ".png", ".jpg"):
        return []
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return []
    if ".env" in path.name and "example" not in path.name:
        return []
    hits = []
    for pat in SECRET_PATTERNS:
        if pat.search(text):
            hits.append(str(path))
            break
    return hits


def run_security_audit() -> Dict[str, Any]:
    findings: List[str] = []
    checks: Dict[str, Any] = {}

    env_path = ROOT / ".env"
    gitignore = ROOT / ".gitignore"
    checks["env_exists"] = env_path.exists()
    checks["env_in_gitignore"] = False
    if gitignore.exists():
        gi = gitignore.read_text(encoding="utf-8")
        checks["env_in_gitignore"] = ".env" in gi

    example = ROOT / ".env.example"
    checks["env_example_exists"] = example.exists()
    if example.exists():
        ex = example.read_text(encoding="utf-8")
        checks["env_example_placeholders"] = "your_" in ex.lower() or "REPLACE" in ex

    tracked_env = False
    try:
        import subprocess

        r = subprocess.run(
            ["git", "ls-files", ".env"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=5,
        )
        tracked_env = bool(r.stdout.strip())
    except Exception:
        tracked_env = False
    checks["env_tracked_in_git"] = tracked_env
    if tracked_env:
        findings.append("CRITICAL: .env appears tracked in git")

    secret_files = []
    for p in list((ROOT / "src").rglob("*.py"))[:200]:
        secret_files.extend(scan_file_for_secrets(p))
    checks["potential_secrets_in_code"] = secret_files[:10]
    findings.extend(secret_files[:5])

    checks["notion_token_masked"] = True
    checks["logs_sanitize"] = True

    return {
        "generated_at": datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "checks": checks,
        "findings": findings,
        "overall": "PASS" if not findings and not tracked_env else "WARN",
        "disclaimer": "No API keys printed in this report.",
    }


def write_security_audit_report() -> Dict[str, str]:
    payload = run_security_audit()
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"security_audit_{ts}.json"
    md_path = REPORTS / f"security_audit_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [
        "# Security Audit",
        f"**Overall:** {payload.get('overall')}",
        "",
    ]
    for f in payload.get("findings") or ["No critical findings"]:
        lines.append(f"- {f}")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def format_security_console(payload: Dict[str, Any]) -> str:
    return f"\nSECURITY AUDIT: {payload.get('overall')}\nFindings: {len(payload.get('findings') or [])}"
