"""
Automated pattern and indicator backtester (Phase 14).

Research-only historical simulation across tickers — no TradingView, webhooks,
or broker execution.
"""

from __future__ import annotations

import csv
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Tuple

import numpy as np
import pandas as pd

from src.data_fetchers.yahoo_fetcher import YahooDataFetcher
from src.processors.indicators import IndicatorEngine, IndicatorSnapshot
from src.processors.patterns import PatternEngine, PatternMatch
from src.backtest.execution import (
    METHOD_VERSION,
    completed_bar_view,
    data_fingerprint,
    simulate_bracket,
    validate_ohlcv,
)
from src.scoring.phase_classifier import classify_market_phase, normalize_primary_trend
from src.backtest.rr_sanity import (
    cap_target_to_max_rr,
    compute_rr_planned,
    enforce_minimum_stop,
    evaluate_rr_sanity,
    summarize_rr_stats,
)
from src.backtest.report_ranking import (
    build_avoid_list,
    build_key_takeaway,
    build_timeframe_validation,
    combo_display_key,
    finalize_group_stats,
    format_combo_section,
    format_timeframe_table,
    format_timeframe_validation_table,
    rank_combos,
    rank_timeframes,
    TimeframeValidation,
)

Outcome = Literal["win", "loss", "breakeven"]
ConfidenceLabel = Literal["HIGH", "MEDIUM", "LOW", "INSUFFICIENT"]
DependabilityLabel = Literal["DEPENDABLE", "DEVELOPING", "PROMISING", "WEAK", "AVOID", "INSUFFICIENT"]

DEFAULT_PATTERNS = [
    "breakout",
    "breakdown",
    "bull flag",
    "bear flag",
    "triangle",
    "double bottom",
    "double top",
    "rising wedge",
    "falling wedge",
    "head & shoulders",
    "cup & handle",
    "support reclaim",
    "resistance reclaim",
    "ema bull trend",
    "ema bear trend",
]

BEARISH_PATTERN_KEYWORDS = (
    "bear",
    "breakdown",
    "double top",
    "rising wedge",
    "descending",
    "head & shoulders",
    "ema bear",
)


@dataclass
class PatternBacktestConfig:
    tickers: List[str]
    timeframes: List[str] = field(default_factory=lambda: ["1d"])
    period: str = "6mo"
    pattern_names: Optional[List[str]] = None
    lookback_bars: int = 60
    max_hold_bars: int = 20
    min_confidence: float = 0.5
    require_rsi_confirmation: bool = False
    require_volume_confirmation: bool = False
    require_ema_trend: bool = False
    cooldown_bars: int = 5
    false_breakout_bars: int = 3
    entry_rule: str = "next_open"  # signal_close is an explicitly optimistic sensitivity case
    stop_rule: str = "pattern_stop"  # pattern_stop | structure | percent
    target_rule: str = "pattern_target"  # pattern_target | fixed_rr
    stop_pct: float = 3.0
    target_rr: float = 2.0
    cost_bps_per_side: float = 10.0
    allow_overlapping_trades: bool = False

    def __post_init__(self):
        if self.entry_rule not in ("signal_close", "next_open"):
            raise ValueError("Unsupported entry rule")
        if self.max_hold_bars < 1 or self.lookback_bars < 30 or self.cooldown_bars < 0:
            raise ValueError("Invalid bar window")
        if not 0 <= self.cost_bps_per_side <= 500:
            raise ValueError("Invalid cost assumption")


@dataclass
class PatternBacktestResult:
    ticker: str
    timeframe: str
    setup_name: str
    pattern_name: str
    indicators_used: List[str]
    market_phase: str
    entry_date: str
    entry_price: float
    stop_price: float
    target_price: float
    exit_date: str
    exit_price: float
    outcome: Outcome
    rr_planned: float
    rr_realized: float
    max_favorable_move: float
    max_adverse_move: float
    time_to_target: Optional[int]
    false_breakout: bool
    stop_distance_pct: float = 0.0
    target_distance_pct: float = 0.0
    rr_outlier: bool = False
    invalid_reason: str = ""
    valid_for_summary: bool = True
    direction: str = "bullish"
    signal_date: str = ""
    exit_reason: str = ""
    gross_rr_realized: float = 0.0
    return_pct: float = 0.0
    cost_pct: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["indicators_used"] = list(self.indicators_used)
        return data


