"""
Phase 12 — weekly outlook scenario history (append-only audit trail).

Appends a compact snapshot whenever weekly expectancy is computed.
Research-only — not a forecast archive for trading.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.ticker_data import company_dir

HISTORY_FILENAME = "scenario_history.jsonl"
FORBIDDEN = ("buy now", "sell now", "must enter", "guaranteed profit", "place order")


def _history_path(ticker: str) -> Path:
    return company_dir(ticker) / HISTORY_FILENAME


def _assert_research_language(text: str) -> None:
    lower = (text or "").lower()
    for token in FORBIDDEN:
        if token in lower:
            raise ValueError(f"Scenario history must stay research-only — found '{token}'")


def _compact_snapshot(expectancy: Dict[str, Any]) -> Dict[str, Any]:
    scenario = expectancy.get("scenario") or {}
    week_end = scenario.get("week_end") or expectancy.get("week_end_prices") or {}
    display = expectancy.get("display") or {}
    sup = expectancy.get("supervisor") or {}
    return {
        "ticker": expectancy.get("ticker"),
        "generated_at": expectancy.get("generated_at") or datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_status": expectancy.get("source_status"),
        "current_price": expectancy.get("current_price"),
        "research_target": expectancy.get("research_target"),
        "invalidation_level": expectancy.get("invalidation_level"),
        "weekly_range_pct": expectancy.get("weekly_range_pct"),
        "week_end_prices": week_end,
        "range_label": display.get("range_label"),
        "supervisor_verdict": sup.get("verdict"),
        "technical_bias": (expectancy.get("evaluation") or {}).get("technical_bias"),
        "fundamental_tilt": (expectancy.get("evaluation") or {}).get("fundamental_tilt"),
        "research_only": True,
    }


def append_scenario_snapshot(ticker: str, expectancy: Dict[str, Any]) -> Optional[Path]:
    """Append one scenario snapshot; returns path or None if skipped."""
    if not expectancy or expectancy.get("source_status") == "missing":
        return None
    _assert_research_language(json.dumps(expectancy, default=str))
    snap = _compact_snapshot(expectancy)
    blob = json.dumps(snap, default=str)
    _assert_research_language(blob)
    path = _history_path(ticker)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(blob + "\n")
    return path


def load_scenario_history(ticker: str, *, limit: int = 20) -> List[Dict[str, Any]]:
    path = _history_path(ticker)
    if not path.exists():
        return []
    rows: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows[-limit:]


def scenario_history_summary(ticker: str) -> Dict[str, Any]:
    rows = load_scenario_history(ticker, limit=50)
    latest = rows[-1] if rows else {}
    return {
        "ticker": ticker.upper(),
        "snapshot_count": len(rows),
        "latest_generated_at": latest.get("generated_at"),
        "latest_verdict": latest.get("supervisor_verdict"),
        "latest_range_label": latest.get("range_label"),
        "history_path": str(_history_path(ticker)),
        "refresh_command": f"python main.py weekly-expectancy --ticker {ticker.upper()}",
        "research_only": True,
    }


def format_scenario_history_console(ticker: str) -> str:
    summary = scenario_history_summary(ticker)
    rows = load_scenario_history(ticker, limit=10)
    lines = [
        f"\n📜 SCENARIO HISTORY — {ticker.upper()}",
        f"   Snapshots: {summary.get('snapshot_count', 0)}",
        f"   Path: {summary.get('history_path')}",
        "",
    ]
    for row in rows[-5:]:
        lines.append(
            f"   · {row.get('generated_at', '—')[:19]} — "
            f"{row.get('supervisor_verdict', '—')} · {row.get('range_label', '—')}"
        )
    lines.append(f"\n   Refresh: {summary.get('refresh_command')}\n")
    return "\n".join(lines)
