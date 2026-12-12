"""
Phase H — Backtest validation context: stale reports, sample quality, coverage summary.
Does not overhaul backtester or change scoring weights.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

STALE_BACKTEST_DAYS = 14


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _latest_pattern_accuracy_report() -> Optional[Path]:
    reports = _repo_root() / "reports"
    if not reports.exists():
        return None
    candidates = sorted(
        reports.glob("pattern_accuracy_*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def _report_age_days(path: Path) -> Optional[int]:
    try:
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        return (datetime.now(timezone.utc) - mtime).days
    except Exception:
        return None


def _sample_quality(record: Dict[str, Any]) -> str:
    label = record.get("historical_dependability_label") or record.get("dependability_label")
    sample = record.get("historical_sample_size") or record.get("backtest_sample_size")
    if label == "INSUFFICIENT":
        return "insufficient sample — caution"
    if sample is not None:
        try:
            n = int(sample)
            if n < 5:
                return "very small sample — high caution"
            if n < 15:
                return "limited sample — confirmation required"
            return "adequate sample for context"
        except (TypeError, ValueError):
            pass
    if label in ("DEPENDABLE", "DEVELOPING"):
        return "moderate sample"
    return "unknown sample size"


def enrich_backtest_validation(record: Dict[str, Any]) -> Dict[str, Any]:
    report_path = _latest_pattern_accuracy_report()
    age_days = _report_age_days(report_path) if report_path else None
    stale = age_days is not None and age_days > STALE_BACKTEST_DAYS

    stale_warning = ""
    if not report_path:
        stale_warning = "No pattern_accuracy report found — run pattern-accuracy for context."
    elif stale:
        stale_warning = (
            f"Backtest context stale ({age_days}d old) — rerun: "
            "python3 main.py pattern-accuracy --ticker {ticker} --period 6mo"
        ).format(ticker=record.get("ticker", "PLTR"))

    label = record.get("historical_dependability_label") or record.get("dependability_label")
    insufficient = label == "INSUFFICIENT" or _sample_quality(record).startswith("insufficient")

    timeframe = record.get("historical_timeframe") or record.get("backtest_timeframe") or "6mo"
    setup_edge = record.get("historical_context_note") or record.get("backtest_context_note") or ""

    return {
        "backtest_data_age_days": age_days,
        "backtest_report_path": str(report_path) if report_path else None,
        "backtest_context_stale": stale or not report_path,
        "backtest_stale_warning": stale_warning,
        "backtest_sample_quality": _sample_quality(record),
        "timeframe_coverage_summary": f"Primary backtest window: {timeframe}",
        "setup_specific_edge_summary": setup_edge or "No setup-specific edge summary available",
        "backtest_insufficient_sample": insufficient,
    }
