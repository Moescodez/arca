"""Phase 12C — CLI handlers for edge workflow commands."""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def _flag(name: str) -> bool:
    return name in sys.argv


def _parse_flag(name: str, default: str = "") -> str:
    if name in sys.argv:
        idx = sys.argv.index(name)
        if idx + 1 < len(sys.argv) and not sys.argv[idx + 1].startswith("-"):
            return sys.argv[idx + 1]
    return default


def run_edge_scan_cmd() -> None:
    from src.research.edge_scan import (
        format_edge_scan_console,
        run_edge_scan,
        write_edge_scan_report,
    )

    universe = _parse_flag("--universe") or None
    all_univ = _flag("--all-universes")
    payload = run_edge_scan(universe=universe, all_universes=all_univ)
    if _flag("--save-report"):
        paths = write_edge_scan_report(payload)
        payload["report_paths"] = paths
    print(format_edge_scan_console(payload))


def run_backtest_confidence_cmd() -> None:
    from src.research.backtest_confidence import (
        format_backtest_confidence_console,
        run_backtest_confidence,
        write_backtest_confidence_report,
    )

    ticker = _parse_flag("--ticker") or None
    universe = _parse_flag("--universe") or None
    all_univ = _flag("--all-universes")
    period = _parse_flag("--period", "6mo")
    safe = not _flag("--unsafe")
    payload = run_backtest_confidence(
        ticker=ticker,
        universe=universe,
        all_universes=all_univ,
        period=period,
        safe=safe,
    )
    if _flag("--save-report"):
        paths = write_backtest_confidence_report(payload)
        payload["report_paths"] = paths
    print(format_backtest_confidence_console(payload))


def run_edge_dashboard_cmd() -> None:
    from src.research.edge_dashboard import (
        format_edge_dashboard_console,
        run_edge_dashboard,
        write_edge_dashboard_report,
    )

    safe = not _flag("--unsafe")
    payload = run_edge_dashboard(safe=safe)
    if _flag("--save-report"):
        paths = write_edge_dashboard_report(payload)
        payload["report_paths"] = paths
    print(format_edge_dashboard_console(payload))


def run_edge_journal_start_cmd() -> None:
    from src.research.edge_journal import edge_journal_start

    ticker = _parse_flag("--ticker")
    if not ticker and len(sys.argv) > 2 and not sys.argv[2].startswith("-"):
        ticker = sys.argv[2]
    if not ticker:
        print("Usage: python main.py edge-journal-start --ticker AMD --setup \"1D breakout candidate\"")
        return
    setup = _parse_flag("--setup", "research setup")
    notes = _parse_flag("--notes", "")
    entry = edge_journal_start(ticker, setup=setup, notes=notes)
    print(f"✅ Edge journal start: {entry.get('entry_id')}")
    print(f"   {entry.get('ticker')} · {entry.get('setup_type')} · conf={entry.get('confidence_score_at_entry')}")


def run_edge_journal_outcome_cmd() -> None:
    from src.research.edge_journal import edge_journal_outcome

    ticker = _parse_flag("--ticker")
    outcome = _parse_flag("--outcome")
    if not ticker or not outcome:
        print("Usage: python main.py edge-journal-outcome --ticker AMD --outcome win|loss|breakeven --notes \"…\"")
        return
    notes = _parse_flag("--notes", "")
    lesson = _parse_flag("--lesson", "")
    try:
        entry = edge_journal_outcome(ticker, outcome=outcome, notes=notes, lesson=lesson)
        print(f"✅ Edge journal outcome logged: {entry.get('ticker')} → {entry.get('outcome')}")
    except ValueError as exc:
        print(f"❌ {exc}")


def run_edge_journal_summary_cmd() -> None:
    from src.research.edge_journal import format_edge_journal_summary, journal_confidence_summary

    universe = _parse_flag("--universe") or None
    rows = journal_confidence_summary(universe=universe)
    print(format_edge_journal_summary(rows))