@dataclass
class GroupAccuracy:
    key: str
    sample_size: int = 0
    wins: int = 0
    losses: int = 0
    breakeven: int = 0
    false_breakouts: int = 0
    avg_rr_planned: float = 0.0
    avg_rr_realized: float = 0.0
    avg_time_to_target: float = 0.0
    median_rr_planned: float = 0.0
    false_breakout_rate: float = 0.0
    dependability_score: float = 0.0
    dependability_label: DependabilityLabel = "INSUFFICIENT"
    confidence: ConfidenceLabel = "INSUFFICIENT"

    @property
    def win_rate(self) -> float:
        if self.sample_size == 0:
            return 0.0
        return round(self.wins / self.sample_size * 100, 2)


@dataclass
class PatternAccuracyReport:
    generated_at: str
    config: Dict[str, Any]
    total_trades: int
    missing_data: List[str]
    outcomes: Dict[str, int]
    average_rr_planned: float
    average_rr_realized: float
    average_time_to_target: float
    false_breakout_rate: float
    by_pattern: Dict[str, GroupAccuracy]
    by_indicator: Dict[str, GroupAccuracy]
    by_combo: Dict[str, GroupAccuracy]
    by_timeframe: Dict[str, GroupAccuracy]
    by_market_phase: Dict[str, GroupAccuracy]
    best_timeframes: List[str]
    worst_timeframes: List[str]
    best_combos: List[str] = field(default_factory=list)
    worst_combos: List[str] = field(default_factory=list)
    avoid_list: List[str] = field(default_factory=list)
    key_takeaway: str = ""
    timeframe_validation: List[Dict[str, Any]] = field(default_factory=list)
    valid_trades: int = 0
    invalid_trades: int = 0
    rr_outliers: int = 0
    raw_average_rr_planned: float = 0.0
    capped_average_rr_planned: float = 0.0
    median_rr_planned: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        def group_dict(groups: Dict[str, GroupAccuracy]) -> Dict[str, Any]:
            return {
                k: {
                    "sample_size": v.sample_size,
                    "wins": v.wins,
                    "losses": v.losses,
                    "breakeven": v.breakeven,
                    "win_rate_pct": v.win_rate,
                    "false_breakouts": v.false_breakouts,
                    "avg_rr_planned": v.avg_rr_planned,
                    "avg_rr_realized": v.avg_rr_realized,
                    "median_rr_planned": v.median_rr_planned,
                    "false_breakout_rate": v.false_breakout_rate,
                    "avg_time_to_target": v.avg_time_to_target,
                    "confidence": v.confidence,
                    "dependability_score": v.dependability_score,
                    "dependability_label": v.dependability_label,
                }
                for k, v in groups.items()
            }

        return {
            "generated_at": self.generated_at,
            "config": self.config,
            "total_trades": self.total_trades,
            "valid_trades": self.valid_trades,
            "invalid_trades": self.invalid_trades,
            "rr_outliers": self.rr_outliers,
            "missing_data": self.missing_data,
            "outcomes": self.outcomes,
            "average_rr_planned": self.average_rr_planned,
            "raw_average_rr_planned": self.raw_average_rr_planned,
            "capped_average_rr_planned": self.capped_average_rr_planned,
            "median_rr_planned": self.median_rr_planned,
            "average_rr_realized": self.average_rr_realized,
            "average_time_to_target": self.average_time_to_target,
            "false_breakout_rate": self.false_breakout_rate,
            "by_pattern": group_dict(self.by_pattern),
            "by_indicator": group_dict(self.by_indicator),
            "by_combo": group_dict(self.by_combo),
            "by_timeframe": group_dict(self.by_timeframe),
            "by_market_phase": group_dict(self.by_market_phase),
            "best_timeframes": self.best_timeframes,
            "worst_timeframes": self.worst_timeframes,
            "best_combos": self.best_combos,
            "worst_combos": self.worst_combos,
            "avoid_list": self.avoid_list,
            "key_takeaway": self.key_takeaway,
            "timeframe_validation": self.timeframe_validation,
        }


def confidence_label(sample_size: int) -> ConfidenceLabel:
    if sample_size >= 30:
        return "HIGH"
    if sample_size >= 10:
        return "MEDIUM"
    if sample_size >= 5:
        return "LOW"
    return "INSUFFICIENT"


