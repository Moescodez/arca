"""
Phase BT1 — Research Board historical backtester (point-in-time, no lookahead).
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from src.backtest.validation_lab.common import (
    RESEARCH_BOARD_SCHEMA_VERSION,
    STRATEGY_CONTRACT_ID,
    ValidationLabConfig,
    aggregate_dimension,
    assert_research_wording,
    canonical_payload_sha256,
    compute_forward_metrics,
    detect_regime,
    map_research_classification,
    timestamp_slug,
    validation_strategy_identity_hash,
    validation_subject_hash,
)
from src.data.multi_source_market_data import fetch_ohlcv_multi
from src.data.point_in_time_fundamentals import fundamentals_available_as_of
from src.journal.records import build_ticker_record
from src.opportunity.tiers import classify_opportunity_tier
from src.processors.indicators import IndicatorEngine
from src.processors.patterns import PatternEngine
from src.processors.sentiment_analyzer import SentimentAnalyzer
from src.scoring.rules_grader import RulesGrader


DIMENSIONS = (
    "research_classification",
    "setup_label",
    "fundamentals_label",
    "catalyst_label",
    "backtest_edge_label",
    "risk_status",
    "options_label",
    "market_regime",
    "volatility_regime",
    "ticker",
)


def _build_point_in_time_record(
    ticker: str,
    df_slice: pd.DataFrame,
    *,
    skip_news: bool = True,
) -> Dict[str, Any]:
    """Build research record using only data up to last bar in df_slice."""
    engine = IndicatorEngine()
    indicators = engine.calculate(df_slice, ticker)
    patterns = PatternEngine().detect(df_slice, ticker)
    sentiment = SentimentAnalyzer()._skipped_sentiment(ticker) if skip_news else None
    grader = RulesGrader()
    rules = grader.grade(
        indicators,
        patterns=patterns,
        sentiment_data=sentiment,
        data_status={"market_data": "available", "news": "skipped" if skip_news else "missing"},
    )
    record = build_ticker_record(
        rules,
        indicators,
        patterns=patterns,
        sentiment=sentiment,
        market_data_status="available",
        df=df_slice,
    )
    record["setup_label"] = rules.setup_grade
    record["trade_bias"] = rules.bias
    record["fundamentals_label"] = record.get("company_evaluation_label") or "Missing Data"
    record["catalyst_label"] = record.get("catalyst_type") or "unknown"
    record["backtest_edge_label"] = record.get("historical_dependability_label") or "INSUFFICIENT"
    record["options_label"] = record.get("options_label") or "Needs Chain Check"
    record["setup_style"] = record.get("setup_style") or "standard"
    record["pattern"] = (record.get("patterns") or ["none"])[0] if record.get("patterns") else "none"
    regimes = detect_regime(indicators)
    record.update(regimes)
    record["opportunity_tier"] = classify_opportunity_tier(record)
    record["research_classification"] = map_research_classification(record)
    record["risk_gate"] = record.get("risk_status") or "unknown"
    return record


def run_research_board_backtest(config: ValidationLabConfig, *, frames=None) -> Dict[str, Any]:
    step = config.step_bars * (2 if config.fast else 1)
    max_h = max(config.horizons) if config.horizons else 60
    samples: List[Dict[str, Any]] = []
    missing: List[str] = []
    cache_hits = 0
    cache_misses = 0
    stale_cache_count = 0
    sources_used: Dict[str, int] = {}
    quota = max(1, config.max_samples // max(1, len(config.tickers))) if config.max_samples else None

    for ticker in config.tickers:
        if frames is not None:
            from src.data.data_contracts import OHLCVFrameMeta

            df = frames.get(ticker, pd.DataFrame())
            ohlcv_meta = OHLCVFrameMeta(ticker=ticker, source="frozen_validation_input", rows=len(df))
        else:
            df, ohlcv_meta = fetch_ohlcv_multi(ticker, config.period, prefer_cache=True)
        src = ohlcv_meta.source or "empty"
        sources_used[src] = sources_used.get(src, 0) + 1
        if ohlcv_meta.cache_used:
            cache_hits += 1
        else:
            cache_misses += 1
        if ohlcv_meta.stale_cache_warning:
            stale_cache_count += 1
        if df is None or df.empty or len(df) < 80:
            missing.append(ticker)
            continue
        # Preserve pre-window observations for indicator warmup. Bound signals
        # and labels separately so forward outcomes never cross the window end.
        dates = pd.to_datetime(df.index, utc=True)
        if config.end:
            df = df[dates <= pd.to_datetime(config.end, utc=True) + pd.Timedelta(days=1) - pd.Timedelta(nanoseconds=1)]
        if len(df) < 80:
            missing.append(ticker)
            continue

        start_idx = 60
        end_idx = len(df) - max_h - 1
        if end_idx <= start_idx:
            missing.append(ticker)
            continue

        count = 0
        for i in range(start_idx, end_idx, step):
            if quota is not None and count >= quota:
                break
            if config.start and pd.to_datetime(df.index[i], utc=True) < pd.to_datetime(config.start, utc=True):
                continue
            if config.max_samples and len(samples) >= config.max_samples:
                break
            df_slice = df.iloc[: i + 1].copy()
            try:
                record = _build_point_in_time_record(
                    ticker, df_slice, skip_news=config.skip_news
                )
            except Exception:
                continue
            entry_price = float(df_slice["Close"].iloc[-1])
            entry_date = str(df_slice.index[-1])[:10]
            fwd = compute_forward_metrics(
                df, i, entry_price, record.get("trade_bias") or "long", config.horizons
            )
            pit = fundamentals_available_as_of(entry_date)
            sample = {
                "ticker": ticker,
                "entry_date": entry_date,
                "entry_price": entry_price,
                "volume_regime": record.get("volume_regime"),
                **pit,
                "research_classification": record.get("research_classification"),
                "setup_label": record.get("setup_label"),
                "fundamentals_label": record.get("fundamentals_label"),
                "catalyst_label": record.get("catalyst_label"),
                "backtest_edge_label": record.get("backtest_edge_label"),
                "risk_status": record.get("risk_status"),
                "risk_gate": record.get("risk_gate"),
                "options_label": record.get("options_label"),
                "setup_style": record.get("setup_style"),
                "pattern": record.get("pattern"),
                "market_regime": record.get("market_regime"),
                "volatility_regime": record.get("volatility_regime"),
                "opportunity_tier": record.get("opportunity_tier"),
                **fwd,
            }
            samples.append(sample)
            count += 1

    aggregates: Dict[str, List[Dict]] = {}
    primary_h = 5 if 5 in config.horizons else config.horizons[0]
    for dim in DIMENSIONS:
        aggregates[dim] = aggregate_dimension(samples, dim, horizon=primary_h)
    for h in config.horizons:
        aggregates[f"horizon_{h}d"] = aggregate_dimension(samples, "research_classification", horizon=h)

    from src.backtest.transaction_costs import apply_costs_to_samples

    primary_h_key = f"return_{primary_h}d"
    samples = apply_costs_to_samples(samples, primary_h_key)

    label_dist: Dict[str, int] = {}
    for s in samples:
        key = str(s.get("research_classification") or "unknown")
        label_dist[key] = label_dist.get(key, 0) + 1

    payload = {
        "schema_version": RESEARCH_BOARD_SCHEMA_VERSION,
        "strategy_contract_id": STRATEGY_CONTRACT_ID,
        "strategy_identity_hash": validation_strategy_identity_hash(),
        "validation_subject_hash": validation_subject_hash(config),
        "generated_at": datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "config": asdict(config),
        "sample_count": len(samples),
        "missing_tickers": missing,
        "samples": samples,
        "aggregates": aggregates,
        "primary_horizon": primary_h,
        "no_lookahead": True,
        "execution_scope": "Close-to-close forward-label study, not executable trade simulation or option P&L.",
        "window_end_bounds_outcomes": True,
        "pre_window_warmup_retained": True,
        "sample_quota_per_ticker": quota,
        "historical_data_source": sources_used,
        "cache_used": cache_hits > 0,
        "stale_cache_count": stale_cache_count,
        "source_confidence_score": 70 if cache_hits and not stale_cache_count else 50 if cache_hits else 40,
        "data_stats": {
            "cache_hits": cache_hits,
            "cache_misses": cache_misses,
            "missing_tickers": len(missing),
            "sources_used": sources_used,
            "stale_cache_count": stale_cache_count,
        },
        "single_source_warning": len(sources_used) <= 1 and len(samples) > 0,
        "label_distribution": label_dist,
        "horizons_tested": list(config.horizons),
        "insufficient_sample_warning": len(samples) < 30,
        "requires_human_approval_for_rule_changes": True,
        "cost_model_status": "stock_etf_friction_v1 applied to samples",
        "fundamentals_pit_disclosure": "See fundamentals_pit_safe per sample",
        "disclaimer": "Research validation only — not profitability claims.",
    }
    payload["report_receipt_hash"] = canonical_payload_sha256(payload)
    return payload


def write_research_board_backtest_reports(payload: Dict[str, Any]) -> Dict[str, str]:
    from src.backtest.validation_lab.common import REPORTS

    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = timestamp_slug()
    json_path = REPORTS / f"research_board_backtest_{ts}.json"
    csv_path = REPORTS / f"research_board_backtest_{ts}.csv"
    md_path = REPORTS / f"research_board_backtest_{ts}.md"

    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    samples = payload.get("samples") or []
    if samples:
        import csv

        fields = list(samples[0].keys())
        with open(csv_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(samples)

    lines = [
        "# Research Board Historical Backtest",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**Samples:** {payload.get('sample_count')}",
        f"**No lookahead:** {payload.get('no_lookahead')}",
        "",
        f"*{payload.get('disclaimer')}*",
        "",
        "## By Research Classification",
        "",
    ]
    for row in (payload.get("aggregates") or {}).get("research_classification") or []:
        lines.append(
            f"- **{row['label']}** (n={row['count']}): avg {row['avg_return']}% | "
            f"median {row['median_return']}% | win {row['win_rate']}% | {row['robustness']}"
        )
    md_text = "\n".join(lines)
    assert_research_wording(md_text)
    md_path.write_text(md_text, encoding="utf-8")

    return {
        "json": str(json_path),
        "csv": str(csv_path) if samples else "",
        "markdown": str(md_path),
    }


def format_backtest_console(payload: Dict[str, Any]) -> str:
    ds = payload.get("data_stats") or {}
    lines = [
        "",
        "RESEARCH BOARD BACKTEST (validation lab — research only)",
        f"Samples: {payload.get('sample_count')} | Missing tickers: {payload.get('missing_tickers') or 'none'}",
        f"Data: cache_hits={ds.get('cache_hits')} cache_misses={ds.get('cache_misses')} sources={ds.get('sources_used')}",
        f"No lookahead: {payload.get('no_lookahead')}",
    ]
    if payload.get("insufficient_sample_warning"):
        lines.append("  ⚠️  Insufficient samples (<30) — do not treat as validated edge")
    for row in (payload.get("aggregates") or {}).get("research_classification") or []:
        lines.append(
            f"  · {row['label']}: n={row['count']} avg={row['avg_return']}% "
            f"win={row['win_rate']}% [{row['robustness']}]"
        )
    return "\n".join(lines)
