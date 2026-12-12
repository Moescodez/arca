"""
Phase BT7 — Approved rule change dry-run (no file modifications).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional


def apply_approved_rule_suggestions_dry_run(path: Optional[str] = None) -> Dict[str, Any]:
    from src.backtest.validation_lab.common import find_latest_report

    file_path = Path(path) if path else find_latest_report("research_rule_improvement_suggestions")
    if not file_path or not file_path.exists():
        return {"error": "Suggestions file not found — run improve-research-rules first."}

    payload = json.loads(file_path.read_text(encoding="utf-8"))
    changes: List[Dict[str, Any]] = []

    for s in payload.get("suggestions") or []:
        if not s.get("requires_human_approval"):
            continue
        desk = s.get("affected_rule_desk", "unknown")
        target = {
            "fundamentals": "src/strategy/fundamentals_analyst.py",
            "technical": "src/strategy/technical_analyst.py",
            "catalyst": "src/strategy/catalyst_quartr_analyst.py",
            "risk": "src/scoring/rules_grader.py",
            "research_board": "src/opportunity/tiers.py",
        }.get(desk, "no file — wording/documentation only")

        changes.append(
            {
                "file_would_change": target,
                "old_value": "current live rule (unchanged in dry-run)",
                "proposed_value": s.get("recommendation"),
                "reason": s.get("evidence"),
                "sample_size": s.get("sample_size"),
                "overfitting_risk": s.get("overfitting_risk"),
                "requires_human_approval": True,
                "tests_to_run": [
                    "python3 -m pytest tests/ -q",
                    "python3 main.py system-check --quick",
                    "python3 main.py backtest-research-board --tickers AMD NVDA PLTR --period 3mo --fast",
                ],
            }
        )

    return {
        "dry_run": True,
        "files_modified": [],
        "proposed_changes": changes,
        "source_file": str(file_path),
        "message": "Dry-run only — no files were modified. Approve changes manually before applying.",
    }


def format_dry_run_console(payload: Dict[str, Any]) -> str:
    if payload.get("error"):
        return f"❌ {payload['error']}"
    lines = ["\nAPPROVED RULE SUGGESTIONS — DRY RUN", f"Source: {payload.get('source_file')}", ""]
    for c in payload.get("proposed_changes") or []:
        lines.append(f"  · Would review: {c.get('file_would_change')}")
        lines.append(f"    Proposed: {c.get('proposed_value')[:80]}")
    lines.append(f"\n{payload.get('message')}")
    return "\n".join(lines)
