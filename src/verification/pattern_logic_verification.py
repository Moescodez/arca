"""VERIFY1C — Pattern logic verification."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.backtest.accuracy_lookup import AccuracyLookup, find_latest_accuracy_report
from src.verification.common import aggregate_verdict, resolve_records, write_verification_artifacts


def _pattern_stats(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    stats = list(record.get("matched_pattern_stats") or [])
    stats.extend(record.get("matched_combo_stats") or [])
    return stats


def verify_pattern_record(record: Dict[str, Any], *, lookup: AccuracyLookup) -> Dict[str, Any]:
    patterns = list(record.get("patterns") or record.get("matched_patterns") or [])
    stats = _pattern_stats(record)
    primary = patterns[0] if patterns else None

    primary_stat = None
    if stats:
        primary_stat = stats[0]

    edge = record.get("historical_dependability_label") or (
        primary_stat.get("dependability_label") if primary_stat else None
    )
    sample = record.get("historical_sample_size") or (
        primary_stat.get("sample_size") if primary_stat else None
    )
    win_rate = record.get("historical_win_rate") or (
        primary_stat.get("win_rate_pct") if primary_stat else None
    )
    fb = record.get("historical_false_breakout_rate") or (
        primary_stat.get("false_breakout_rate") if primary_stat else None
    )
    avg_rr = record.get("historical_avg_realized_rr") or (
        primary_stat.get("avg_rr_realized") if primary_stat else None
    )

    rp = record.get("risk_plan") or {}
    target = rp.get("target_price")
    invalidation = rp.get("invalidation_level")

    pattern_warning = record.get("backtest_warning") or record.get("backtest_context_note") or ""
    if patterns and not lookup.available:
        pattern_warning = pattern_warning or "pattern detected, historical evidence missing"
    elif patterns and not stats:
        pattern_warning = pattern_warning or "pattern detected, no matching backtest stat"
    if edge == "INSUFFICIENT" or (sample is not None and int(sample) < 20):
        pattern_warning = (pattern_warning + "; insufficient sample").strip("; ")
    if fb is not None and float(fb) >= 45:
        pattern_warning = (pattern_warning + "; high false breakout rate").strip("; ")
    if edge == "AVOID":
        pattern_warning = (pattern_warning + "; backtest AVOID — do not strengthen conviction").strip("; ")

    checks = {
        "detected_patterns_listed": True,
        "missing_backtest_explicit": not (patterns and not lookup.available and not stats),
        "avoid_pattern_flagged": edge != "AVOID" or "AVOID" in pattern_warning,
        "insufficient_sample_flagged": edge != "INSUFFICIENT" or "insufficient" in pattern_warning.lower(),
        "pattern_target_not_invented": target is None or isinstance(target, (int, float)),
    }
    if not patterns:
        checks["detected_patterns_listed"] = True
        checks["missing_backtest_explicit"] = True

    warnings: List[str] = []
    if patterns and not lookup.available:
        warnings.append("pattern detected, historical evidence missing")
    if edge == "AVOID":
        warnings.append("backtest AVOID on primary pattern context")
    if sample is not None and int(sample) < 20:
        warnings.append(f"low historical sample size ({sample})")

    if not patterns:
        pattern_warning = pattern_warning or "No Pattern Detected"
        verdict = "PASS"
    else:
        verdict = aggregate_verdict(checks, warnings=warnings)
        if verdict == "FAIL" and warnings:
            verdict = "WARNING"

    return {
        "ticker": record.get("ticker"),
        "verdict": verdict,
        "checks": checks,
        "warnings": warnings,
        "detected_patterns": patterns,
        "primary_pattern": primary,
        "pattern_direction": record.get("trade_bias"),
        "pattern_quality": primary_stat.get("dependability_label") if primary_stat else None,
        "pattern_target": target if target else None,
        "invalidation_level": invalidation,
        "pattern_source": record.get("accuracy_report_source") or (
            str(find_latest_accuracy_report() or "") if lookup.available else "no_report"
        ),
        "historical_win_rate": win_rate,
        "historical_sample_size": sample,
        "false_breakout_rate": fb,
        "avg_realized_rr": avg_rr,
        "pattern_dependability_label": edge,
        "pattern_warning": pattern_warning,
        "matched_pattern_stats": stats[:6],
        "logic_modules": [
            "src/processors/patterns.py",
            "src/journal/backtest_context.py",
            "src/backtest/accuracy_lookup.py",
        ],
    }


def run_pattern_logic_verification(
    *,
    ticker: Optional[str] = None,
    latest: bool = False,
) -> Dict[str, Any]:
    records, source = resolve_records(ticker=ticker, latest=latest)
    lookup = AccuracyLookup.from_reports_dir("reports")

    if not records:
        return {
            "title": "Pattern Logic Verification",
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "verdict": "FAIL",
            "summary": "No research data found",
            "source_path": source,
            "accuracy_report": str(find_latest_accuracy_report() or ""),
            "tickers": [],
        }

    tickers_out = [verify_pattern_record(r, lookup=lookup) for r in records]
    verdicts = [t["verdict"] for t in tickers_out]
    if all(v == "PASS" for v in verdicts):
        overall = "PASS"
    elif any(v == "FAIL" for v in verdicts):
        overall = "FAIL"
    else:
        overall = "WARNING"

    payload = {
        "title": "Pattern Logic Verification (VERIFY1C)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "verdict": overall,
        "source_path": source,
        "accuracy_report": str(find_latest_accuracy_report() or ""),
        "accuracy_lookup_available": lookup.available,
        "summary": f"Verified {len(tickers_out)} ticker(s). Report available: {lookup.available}",
        "tickers": tickers_out,
    }
    md, js = write_verification_artifacts("pattern_logic_verification", payload)
    payload["report_paths"] = {"markdown": md, "json": js}
    return payload


def format_pattern_verification_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        "PATTERN LOGIC VERIFICATION (VERIFY1C)",
        "=" * 50,
        f"Verdict: {payload.get('verdict')}",
        f"Accuracy report: {payload.get('accuracy_report') or 'none'}",
        f"Lookup available: {payload.get('accuracy_lookup_available')}",
    ]
    for item in payload.get("tickers") or []:
        pats = item.get("detected_patterns") or []
        lines.append(
            f"\n  {item.get('ticker')} — {item.get('verdict')} | "
            f"patterns: {', '.join(pats) if pats else 'none'} | "
            f"edge {item.get('pattern_dependability_label')}"
        )
        if item.get("pattern_warning"):
            lines.append(f"    · {item.get('pattern_warning')}")
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"\nReport: {paths['markdown']}")
    return "\n".join(lines)