def run_live_readiness_cmd() -> None:
    from src.research.live_readiness import (
        format_live_readiness_console,
        run_live_readiness,
        write_live_readiness_report,
    )

    ticker = _parse_flag("--ticker") or None
    universe = _parse_flag("--universe") or None
    all_univ = _flag("--all-universes")
    period = _parse_flag("--period", "6mo")
    safe = not _flag("--unsafe")
    payload = run_live_readiness(
        ticker=ticker,
        universe=universe,
        all_universes=all_univ,
        period=period,
        safe=safe,
    )
    if _flag("--save-report"):
        paths = write_live_readiness_report(payload)
        payload["report_paths"] = paths
    print(format_live_readiness_console(payload))


def run_phase12c_report_cmd() -> None:
    """Generate Phase 12C completion report."""
    import subprocess

    from src.research.edge_dashboard import run_edge_dashboard
    from src.research.edge_scan import run_edge_scan
    from src.research.universe_edge import EDGE_UNIVERSE_KEYS

    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    test_cmd = [
        sys.executable,
        "-m",
        "pytest",
        "tests/test_phase12c_edge_workflow.py",
        "-q",
    ]
    test_result = subprocess.run(test_cmd, capture_output=True, text=True, cwd=str(ROOT))
    test_lines = (test_result.stdout or "") + (test_result.stderr or "")

    scan = run_edge_scan(all_universes=True)
    dash = run_edge_dashboard(safe=True)

    screenshot_label = "UNKNOWN"
    try:
        from src.app.screenshot_readiness_check import run_screenshot_readiness_check

        screenshot_label = run_screenshot_readiness_check().get("readiness_label", "UNKNOWN")
    except Exception:
        pass

    payload: Dict[str, Any] = {
        "title": "Phase 12C — Simple Edge Workflow Report",
        "generated_at": datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "universes_added": list(EDGE_UNIVERSE_KEYS),
        "edge_scan_status": scan.get("summary"),
        "confidence_score_behavior": "Transparent 0–100 with caps for low sample, stale data, pattern QA fail, missing risk plan",
        "backtest_confidence_status": dash.get("backtest_confidence_summary"),
        "edge_dashboard_status": dash.get("narrative"),
        "journal_tie_in": "edge-journal-start / outcome / summary at data/journal/edge_journal.jsonl",
        "ui_changes": "Edge Workflow section + Today's Review Queue on /research",
        "tests_run": test_lines.strip()[-500:],
        "tests_passed": test_result.returncode == 0,
        "screenshot_readiness_label": screenshot_label,
        "known_limitations": [
            "Confidence depends on populated artifacts",
            "Backtest confidence depends on sample size and data quality",
            "Volatility sandbox is for study, not normal candidate promotion",
            "No broker execution",
            "No financial advice",
            "LLM remains optional/off",
        ],
        "recommended_next_step": "Run populate-workspace then edge-dashboard each morning",
        "commands_added": [
            "edge-scan",
            "edge-dashboard",
            "backtest-confidence",
            "edge-journal-start",
            "edge-journal-outcome",
            "edge-journal-summary",
            "phase12c-report",
        ],
    }

    json_path = REPORTS / f"phase12c_simple_edge_workflow_report_{ts}.json"
    md_path = REPORTS / f"phase12c_simple_edge_workflow_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(
        "\n".join(
            [
                f"# {payload['title']}",
                "",
                f"Generated: {payload['generated_at']}",
                "",
                "## Universes added",
                "",
                *[f"- `{u}`" for u in payload["universes_added"]],
                "",
                "## Edge scan",
                "",
                str(payload["edge_scan_status"]),
                "",
                "## Edge dashboard",
                "",
                str(payload["edge_dashboard_status"]),
                "",
                "## Tests",
                "",
                "```",
                payload["tests_run"],
                "```",
                "",
                f"Screenshot readiness: **{screenshot_label}**",
                "",
                "## Known limitations",
                "",
                *[f"- {x}" for x in payload["known_limitations"]],
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"✅ Phase 12C report: {md_path}")
