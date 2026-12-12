"""Backtesting modules (portfolio grader + pattern accuracy engine)."""

from src.backtest.pattern_backtester import (
    PatternAccuracyReport,
    PatternBacktestConfig,
    PatternBacktestEngine,
    PatternBacktestResult,
    confidence_label,
    format_pattern_accuracy_report,
    summarize_pattern_accuracy,
    write_pattern_reports,
)
from src.backtest.rr_sanity import (
    RRSanityStats,
    cap_target_to_max_rr,
    compute_rr_planned,
    enforce_minimum_stop,
    evaluate_rr_sanity,
    summarize_rr_stats,
)
from src.backtest.report_ranking import (
    combo_display_key,
    compute_dependability_score,
    dependability_label,
    rank_combos,
    rank_timeframes,
)

__all__ = [
    "PatternAccuracyReport",
    "PatternBacktestConfig",
    "PatternBacktestEngine",
    "PatternBacktestResult",
    "RRSanityStats",
    "cap_target_to_max_rr",
    "compute_rr_planned",
    "confidence_label",
    "enforce_minimum_stop",
    "evaluate_rr_sanity",
    "format_pattern_accuracy_report",
    "summarize_pattern_accuracy",
    "summarize_rr_stats",
    "write_pattern_reports",
]