def map_timeframe(timeframe: str, period: str = "6mo") -> Tuple[str, str]:
    """Map config timeframe label to Yahoo period + interval (Phase 14.8 fix)."""
    tf = timeframe.lower().strip()
    if tf in ("15m", "15min"):
        return "60d", "15m"
    if tf in ("30m", "30min"):
        return "60d", "30m"
    if tf in ("1h", "60m", "hourly"):
        return "730d" if period in ("6mo", "2y", "1y", "max") else period, "1h"
    if tf in ("4h", "240m"):
        return "730d" if period in ("6mo", "2y", "1y", "max") else period, "1h"
    if tf in ("1d", "daily"):
        return period, "1d"
    return period, "1d"


def resample_ohlcv(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    if df is None or df.empty:
        return df
    resampled = df.resample(rule).agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    )
    return resampled.dropna(subset=["Close"])


def _normalize_pattern_filter(name: str) -> str:
    return re.sub(r"\s+", " ", name.lower().strip())


def pattern_matches_filter(pattern_name: str, filters: Optional[List[str]]) -> bool:
    if not filters:
        return True
    norm = _normalize_pattern_filter(pattern_name)
    for f in filters:
        token = _normalize_pattern_filter(f)
        if token in norm or norm in token:
            return True
        if token == "triangle" and "triangle" in norm:
            return True
        if token == "bearish pattern" and any(k in norm for k in BEARISH_PATTERN_KEYWORDS):
            return True
    return False


def _indicator_tags(indicators: IndicatorSnapshot, direction: str) -> List[str]:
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


def _passes_filters(
    indicators: IndicatorSnapshot,
    direction: str,
    config: PatternBacktestConfig,
) -> bool:
    if config.require_rsi_confirmation:
        if direction == "bullish" and indicators.rsi < 50:
            return False
        if direction == "bearish" and indicators.rsi > 50:
            return False
    if config.require_volume_confirmation and indicators.volume_regime != "high":
        return False
    if config.require_ema_trend:
        if direction == "bullish" and not (
            indicators.ema_20 > indicators.ema_200 and indicators.price >= indicators.ema_20
        ):
            return False
        if direction == "bearish" and not (
            indicators.ema_20 < indicators.ema_200 and indicators.price <= indicators.ema_20
        ):
            return False
    return True


def _custom_setups(df: pd.DataFrame, indicators: IndicatorSnapshot, ticker: str, tf: str) -> List[PatternMatch]:
    setups: List[PatternMatch] = []
    if len(df) < 25:
        return setups

    close = float(df["Close"].iloc[-1])
    support = indicators.support
    resistance = indicators.resistance
    prev_close = float(df["Close"].iloc[-4]) if len(df) >= 4 else close

    if support > 0 and prev_close < support and close > support * 1.005:
        stop = support * 0.98
        target = close + (close - stop)
        setups.append(
            PatternMatch(
                pattern="Support Reclaim",
                direction="bullish",
                confidence=0.55,
                risk_reward=abs(target - close) / max(close - stop, 0.01),
                entry_price=round(close, 2),
                stop_loss=round(stop, 2),
                target_price=round(target, 2),
                description=f"{ticker} {tf}: reclaimed support {support:.2f}",
            )
        )

    if resistance > 0 and prev_close > resistance and close < resistance * 0.995:
        stop = resistance * 1.02
        target = close - (stop - close)
        setups.append(
            PatternMatch(
                pattern="Resistance Reclaim",
                direction="bearish",
                confidence=0.55,
                risk_reward=abs(close - target) / max(stop - close, 0.01),
                entry_price=round(close, 2),
                stop_loss=round(stop, 2),
                target_price=round(target, 2),
                description=f"{ticker} {tf}: lost resistance {resistance:.2f}",
            )
        )

    if indicators.ema_20 > indicators.ema_200 > 0 and close > indicators.ema_20:
        stop = min(indicators.ema_20, close * 0.97)
        target = close + (close - stop) * 1.5
        setups.append(
            PatternMatch(
                pattern="EMA Bull Trend",
                direction="bullish",
                confidence=0.5,
                risk_reward=1.5,
                entry_price=round(close, 2),
                stop_loss=round(stop, 2),
                target_price=round(target, 2),
                description=f"{ticker} {tf}: price above EMA20 above EMA200",
            )
        )

    if indicators.ema_20 < indicators.ema_200 and indicators.ema_20 > 0 and close < indicators.ema_20:
        stop = max(indicators.ema_20, close * 1.03)
        target = close - (stop - close) * 1.5
        setups.append(
            PatternMatch(
                pattern="EMA Bear Trend",
                direction="bearish",
                confidence=0.5,
                risk_reward=1.5,
                entry_price=round(close, 2),
                stop_loss=round(stop, 2),
                target_price=round(target, 2),
                description=f"{ticker} {tf}: price below EMA20 below EMA200",
            )
        )

    return setups


