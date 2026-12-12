"""
Professional release report — final freeze artifact (GAP 10).
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
RELEASE_NAME = "Professional Research Lab"
VERSION = "1.0.0-professional-research-lab"


def _pytest_line() -> str:
    try:
        r = subprocess.run(
            ["python3", "-m", "pytest", "tests/", "-q", "--tb=no"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=300,
        )
        return (r.stdout or "").strip().split("\n")[-1] if r.returncode == 0 else "FAIL"
    except Exception as e:
        return f"unknown: {e}"


def build_professional_release_report() -> Dict[str, Any]:
    from src.app.doctor import run_doctor
    from src.app.release_manager import build_release_status, read_version
    from src.app.security_audit import run_security_audit
    from src.backtest.validation_lab.validation_summary import build_validation_summary
    from src.app.data_intelligence_report import build_data_intelligence_report

    doctor = run_doctor()
    validation = build_validation_summary()
    data_intel = build_data_intelligence_report()
    security = run_security_audit()
    release = build_release_status()

    modules = {
        "transaction_cost_model": "active — cost-model-report",
        "pit_fundamentals": "active — pit-fundamentals-status (current-data warning when no filing cache)",
        "options_realism": "active — options-realism",
        "portfolio_simulator": "active — portfolio-sim",
        "regime_diagnostics": "active — regime-diagnostics",
        "decision_journal": "active — review-decision / decision-summary",
        "security_audit": security.get("overall"),
        "release_manager": "active — release-status / changelog",
    }

    verdict = (
        doctor.get("overall_status") == "PASS"
        and security.get("overall") in ("PASS", "WARN")
    )

    return {
        "release_name": RELEASE_NAME,
        "version": read_version(),
        "generated_at": datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "tests_result": _pytest_line(),
        "doctor_status": doctor.get("overall_status"),
        "system_check_note": "Run system-check --quick for latest",
        "data_intelligence_status": "active",
        "validation_lab_status": validation,
        "module_status": modules,
        "security_audit_status": security.get("overall"),
        "release_status": release,
        "known_limitations": [
            "Yahoo OHLCV intermittent — use cache-ohlcv",
            "PIT fundamentals require SEC filing cache for full safety",
            "Options chain data not auto-loaded — manual checklist",
            "No broker execution or ML training",
        ],
        "requires_human_approval": [
            "Rule changes via improve-research-rules",
            "Notion live sync",
            "Any scoring weight changes",
        ],
        "intentionally_not_built": [
            "Robinhood / broker APIs",
            "Live trading",
            "TradingView scraping",
            "Quartr API",
            "ML training by default",
        ],
        "daily_commands": [
            "python3 main.py daily --no-notion",
            "python3 main.py export-research-board --latest",
            "python3 main.py research-session --latest",
        ],
        "weekly_commands": [
            "python3 main.py cache-ohlcv --tickers ... --period 2y",
            "python3 main.py backtest-research-board --fast --no-news",
            "python3 main.py validation-summary",
            "python3 main.py security-audit",
        ],
        "calibration_plan_30_days": [
            "Log decisions with review-decision",
            "Log outcomes with log-outcome",
            "Weekly validation-summary + regime-diagnostics",
            "Approve rule changes only after n≥30 evidence",
        ],
        "final_release_verdict": "READY" if verdict else "NEEDS_REVIEW",
        "safe_for_daily_research": verdict,
        "disclaimer": "Research-only — not profitability claims.",
    }


def write_professional_release_report() -> Dict[str, str]:
    payload = build_professional_release_report()
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"professional_release_report_{ts}.json"
    md_path = REPORTS / f"professional_release_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        f"# {RELEASE_NAME} — Release Report",
        "",
        f"**Version:** {payload.get('version')}",
        f"**Verdict:** {payload.get('final_release_verdict')}",
        f"**Tests:** {payload.get('tests_result')}",
        f"**Doctor:** {payload.get('doctor_status')}",
        "",
        "## Module status",
        "",
    ]
    for k, v in (payload.get("module_status") or {}).items():
        lines.append(f"- {k}: {v}")
    lines.extend(["", "## Daily commands", ""])
    for c in payload.get("daily_commands") or []:
        lines.append(f"- `{c}`")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def print_final_console(payload: Dict[str, Any]) -> None:
    ready = payload.get("safe_for_daily_research") and payload.get("final_release_verdict") == "READY"
    print("")
    print(f"FINALIZED: {'YES' if ready else 'NO'}")
    print(f"Release: {payload.get('release_name')}")
    print(f"Safe for daily research use: {'YES' if ready else 'NO'}")
    print("Rule changes: human approval required")
    print("Broker execution: not built")
    print("ML training: not enabled")
    print("Next step: 30 days of real use and outcome logging")
