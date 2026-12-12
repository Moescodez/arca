"""
JOURNAL1 — Learning loop report (recommendations only — never auto-changes strategy).
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.outcome_journal import list_entries

REPORTS = Path(__file__).resolve().parents[2] / "reports"


def run_learning_loop_report() -> Dict[str, Any]:
    entries = list_entries()
    correct_blockers: List[str] = []
    strict_blockers: List[str] = []
    promoted_worked: List[str] = []
    promoted_failed: List[str] = []
    evidence_notes: List[str] = []
    missing_field_notes: List[str] = []
    backtest_gaps: List[str] = []
    manual_rule_reviews: List[str] = []

    blocker_outcomes: Dict[str, List[str]] = defaultdict(list)

    for e in entries:
        sym = str(e.get("ticker") or "")
        out = e.get("outcome") or {}
        label = str(out.get("outcome_label") or "Data Missing")
        ai = str(e.get("ai_label") or "")
        rtype = str(e.get("research_type") or "")

        for b in e.get("blocked_reasons") or []:
            blocker_outcomes[str(b)].append(label)

        if rtype == "Blocked Candidate" and label in ("Invalidation Hit", "Underperformed Benchmark"):
            correct_blockers.append(f"{sym}: blocked correctly ({label})")
        if rtype == "Blocked Candidate" and label in ("Target Hit", "Outperformed Benchmark"):
            strict_blockers.append(f"{sym}: blocker may be too strict — {label}")

        if rtype == "Top 5 Candidate" and label in ("Target Hit", "Outperformed Benchmark", "Working"):
            promoted_worked.append(sym)
        if rtype == "Top 5 Candidate" and label in ("Invalidation Hit", "Underperformed Benchmark"):
            promoted_failed.append(sym)

        if not e.get("target_price"):
            missing_field_notes.append(f"{sym}: missing target at journal time")
        if "backtest" in " ".join(e.get("blocked_reasons") or []).lower():
            backtest_gaps.append(sym)

    for blocker, labels in blocker_outcomes.items():
        counts = Counter(labels)
        if counts.get("Invalidation Hit", 0) + counts.get("Underperformed Benchmark", 0) >= 2:
            evidence_notes.append(f"Blocker '{blocker}' associated with poor outcomes — likely useful gate.")
        if counts.get("Target Hit", 0) + counts.get("Outperformed Benchmark", 0) >= 1:
            manual_rule_reviews.append(f"Review blocker '{blocker}' — some journaled names outperformed despite block.")

    manual_rule_reviews.extend(
        [
            "Review strategy/rules.md if blocked candidates repeatedly outperform benchmarks.",
            "Review AI evaluator labels vs outcomes — no automatic weight changes.",
        ]
    )

    payload = {
        "title": "Learning Loop Report (JOURNAL1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "journaled_count": len(entries),
        "correct_blockers": correct_blockers[:20],
        "blockers_maybe_too_strict": strict_blockers[:20],
        "promoted_candidates_worked": promoted_worked[:20],
        "promoted_candidates_failed": promoted_failed[:20],
        "evidence_categories_that_mattered": evidence_notes[:15],
        "missing_fields_caused_uncertainty": list(set(missing_field_notes))[:15],
        "tickers_need_backtest_coverage": list(set(backtest_gaps))[:15],
        "strategy_rules_manual_review": manual_rule_reviews[:10],
        "auto_change_strategy": False,
        "auto_weaken_gates": False,
        "research_only": True,
    }
    paths = _write_report(payload)
    payload["report_paths"] = paths
    return payload


def _write_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"learning_loop_{ts}.json"
    md_path = REPORTS / f"learning_loop_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [
        f"# Learning Loop Report — {payload.get('generated_at')}",
        "",
        f"**Journaled:** {payload.get('journaled_count')}",
        "",
        "## Correct blockers",
        "",
    ]
    for x in payload.get("correct_blockers") or []:
        lines.append(f"- {x}")
    lines.extend(["", "## Blockers maybe too strict", ""])
    for x in payload.get("blockers_maybe_too_strict") or []:
        lines.append(f"- {x}")
    lines.extend(["", "## Manual strategy reviews", ""])
    for x in payload.get("strategy_rules_manual_review") or []:
        lines.append(f"- {x}")
    lines.append("\n*Recommendations only — no automatic rule changes.*")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def format_learning_loop_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        "LEARNING LOOP REPORT",
        "=" * 50,
        f"Journaled: {payload.get('journaled_count')}",
        f"Correct blockers: {len(payload.get('correct_blockers') or [])}",
        f"Maybe too strict: {len(payload.get('blockers_maybe_too_strict') or [])}",
        "Auto strategy change: NO",
    ]
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"Report: {paths['markdown']}")
    return "\n".join(lines)


def write_journal1_build_report(
    *,
    test_summary: Optional[Dict[str, Any]] = None,
    sample_entry: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    payload = {
        "phase": "JOURNAL1",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "files_changed": [
            "src/research/outcome_models.py",
            "src/research/outcome_journal.py",
            "src/research/outcome_tracker.py",
            "src/research/system_accuracy.py",
            "src/research/learning_loop.py",
            "src/app/research_dashboard.py",
            "src/webhook_server.py",
            "main.py",
        ],
        "commands_added": [
            "journal-add",
            "journal-list",
            "journal-show",
            "journal-update-outcomes",
            "journal-earnings-review",
            "journal-accuracy-report",
            "learning-loop-report",
        ],
        "tests": test_summary or {},
        "sample_journal_entry": sample_entry,
        "known_limitations": [
            "Outcomes use Yahoo/canonical price only — Data Missing when unavailable.",
            "Does not connect to broker or label profit/loss as live P&L.",
            "Learning loop recommends manual review only.",
        ],
        "next_recommended_phase": "DASHBOARD-POLISH1",
    }
    json_path = REPORTS / f"journal1_build_report_{ts}.json"
    md_path = REPORTS / f"journal1_build_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(f"# JOURNAL1 Build Report\n\n{payload['generated_at']}\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