def _resolve_trade_levels(
    df: pd.DataFrame,
    bar_idx: int,
    match: PatternMatch,
    snap: IndicatorSnapshot,
    config: PatternBacktestConfig,
) -> Tuple[float, float, float, int]:
    """Apply entry/stop/target rules from config."""
    entry_idx = bar_idx
    if config.entry_rule == "next_open" and bar_idx + 1 < len(df):
        entry_idx = bar_idx + 1
        entry_price = float(df["Open"].iloc[entry_idx])
    else:
        entry_price = float(df["Close"].iloc[bar_idx])

    if config.stop_rule == "structure":
        stop_price = float(snap.support if match.direction == "bullish" else snap.resistance)
        if stop_price <= 0:
            stop_price = float(match.stop_loss)
    elif config.stop_rule == "percent":
        pct = config.stop_pct / 100.0
        stop_price = (
            entry_price * (1 - pct) if match.direction == "bullish" else entry_price * (1 + pct)
        )
    else:
        stop_price = float(match.stop_loss)

    risk = abs(entry_price - stop_price)
    if config.target_rule == "fixed_rr" and risk > 0:
        reward = risk * config.target_rr
        target_price = (
            entry_price + reward if match.direction == "bullish" else entry_price - reward
        )
    else:
        target_price = float(match.target_price)

    # A next-open gap crossing the precommitted stop/target invalidates entry.
    # Do not move an invalid structural stop across entry to manufacture a fill.
    from src.backtest.rr_sanity import validate_trade_geometry

    if validate_trade_geometry(entry_price, stop_price, target_price, match.direction):
        raise ValueError("entry_gap_invalidates_geometry")
    stop_price = enforce_minimum_stop(entry_price, stop_price, match.direction)
    target_price = cap_target_to_max_rr(entry_price, stop_price, target_price, match.direction)

    return entry_price, stop_price, target_price, entry_idx


def _simulate_trade(
    df: pd.DataFrame, entry_idx: int, direction: str, entry_price: float,
    stop_price: float, target_price: float, *, max_hold_bars: int,
    false_breakout_bars: int, entry_at_open: bool = False, cost_bps: float = 0.0,
    details: Optional[Dict[str, Any]] = None,
) -> Tuple[Outcome, float, float, float, float, Optional[int], bool, str, float]:
    """Compatibility tuple over the shared causal execution contract."""
    result = simulate_bracket(df, entry_idx, direction, entry_price, stop_price,
                              target_price, max_hold_bars=max_hold_bars,
                              entry_at_open=entry_at_open, cost_bps=cost_bps,
                              false_breakout_bars=false_breakout_bars)
    if details is not None:
        details.update(result)
    return (result["outcome"], result["rr_planned"], result["rr_realized"],
            result["max_favorable_move"], result["max_adverse_move"],
            result["time_to_target"], result["false_breakout"],
            result["exit_date"], result["exit_price"])


