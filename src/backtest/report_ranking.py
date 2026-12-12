"""
Backtest report ranking and dependability scoring (Phase 14.7–14.8).

Combo accuracy, timeframe tables, calibrated dependability labels.
"""

from __future__ import annotations

import statistics
from dataclasses import asdict, dataclass
from typing import Dict, List, Literal, Tuple

DependabilityLabel = Literal["DEPENDABLE", "DEVELOPING", "PROMISING", "WEAK", "AVOID", "INSUFFICIENT"]

INDICATOR_LABELS = {
    "rsi_confirmation": "RSI confirmation",
    "volume_confirmation": "volume confirmation",
    "ema_bull_trend": "EMA bull trend",
    "ema_bear_trend": "EMA bear trend",
    "obv_rising": "OBV rising",
    "obv_falling": "OBV falling",
}

CONFIDENCE_BONUS = {
    "HIGH": 10.0,
    "MEDIUM": 5.0,
    "LOW": 2.0,
    "INSUFFICIENT": 0.0,
}

DEPENDABLE_MIN_SAMPLE = 30
DEPENDABLE_MIN_WIN_RATE = 55.0
DEPENDABLE_MIN_RR = 0.5
DEPENDABLE_MAX_FALSE_BREAKOUT = 45.0


@dataclass
class TimeframeValidation:
    timeframe: str
    ticker: str
    trade_count: int
    unique_entry_dates: int
    first_entry_date: str
    last_entry_date: str
    data_interval: str

    def to_dict(self) -> dict:
        return asdict(self)


def combo_display_key(pattern_name: str, indicators: List[str]) -> str:
    if not indicators:
        return pattern_name
    parts = [INDICATOR_LABELS.get(tag, tag.replace("_", " ")) for tag in sorted(indicators)]
    return f"{pattern_name} + {', '.join(parts)}"


def false_breakout_rate(stats) -> float:
    if stats.sample_size == 0:
        return 0.0
    return round(stats.false_breakouts / stats.sample_size * 100, 2)


def compute_dependability_score(stats) -> float:
    """
    dependability_score = win_rate + realized_rr_bonus - false_breakout_penalty + sample_confidence_bonus
    """
    win_rate = stats.win_rate
    fb_penalty = false_breakout_rate(stats) * 0.8
    rr_bonus = max(min(stats.avg_rr_realized * 15, 15.0), -15.0)
    confidence_bonus = CONFIDENCE_BONUS.get(stats.confidence, 0.0)
    return round(win_rate + rr_bonus - fb_penalty + confidence_bonus, 2)


def meets_dependable_gates(stats) -> bool:
    return (
        stats.sample_size >= DEPENDABLE_MIN_SAMPLE
        and stats.win_rate >= DEPENDABLE_MIN_WIN_RATE
        and stats.avg_rr_realized > DEPENDABLE_MIN_RR
        and false_breakout_rate(stats) < DEPENDABLE_MAX_FALSE_BREAKOUT
    )


def dependability_label(stats, score: float) -> DependabilityLabel:
    n = stats.sample_size
    fb = false_breakout_rate(stats)
    rr = stats.avg_rr_realized

    if n < 5:
        return "INSUFFICIENT"

    if meets_dependable_gates(stats):
        return "DEPENDABLE"

    if fb >= DEPENDABLE_MAX_FALSE_BREAKOUT or rr <= 0:
        return "AVOID" if score < 30 or rr < 0 else "WEAK"

    if rr <= DEPENDABLE_MIN_RR:
        return "WEAK"

    if n >= 10:
        return "DEVELOPING"
    return "PROMISING"


def finalize_group_stats(stats, rr_planned_values: List[float]) -> None:
    stats.false_breakout_rate = false_breakout_rate(stats)
    if rr_planned_values:
        stats.median_rr_planned = round(statistics.median(rr_planned_values), 4)
    stats.dependability_score = compute_dependability_score(stats)
    stats.dependability_label = dependability_label(stats, stats.dependability_score)


def timeframe_rank_score(stats) -> float:
    fb_rate = false_breakout_rate(stats)
    sample_weight = min(stats.sample_size, 100) * 0.15
    label_bonus = {
        "DEPENDABLE": 15,
        "DEVELOPING": 8,
        "PROMISING": 4,
        "WEAK": 0,
        "AVOID": -10,
        "INSUFFICIENT": -20,
    }.get(stats.dependability_label, 0)
    return round(
        stats.win_rate * 0.30
        + sample_weight
        + stats.avg_rr_realized * 20 * 0.25
        - fb_rate * 0.35
        + label_bonus,
        4,
    )


def rank_timeframes(by_timeframe: Dict[str, object]) -> Tuple[List[str], List[str]]:
    items = [g for g in by_timeframe.values() if g.sample_size > 0]
    if not items:
        return [], []
    if len(items) == 1:
        return [items[0].key], []

    scored = sorted(((g, timeframe_rank_score(g)) for g in items), key=lambda x: x[1], reverse=True)
    best: List[str] = []
    worst: List[str] = []
    used = set()

    for stats, _ in scored:
        if stats.dependability_label in ("INSUFFICIENT", "AVOID"):
            continue
        if len(best) >= 3:
            break
        best.append(stats.key)
        used.add(stats.key)

    for stats, _ in reversed(scored):
        if stats.key in used:
            continue
        if stats.dependability_label == "INSUFFICIENT":
            continue
        if len(worst) >= 3:
            break
        worst.append(stats.key)
        used.add(stats.key)

    return best, worst


