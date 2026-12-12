"""
Attach historical backtest context to live scan records (Phase 15).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.backtest.accuracy_lookup import AccuracyLookup, HistoricalStat
from src.backtest.report_ranking import combo_display_key
from src.processors.indicators import IndicatorSnapshot
from src.processors.patterns import PatternMatch

LABEL_RANK = {
    "DEPENDABLE": 5,
    "DEVELOPING": 4,
    "PROMISING": 3,
    "WEAK": 2,
    "AVOID": 1,
    "INSUFFICIENT": 0,
}


def indicator_tags_for_context(indicators: IndicatorSnapshot, direction: str) -> List[str]:
    tags: List[str] = []
    if indicators.ema_20 > 0 and indicators.ema_200 > 0:
        if indicators.ema_20 > indicators.ema_200:
            tags.append("ema_bull_trend")
        elif indicators.ema_20 < indicators.ema_200:
            tags.append("ema_bear_trend")
    if indicators.rsi >= 55 and direction == "bullish":
        tags.append("rsi_confirmation")
    elif indicators.rsi <= 45 and direction == "bearish":
        tags.append("rsi_confirmation")
    if indicators.volume_regime == "high":
        tags.append("volume_confirmation")
    if indicators.obv_trend == "rising" and direction == "bullish":
        tags.append("obv_rising")
    if indicators.obv_trend == "falling" and direction == "bearish":
        tags.append("obv_falling")
    return tags


def _direction_from_bias(bias: str) -> str:
    if bias == "short":
        return "bearish"
    return "bullish"


def _context_note(primary: Optional[HistoricalStat], *, on_avoid: bool, combo_avoid: bool) -> str:
    if on_avoid or combo_avoid:
        return "avoid — on backtest avoid list"
    if not primary:
        return "no historical match in latest accuracy report"
    label = primary.dependability_label
    if label == "INSUFFICIENT":
        return "needs more backtest sample size"
    if label == "AVOID" or label == "WEAK":
        return "historically weak — avoid or wait for confirmation"
    if primary.false_breakout_rate >= 45:
        return "high false breakout rate — confirmation required"
    if label == "PROMISING":
        return "promising but limited sample — confirmation required"
    if label == "DEVELOPING":
        return "developing edge — confirmation required"
    if label == "DEPENDABLE":
        return "historically supported — still require live confirmation"
    return "confirmation required"


def _backtest_warning(primary: Optional[HistoricalStat], *, on_avoid: bool) -> str:
    if on_avoid:
        return "AVOID"
    if not primary:
        return ""
    if primary.dependability_label in ("AVOID", "WEAK"):
        return primary.dependability_label
    if primary.false_breakout_rate >= 45:
        return "HIGH_FALSE_BREAKOUT"
    if primary.dependability_label == "INSUFFICIENT":
        return "INSUFFICIENT_SAMPLE"
    return ""


def build_backtest_context_for_ticker(
    *,
    lookup: AccuracyLookup,
    patterns: List[PatternMatch],
    indicators: IndicatorSnapshot,
    trade_bias: str,
    min_confidence: float = 0.5,
) -> Dict[str, Any]:
    direction = _direction_from_bias(trade_bias)
    tags = indicator_tags_for_context(indicators, direction)

    matched_patterns: List[str] = []
    matched_combos: List[str] = []
    matched_pattern_stats: List[Dict[str, Any]] = []
    matched_combo_stats: List[Dict[str, Any]] = []

    for pattern in patterns:
        if pattern.confidence < min_confidence:
            continue
        matched_patterns.append(pattern.pattern)
        pstat = lookup.pattern_stats(pattern.pattern)
        if pstat:
            matched_pattern_stats.append(pstat.to_dict())

        combo_key = combo_display_key(pattern.pattern, tags)
        matched_combos.append(combo_key)
        cstat = lookup.combo_stats(combo_key)
        if cstat:
            matched_combo_stats.append(cstat.to_dict())

    primary: Optional[HistoricalStat] = None
    for stat_dict in matched_pattern_stats + matched_combo_stats:
        stat = HistoricalStat(
            key=stat_dict["key"],
            group_type=stat_dict["group_type"],
            win_rate_pct=stat_dict["win_rate_pct"],
            sample_size=stat_dict["sample_size"],
            dependability_label=stat_dict["dependability_label"],
            false_breakout_rate=stat_dict["false_breakout_rate"],
            avg_rr_realized=stat_dict["avg_rr_realized"],
            confidence=stat_dict.get("confidence", "INSUFFICIENT"),
            dependability_score=stat_dict.get("dependability_score", 0.0),
        )
        if primary is None or LABEL_RANK.get(stat.dependability_label, 0) > LABEL_RANK.get(
            primary.dependability_label, 0
        ):
            primary = stat
        elif (
            LABEL_RANK.get(stat.dependability_label, 0) == LABEL_RANK.get(primary.dependability_label, 0)
            and stat.win_rate_pct > primary.win_rate_pct
        ):
            primary = stat

    on_avoid = any(lookup.is_avoid(p) for p in matched_patterns) or any(
        lookup.is_avoid(c) for c in matched_combos
    )

    note = _context_note(primary, on_avoid=on_avoid, combo_avoid=on_avoid)
    warning = _backtest_warning(primary, on_avoid=on_avoid)

    return {
        "backtest_context_available": bool(matched_pattern_stats or matched_combo_stats),
        "accuracy_report_source": lookup.source,
        "matched_patterns": matched_patterns,
        "matched_combos": matched_combos,
        "matched_pattern_stats": matched_pattern_stats,
        "matched_combo_stats": matched_combo_stats,
        "historical_win_rate": primary.win_rate_pct if primary else None,
        "historical_sample_size": primary.sample_size if primary else None,
        "historical_false_breakout_rate": primary.false_breakout_rate if primary else None,
        "historical_avg_realized_rr": primary.avg_rr_realized if primary else None,
        "historical_dependability_label": primary.dependability_label if primary else None,
        "dependability_label": primary.dependability_label if primary else None,
        "backtest_warning": warning,
        "backtest_context_note": note,
        "best_timeframes": lookup.best_timeframes,
        "best_pattern_combos": lookup.best_combos,
        "avoid_label": "AVOID" if on_avoid else "",
        "backtest_context": {
            "matched_patterns": matched_patterns,
            "matched_combos": matched_combos,
            "historical_win_rate": primary.win_rate_pct if primary else None,
            "historical_sample_size": primary.sample_size if primary else None,
            "historical_false_breakout_rate": primary.false_breakout_rate if primary else None,
            "historical_avg_realized_rr": primary.avg_rr_realized if primary else None,
            "historical_dependability_label": primary.dependability_label if primary else None,
            "backtest_context_note": note,
        },
    }


def enrich_record_with_backtest_context(
    record: Dict[str, Any],
    *,
    lookup: AccuracyLookup,
    patterns: List[PatternMatch],
    indicators: IndicatorSnapshot,
) -> Dict[str, Any]:
    if not lookup.available:
        record.update(
            {
                "backtest_context_available": False,
                "accuracy_report_source": "",
                "backtest_context_note": "No backtest accuracy report found — run pattern backtest first.",
                "backtest_warning": "NO_REPORT",
                "backtest_context": {},
                "matched_pattern_stats": [],
                "matched_combo_stats": [],
            }
        )
    else:
        ctx = build_backtest_context_for_ticker(
            lookup=lookup,
            patterns=patterns,
            indicators=indicators,
            trade_bias=str(record.get("trade_bias", "long")),
        )
        record.update(ctx)

    from src.journal.strategy_backtest_handoff import apply_strategy_backtest_handoff

    return apply_strategy_backtest_handoff(record)


def format_backtest_context_console(record: Dict[str, Any]) -> str:
    if not record.get("backtest_context_available"):
        return f"   Backtest context: {record.get('backtest_context_note', 'unavailable')}"

    lines = ["   Backtest context:"]
    for stat in record.get("matched_pattern_stats") or []:
        lines.append(
            f"   · Pattern: {stat['key']} | Win: {stat['win_rate_pct']}% | "
            f"Sample: {stat['sample_size']} | Label: {stat['dependability_label']}"
        )
    for stat in record.get("matched_combo_stats") or []:
        lines.append(
            f"   · Combo: {stat['key']} | Win: {stat['win_rate_pct']}% | "
            f"Sample: {stat['sample_size']} | Label: {stat['dependability_label']}"
        )
    fb = record.get("historical_false_breakout_rate")
    rr = record.get("historical_avg_realized_rr")
    if fb is not None:
        lines.append(f"   · False breakout: {fb}%")
    if rr is not None:
        lines.append(f"   · Avg realized R/R: {rr}")
    if record.get("avoid_label"):
        lines.append(f"   · Avoid label: {record['avoid_label']}")
    lines.append(f"   · Note: {record.get('backtest_context_note', '')}")
    return "\n".join(lines)


def build_backtest_scan_summary(records: List[Dict[str, Any]], lookup: AccuracyLookup) -> Dict[str, Any]:
    if not lookup.available:
        return {
            "backtest_report_available": False,
            "accuracy_report_source": "",
            "strongest_historically_supported_setup": None,
            "historically_weak_avoid_patterns": [],
            "setups_needing_more_sample_size": [],
        }

    supported: List[Dict[str, Any]] = []
    weak: List[str] = []
    insufficient: List[str] = []

    for record in records:
        if not record.get("backtest_context_available"):
            continue
        ticker = record.get("ticker", "?")
        label = record.get("historical_dependability_label")
        for pattern in record.get("matched_patterns") or []:
            entry = f"{ticker}: {pattern} ({label})"
            if label in ("DEPENDABLE", "DEVELOPING"):
                supported.append(
                    {
                        "ticker": ticker,
                        "pattern": pattern,
                        "label": label,
                        "win_rate": record.get("historical_win_rate"),
                        "sample_size": record.get("historical_sample_size"),
                    }
                )
            elif label in ("AVOID", "WEAK") or record.get("avoid_label"):
                weak.append(entry)
            elif label == "INSUFFICIENT":
                insufficient.append(entry)

    supported.sort(
        key=lambda x: (LABEL_RANK.get(str(x.get("label")), 0), float(x.get("win_rate") or 0)),
        reverse=True,
    )

    return {
        "backtest_report_available": True,
        "accuracy_report_source": lookup.source,
        "strongest_historically_supported_setup": supported[0] if supported else None,
        "historically_weak_avoid_patterns": weak[:10],
        "setups_needing_more_sample_size": insufficient[:10],
        "best_timeframes": lookup.best_timeframes,
        "best_pattern_combos": lookup.best_combos[:5],
    }