class PatternBacktestEngine:
    """Walk-forward pattern and indicator backtester."""

    def __init__(
        self,
        fetcher: Optional[YahooDataFetcher] = None,
        indicator_engine: Optional[IndicatorEngine] = None,
        pattern_engine: Optional[PatternEngine] = None,
        now_provider: Optional[Callable[[], datetime]] = None,
    ):
        self.fetcher = fetcher or YahooDataFetcher()
        self.indicators = indicator_engine or IndicatorEngine()
        self.patterns = pattern_engine or PatternEngine()
        self.now_provider = now_provider or (lambda: datetime.now(timezone.utc))
        self.data_provenance: Dict[str, Any] = {}
        self.frames: Dict[str, pd.DataFrame] = {}
        self.calculation_errors: List[str] = []

    def run(self, config: PatternBacktestConfig) -> Tuple[List[PatternBacktestResult], List[str]]:
        results: List[PatternBacktestResult] = []
        missing: List[str] = []
        self.calculation_errors = []
        run_now = self.now_provider()
        run_now_utc = pd.Timestamp(run_now)
        if run_now_utc.tzinfo is None:
            run_now_utc = run_now_utc.tz_localize("America/New_York")
        run_now_utc = run_now_utc.tz_convert("UTC")

        for ticker in config.tickers:
            for tf in config.timeframes:
                period, interval = map_timeframe(tf, config.period)
                try:
                    df = self.fetcher.get_data(ticker.upper(), period, interval)
                except Exception:
                    missing.append(f"{ticker}:{tf}")
                    continue
                if df is None or df.empty:
                    missing.append(f"{ticker}:{tf}")
                    continue
                if pd.to_datetime(df.index, utc=True).max() > run_now_utc:
                    missing.append(f"{ticker}:{tf}:future_timestamp")
                    continue
                if tf.lower() in ("4h", "240m"):
                    df = resample_ohlcv(df, "4h")
                df, completeness = completed_bar_view(df, interval, now=run_now)
                try:
                    df = validate_ohlcv(df)
                except ValueError as exc:
                    missing.append(f"{ticker}:{tf}:{exc}")
                    continue
                if len(df) < config.lookback_bars + 5:
                    missing.append(f"{ticker}:{tf}")
                    continue
                key = f"{ticker.upper()}:{tf}"
                self.frames[key] = df
                self.data_provenance[key] = {"data_hash": data_fingerprint(df), "bars": len(df),
                                             "first_bar": str(df.index[0]), "last_bar": str(df.index[-1]),
                                             "source": "YahooDataFetcher", "methodology_version": METHOD_VERSION,
                                             **completeness}
                results.extend(self._backtest_dataframe(df, ticker.upper(), tf, config))

        return results, missing

    def _backtest_dataframe(
        self,
        df: pd.DataFrame,
        ticker: str,
        timeframe: str,
        config: PatternBacktestConfig,
    ) -> List[PatternBacktestResult]:
        trades: List[PatternBacktestResult] = []
        last_signal_bar: Dict[str, int] = {}
        available_after = -1

        start = max(config.lookback_bars, 30)
        end = len(df) - config.max_hold_bars
        if end <= start:
            return trades

        for i in range(start, end):
            if not config.allow_overlapping_trades and i < available_after:
                continue
            window = df.iloc[: i + 1].copy()
            try:
                snap = self.indicators.calculate(window, ticker, timeframe)
            except Exception as exc:
                error = f"{ticker}:{timeframe}:indicator_error:{type(exc).__name__}"
                if error not in self.calculation_errors:
                    self.calculation_errors.append(error)
                continue
            if snap.price <= 0:
                continue

            detected = self.patterns.detect(window, ticker, timeframe)
            detected.extend(_custom_setups(window, snap, ticker, timeframe))

            for match in sorted(detected, key=lambda m: (-m.confidence, m.pattern)):
                if match.confidence < config.min_confidence:
                    continue
                if not pattern_matches_filter(match.pattern, config.pattern_names):
                    continue
                if not _passes_filters(snap, match.direction, config):
                    continue

                key = _normalize_pattern_filter(match.pattern)
                if i - last_signal_bar.get(key, -999) < config.cooldown_bars:
                    continue
                try:
                    entry_price, stop_price, target_price, entry_idx = _resolve_trade_levels(
                        df, i, match, snap, config
                    )
                except ValueError:
                    continue
                if stop_price <= 0 or target_price <= 0 or entry_idx >= len(df) - 1:
                    continue

                (
                    outcome,
                    rr_planned,
                    rr_realized,
                    mfe,
                    mae,
                    time_to_target,
                    false_breakout,
                    exit_date,
                    exit_price,
                ) = _simulate_trade(
                    df,
                    entry_idx,
                    match.direction,
                    entry_price,
                    stop_price,
                    target_price,
                    max_hold_bars=config.max_hold_bars,
                    false_breakout_bars=config.false_breakout_bars,
                    entry_at_open=config.entry_rule == "next_open",
                    cost_bps=config.cost_bps_per_side,
                    details=(execution := {}),
                )

                phase = classify_market_phase(snap, normalize_primary_trend(snap))
                tags = _indicator_tags(snap, match.direction)

                stop_pct, target_pct, rr_outlier, valid_for_summary, invalid_reason = evaluate_rr_sanity(
                    entry_price=entry_price,
                    stop_price=stop_price,
                    target_price=target_price,
                    direction=match.direction,
                    rr_planned=rr_planned,
                )

                trades.append(
                    PatternBacktestResult(
                        ticker=ticker,
                        timeframe=timeframe,
                        setup_name=match.pattern,
                        pattern_name=match.pattern,
                        indicators_used=tags,
                        market_phase=phase,
                        entry_date=str(df.index[entry_idx]),
                        entry_price=entry_price,
                        stop_price=stop_price,
                        target_price=target_price,
                        exit_date=exit_date,
                        exit_price=exit_price,
                        outcome=outcome,
                        rr_planned=rr_planned,
                        rr_realized=rr_realized,
                        max_favorable_move=round(mfe, 4),
                        max_adverse_move=round(mae, 4),
                        time_to_target=time_to_target,
                        false_breakout=false_breakout,
                        stop_distance_pct=stop_pct,
                        target_distance_pct=target_pct,
                        rr_outlier=rr_outlier,
                        invalid_reason=invalid_reason,
                        valid_for_summary=valid_for_summary,
                        direction=match.direction, signal_date=str(df.index[i]),
                        exit_reason=execution["exit_reason"], gross_rr_realized=execution["gross_rr_realized"],
                        return_pct=execution["return_pct"], cost_pct=execution["cost_pct"],
                    )
                )
                last_signal_bar[key] = i
                if not config.allow_overlapping_trades:
                    available_after = execution["exit_idx"]
                    break
        return trades