def rank_combos(by_combo: Dict[str, object], *, top_n: int = 5) -> Tuple[List[str], List[str]]:
    items = [g for g in by_combo.values() if g.sample_size >= 5]
    if not items:
        return [], []

    scored = sorted(items, key=lambda g: (g.dependability_score, g.win_rate, g.sample_size), reverse=True)
    best = [
        g.key
        for g in scored
        if g.dependability_label in ("DEPENDABLE", "DEVELOPING", "PROMISING")
    ][:top_n]
    if not best:
        best = [g.key for g in scored[:top_n]]

    worst_pool = [g for g in reversed(scored) if g.key not in best]
    worst = [
        g.key
        for g in worst_pool
        if g.dependability_label in ("AVOID", "WEAK") and g.sample_size >= 5
    ][:top_n]
    return best, worst


def build_avoid_list(groups: Dict[str, object], *, min_sample: int = 5) -> List[str]:
    avoids = [
        g.key
        for g in groups.values()
        if g.sample_size >= min_sample and g.dependability_label in ("AVOID", "WEAK")
    ]
    return sorted(avoids, key=lambda k: groups[k].dependability_score)


def build_timeframe_validation(
    results,
    *,
    interval_by_timeframe: Dict[str, str],
) -> List[TimeframeValidation]:
    buckets: Dict[Tuple[str, str], List] = {}
    for trade in results:
        if not getattr(trade, "valid_for_summary", True):
            continue
        key = (trade.ticker, trade.timeframe)
        buckets.setdefault(key, []).append(trade)

    rows: List[TimeframeValidation] = []
    for (ticker, tf), trades in sorted(buckets.items()):
        dates = sorted({t.entry_date for t in trades})
        rows.append(
            TimeframeValidation(
                timeframe=tf,
                ticker=ticker,
                trade_count=len(trades),
                unique_entry_dates=len(dates),
                first_entry_date=dates[0] if dates else "",
                last_entry_date=dates[-1] if dates else "",
                data_interval=interval_by_timeframe.get(tf, ""),
            )
        )
    return rows


def build_key_takeaway(
    report,
    *,
    best_combos: List[str],
    worst_combos: List[str],
    avoid_list: List[str],
) -> str:
    parts: List[str] = []
    if report.valid_trades:
        parts.append(
            f"{report.valid_trades} valid trades across {len(report.by_timeframe)} timeframes."
        )
    if best_combos:
        top = best_combos[0]
        stats = report.by_combo.get(top)
        if stats:
            parts.append(
                f"Strongest combo: {top} ({stats.win_rate}% win, R/R {stats.avg_rr_realized}, "
                f"{stats.dependability_label}, n={stats.sample_size})."
            )
    if report.best_timeframes:
        tf = report.best_timeframes[0]
        tf_stats = report.by_timeframe.get(tf)
        if tf_stats:
            parts.append(
                f"Best timeframe: {tf} ({tf_stats.win_rate}% win, R/R {tf_stats.avg_rr_realized}, "
                f"{tf_stats.dependability_label})."
            )
    if avoid_list:
        parts.append(f"Avoid {len(avoid_list)} setup(s) with WEAK/AVOID dependability.")
    elif worst_combos:
        parts.append(f"Weakest combo: {worst_combos[0]}.")
    if report.false_breakout_rate >= 45:
        parts.append(f"False breakout rate {report.false_breakout_rate}% — confirmation still required.")
    if not parts:
        return "Insufficient valid trades for a dependable takeaway."
    return " ".join(parts)


def format_timeframe_table(by_timeframe: Dict[str, object]) -> List[str]:
    lines = [
        "",
        "Timeframe breakdown:",
        "  TF      N    Win%   RealR/R  False%  Conf   Depend",
    ]
    for tf in sorted(by_timeframe.keys()):
        s = by_timeframe[tf]
        lines.append(
            f"  {tf:<6}  {s.sample_size:<4} {s.win_rate:>5.1f}% "
            f"{s.avg_rr_realized:>7.3f} {s.false_breakout_rate:>6.1f}% "
            f"{s.confidence:<6} {s.dependability_label}"
        )
    return lines


def format_timeframe_validation_table(rows: List[TimeframeValidation]) -> List[str]:
    lines = [
        "",
        "Timeframe validation (per ticker):",
        "  TF      Ticker  Trades  UniqueDates  First       Last        Interval",
    ]
    for row in rows:
        lines.append(
            f"  {row.timeframe:<6}  {row.ticker:<6}  {row.trade_count:<6}  "
            f"{row.unique_entry_dates:<11}  {row.first_entry_date:<10}  "
            f"{row.last_entry_date:<10}  {row.data_interval}"
        )
    return lines


def format_combo_section(title: str, combo_keys: List[str], by_combo: Dict[str, object]) -> List[str]:
    lines = ["", title + ":"]
    if not combo_keys:
        lines.append("  (none)")
        return lines
    for key in combo_keys:
        s = by_combo[key]
        lines.append(
            f"  · {key}: {s.win_rate}% ({s.wins}/{s.sample_size}) "
            f"R/R {s.avg_rr_realized} false={s.false_breakout_rate}% "
            f"[{s.dependability_label} score={s.dependability_score}]"
        )
    return lines
