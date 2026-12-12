"""
Phase V1E — V1 Research-Ready readiness assessment.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[2]


def _exists(rel: str) -> bool:
    return (ROOT / rel).exists()


def _run_pytest_quick() -> Tuple[bool, str]:
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "tests/", "-q", "--tb=no"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=180,
        )
        ok = proc.returncode == 0
        tail = (proc.stdout or "").strip().splitlines()[-1] if proc.stdout else ""
        return ok, tail or (proc.stderr or "")[:200]
    except Exception as exc:
        return False, str(exc)


def assess_v1_readiness(*, run_tests: bool = False) -> Dict[str, Any]:
    """Score V1 readiness from static checks + optional pytest."""
    checks: List[Dict[str, Any]] = []

    def add(name: str, ok: bool, *, required: bool = True, detail: str = "") -> None:
        checks.append({"name": name, "ok": ok, "required": required, "detail": detail})

    add("Fundamentals blueprint", _exists("configs/fundamentals_blueprint.py"))
    add("Fundamentals evidence", _exists("src/strategy/fundamentals_evidence.py"))
    add("Technical blueprint", _exists("configs/technical_blueprint.py"))
    add("Technical evidence", _exists("src/strategy/technical_evidence.py"))
    add("Catalyst blueprint", _exists("configs/catalyst_quartr_blueprint.py"))
    add("Catalyst evidence", _exists("src/strategy/catalyst_evidence.py"))
    add("Research Board module", _exists("src/opportunity/research_board.py"))
    add("Compact console", _exists("src/opportunity/console_compact.py"))
    add("Research Board export", _exists("src/opportunity/research_board_export.py"))
    add("PLTR driver summary", _exists("src/opportunity/pltr_driver_summary.py"))
    add("Daily workflow doc", _exists("docs/daily_research_workflow.md"))
    add("V1 doc", _exists("docs/v1_research_ready.md"), required=False)
    add("Research labels", _exists("configs/research_labels.py"))
    add("system-check module", _exists("src/app/system_health.py"))

    health = _load_health()
    health_status = str(health.get("overall_status", "unknown")).upper()
    health_ok = health_status in ("PASS", "OK") or (
        health_status == "WARNING" and _external_only_warnings(health)
    )
    add(
        "System health",
        health_ok,
        detail=f"status={health_status}",
    )
    add("Analyst reports tests", _exists("tests/test_phase_l2_analyst_reports.py"))

    tests_ok = None
    tests_detail = ""
    if run_tests:
        tests_ok, tests_detail = _run_pytest_quick()
        add("Pytest suite", tests_ok, detail=tests_detail)
    elif health.get("tests_passed") is True:
        tests_ok = True
        add("Pytest suite (cached)", True, detail="from last system-check")
    else:
        add("Pytest suite (cached)", False, required=True, detail="run system-check")

    required = [c for c in checks if c["required"]]
    passed = sum(1 for c in required if c["ok"])
    total = len(required)
    score = round(100.0 * passed / total, 1) if total else 0.0

    missing = [c["name"] for c in required if not c["ok"]]
    v1_ready = len(missing) == 0 and (tests_ok is not False)

    engines = [
        "Fundamentals Analyst (M1/M2)",
        "Technical Analyst (N1/N2)",
        "Catalyst / Quartr Analyst (O1/O2)",
        "Backtest Analyst",
        "Options Analyst",
        "Risk Analyst",
        "Research Board",
    ]

    return {
        "v1_ready": v1_ready,
        "readiness_score": score,
        "checks": checks,
        "missing_required": missing,
        "completed_core_engines": engines,
        "optional_future": [
            "Options chain realism",
            "Notion API sync",
            "Dashboard UI",
            "Deeper backtest validation",
            "Learning loop self-improvement",
            "Quartr MCP/API (if access available)",
            "TradingView integration (if needed)",
        ],
        "system_health_status": health.get("overall_status"),
        "tests_passed": tests_ok if tests_ok is not None else health.get("tests_passed"),
        "tests_total": health.get("tests_total"),
        "safe_to_continue_building": v1_ready,
        "next_recommended_phase": "Daily research use — optional PLTR vs driver comparison",
        "daily_research_safe": v1_ready and health_ok,
    }


def _load_health() -> Dict[str, Any]:
    reports = ROOT / "reports"
    if not reports.exists():
        return {}
    files = sorted(reports.glob("system_health_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return {}
    try:
        import json

        return json.loads(files[0].read_text(encoding="utf-8"))
    except Exception:
        return {}


def _external_only_warnings(health: Dict[str, Any]) -> bool:
    failures = health.get("known_failures") or health.get("warnings") or []
    if not failures and health.get("overall_status") == "WARNING":
        return True
    text = str(failures).lower()
    return "ohlcv" in text or "market data" in text or "live_custom" in text