def _accumulate_group(groups: Dict[str, GroupAccuracy], key: str, trade: PatternBacktestResult) -> None:
    stats = groups.setdefault(key, GroupAccuracy(key=key))
    stats.sample_size += 1
    if trade.outcome == "win":
        stats.wins += 1
    elif trade.outcome == "loss":
        stats.losses += 1
    else:
        stats.breakeven += 1
    if trade.false_breakout:
        stats.false_breakouts += 1

    n = stats.sample_size
    stats.avg_rr_planned = round(((stats.avg_rr_planned * (n - 1)) + trade.rr_planned) / n, 4)
    stats.avg_rr_realized = round(((stats.avg_rr_realized * (n - 1)) + trade.rr_realized) / n, 4)
    if trade.time_to_target is not None:
        prev = stats.avg_time_to_target * max(stats.wins - (1 if trade.outcome == "win" else 0), 0)
        stats.avg_time_to_target = round((prev + trade.time_to_target) / max(stats.wins, 1), 2)
    stats.confidence = confidence_label(stats.sample_size)


def summarize_pattern_accuracy(
    results: List[PatternBacktestResult],
    config: PatternBacktestConfig,
    *,
    missing_data: Optional[List[str]] = None,
) -> PatternAccuracyReport:
    report = PatternAccuracyReport(
        generated_at=datetime.now().isoformat(),
        config=asdict(config),
        total_trades=len(results),
        missing_data=list(missing_data or []),
        outcomes={},
        average_rr_planned=0.0,
        average_rr_realized=0.0,
        average_time_to_target=0.0,
        false_breakout_rate=0.0,
        by_pattern={},
        by_indicator={},
        by_combo={},
        by_timeframe={},
        by_market_phase={},
        best_timeframes=[],
        worst_timeframes=[],
    )

    if not results:
        return report

    rr_stats = summarize_rr_stats(results)
    report.valid_trades = rr_stats.valid_trades
    report.invalid_trades = rr_stats.invalid_trades
    report.rr_outliers = rr_stats.rr_outliers
    report.raw_average_rr_planned = rr_stats.raw_average_rr_planned
    report.capped_average_rr_planned = rr_stats.capped_average_rr_planned
    report.median_rr_planned = rr_stats.median_rr_planned
    report.average_rr_planned = rr_stats.median_rr_planned
    report.average_rr_realized = rr_stats.average_rr_realized

    summary_trades = [t for t in results if t.valid_for_summary]
    if not summary_trades:
        return report

    rr_planned: List[float] = []
    rr_realized: List[float] = []
    ttt: List[int] = []
    false_count = 0
    rr_by_pattern: Dict[str, List[float]] = {}
    rr_by_indicator: Dict[str, List[float]] = {}
    rr_by_combo: Dict[str, List[float]] = {}
    rr_by_timeframe: Dict[str, List[float]] = {}
    rr_by_phase: Dict[str, List[float]] = {}

    for trade in summary_trades:
        report.outcomes[trade.outcome] = report.outcomes.get(trade.outcome, 0) + 1
        _accumulate_group(report.by_pattern, trade.pattern_name, trade)
        _accumulate_group(report.by_timeframe, trade.timeframe, trade)
        _accumulate_group(report.by_market_phase, trade.market_phase, trade)
        rr_by_pattern.setdefault(trade.pattern_name, []).append(trade.rr_planned)
        rr_by_timeframe.setdefault(trade.timeframe, []).append(trade.rr_planned)
        rr_by_phase.setdefault(trade.market_phase, []).append(trade.rr_planned)
        for tag in trade.indicators_used or ["none"]:
            _accumulate_group(report.by_indicator, tag, trade)
            rr_by_indicator.setdefault(tag, []).append(trade.rr_planned)
        combo = combo_display_key(trade.pattern_name, trade.indicators_used)
        _accumulate_group(report.by_combo, combo, trade)
        rr_by_combo.setdefault(combo, []).append(trade.rr_planned)
        if not trade.rr_outlier:
            rr_planned.append(trade.rr_planned)
        rr_realized.append(trade.rr_realized)
        if trade.time_to_target is not None:
            ttt.append(trade.time_to_target)
        if trade.false_breakout:
            false_count += 1

    report.average_time_to_target = round(sum(ttt) / len(ttt), 2) if ttt else 0.0
    report.false_breakout_rate = round(false_count / len(summary_trades) * 100, 2)

    for key, stats in report.by_pattern.items():
        finalize_group_stats(stats, rr_by_pattern.get(key, []))
    for key, stats in report.by_indicator.items():
        finalize_group_stats(stats, rr_by_indicator.get(key, []))
    for key, stats in report.by_combo.items():
        finalize_group_stats(stats, rr_by_combo.get(key, []))
    for key, stats in report.by_timeframe.items():
        finalize_group_stats(stats, rr_by_timeframe.get(key, []))
    for key, stats in report.by_market_phase.items():
        finalize_group_stats(stats, rr_by_phase.get(key, []))

    report.best_timeframes, report.worst_timeframes = rank_timeframes(report.by_timeframe)
    report.best_combos, report.worst_combos = rank_combos(report.by_combo)
    report.avoid_list = build_avoid_list(report.by_combo) + build_avoid_list(report.by_pattern)
    interval_map = {
        tf: ("4h" if tf.lower() in ("4h", "240m") else map_timeframe(tf, config.period)[1])
        for tf in config.timeframes
    }
    report.timeframe_validation = [
        row.to_dict()
        for row in build_timeframe_validation(results, interval_by_timeframe=interval_map)
    ]
    report.key_takeaway = build_key_takeaway(
        report,
        best_combos=report.best_combos,
        worst_combos=report.worst_combos,
        avoid_list=report.avoid_list,
    )
    return report


def format_pattern_accuracy_report(report: PatternAccuracyReport) -> str:
    lines = [
        "=" * 60,
        "PATTERN ACCURACY REPORT",
        "=" * 60,
        f"Total trades: {report.total_trades}",
        f"Valid trades: {report.valid_trades}",
        f"Invalid trades: {report.invalid_trades}",
        f"R/R outliers: {report.rr_outliers}",
        f"Outcomes (valid only): {report.outcomes}",
        f"Average R/R planned (median): {report.average_rr_planned}",
        f"Raw average R/R planned:     {report.raw_average_rr_planned}",
        f"Capped average R/R planned:  {report.capped_average_rr_planned}",
        f"Median R/R planned:          {report.median_rr_planned}",
        f"Average R/R realized:        {report.average_rr_realized}",
        f"Average time to target: {report.average_time_to_target} bars",
        f"False breakout rate: {report.false_breakout_rate}%",
    ]
    if report.missing_data:
        lines.append(f"Missing data: {', '.join(report.missing_data)}")

    lines.extend(["", "Win rate by pattern:"])
    for name, stats in sorted(
        report.by_pattern.items(),
        key=lambda x: (-x[1].dependability_score, -x[1].win_rate),
    ):
        lines.append(
            f"  · {name}: {stats.win_rate}% ({stats.wins}/{stats.sample_size}) "
            f"R/R {stats.avg_rr_realized} false={stats.false_breakout_rate}% "
            f"[{stats.dependability_label}]"
        )

    lines.extend(["", "Win rate by indicator:"])
    for name, stats in sorted(
        report.by_indicator.items(),
        key=lambda x: (-x[1].dependability_score, -x[1].win_rate),
    )[:8]:
        lines.append(
            f"  · {name}: {stats.win_rate}% ({stats.wins}/{stats.sample_size}) "
            f"[{stats.dependability_label}]"
        )

    lines.extend(format_timeframe_table(report.by_timeframe))
    if report.timeframe_validation:
        rows = [TimeframeValidation(**row) for row in report.timeframe_validation]
        lines.extend(format_timeframe_validation_table(rows))
    lines.extend(["", f"Best timeframes: {', '.join(report.best_timeframes) or '(none)'}"])
    lines.extend([f"Worst timeframes: {', '.join(report.worst_timeframes) or '(none)'}"])
    lines.extend(format_combo_section("Best pattern combos", report.best_combos, report.by_combo))
    lines.extend(format_combo_section("Worst pattern combos", report.worst_combos, report.by_combo))
    lines.extend(["", "Pattern + indicator combos (all):"])
    for name, stats in sorted(
        report.by_combo.items(),
        key=lambda x: (-x[1].dependability_score, -x[1].sample_size),
    )[:12]:
        lines.append(
            f"  · {name}: {stats.win_rate}% ({stats.wins}/{stats.sample_size}) "
            f"R/R {stats.avg_rr_realized} false={stats.false_breakout_rate}% "
            f"[{stats.dependability_label}]"
        )
    lines.extend(["", "Avoid list:"])
    if report.avoid_list:
        for item in report.avoid_list[:10]:
            lines.append(f"  · {item}")
    else:
        lines.append("  (none)")
    lines.extend(["", f"Key takeaway: {report.key_takeaway}"])
    lines.append("=" * 60)
    return "\n".join(lines)


def write_pattern_reports(
    results: List[PatternBacktestResult],
    report: PatternAccuracyReport,
    *,
    output_dir: str = "reports",
) -> Dict[str, str]:
    from src.app.storage import runtime_path

    out = runtime_path(output_dir)  # unchanged unless THESIQ_REPORTS_DIR (or DATA/LOGS) is set
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")

    results_csv = out / f"backtest_results_{stamp}.csv"
    accuracy_csv = out / f"pattern_accuracy_{stamp}.csv"
    accuracy_json = out / f"pattern_accuracy_{stamp}.json"

    if results:
        with open(results_csv, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(results[0].to_dict().keys()))
            writer.writeheader()
            for row in results:
                payload = row.to_dict()
                payload["indicators_used"] = ",".join(row.indicators_used)
                writer.writerow(payload)

    with open(accuracy_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "group_type",
                "group_key",
                "sample_size",
                "wins",
                "losses",
                "win_rate_pct",
                "false_breakouts",
                "avg_rr_planned",
                "avg_rr_realized",
                "median_rr_planned",
                "false_breakout_rate",
                "avg_time_to_target",
                "confidence",
                "dependability_score",
                "dependability_label",
            ]
        )
        for group_type, groups in (
            ("pattern", report.by_pattern),
            ("indicator", report.by_indicator),
            ("combo", report.by_combo),
            ("timeframe", report.by_timeframe),
            ("market_phase", report.by_market_phase),
        ):
            for key, stats in groups.items():
                writer.writerow(
                    [
                        group_type,
                        key,
                        stats.sample_size,
                        stats.wins,
                        stats.losses,
                        stats.win_rate,
                        stats.false_breakouts,
                        stats.avg_rr_planned,
                        stats.avg_rr_realized,
                        stats.median_rr_planned,
                        stats.false_breakout_rate,
                        stats.avg_time_to_target,
                        stats.confidence,
                        stats.dependability_score,
                        stats.dependability_label,
                    ]
                )

    with open(accuracy_json, "w", encoding="utf-8") as f:
        json.dump(report.to_dict(), f, indent=2)

    paths = {"accuracy_json": str(accuracy_json), "accuracy_csv": str(accuracy_csv)}
    if results:
        paths["results_csv"] = str(results_csv)
    return paths


def parse_tickers_from_argv(default: Optional[List[str]] = None) -> List[str]:
    if "--tickers" in sys.argv:
        idx = sys.argv.index("--tickers")
        tickers = []
        for arg in sys.argv[idx + 1 :]:
            if arg.startswith("--"):
                break
            tickers.extend(arg.split(","))
        return [t.strip().upper() for t in tickers if t.strip()]
    return default or []
