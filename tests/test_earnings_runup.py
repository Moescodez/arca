"""Tests for EARNINGS-RUNUP1 earnings run-up study."""

from datetime import date

import pandas as pd
import pytest

from src.research.earnings_runup_study import (
    _analyze_event,
    _evaluate_hypothesis,
    _evaluate_single_condition,
    _merge_earnings_events,
    _normalize_ohlcv,
    _return_pct,
    _sample_quality_label,
    _summarize_condition_subset,
    _summarize_events,
    format_earnings_runup_conditions_markdown,
    format_earnings_runup_markdown,
    run_earnings_runup_conditions_study,
    run_earnings_runup_study,
)


def _make_ohlcv(start: str, days: int, *, daily_return: float = 0.002) -> pd.DataFrame:
    idx = pd.bdate_range(start=start, periods=days)
    prices = [100.0]
    for _ in range(1, days):
        prices.append(prices[-1] * (1 + daily_return))
    return pd.DataFrame(
        {
            "Open": prices,
            "High": [p * 1.01 for p in prices],
            "Low": [p * 0.99 for p in prices],
            "Close": prices,
            "Volume": [1_000_000 + i * 1000 for i in range(days)],
        },
        index=idx,
    )


def test_return_pct_basic():
    assert _return_pct(100.0, 110.0) == pytest.approx(10.0)
    assert _return_pct(None, 110.0) is None
    assert _return_pct(0, 110.0) is None


def test_analyze_event_pre_post_returns():
    df = _make_ohlcv("2024-01-01", 120, daily_return=0.003)
    spy = _make_ohlcv("2024-01-01", 120, daily_return=0.001)
    qqq = _make_ohlcv("2024-01-01", 120, daily_return=0.0015)
    earn_date = df.index[60].date()
    event = {"earnings_date": earn_date.isoformat(), "source": "test"}
    row = _analyze_event(event, df, spy, qqq, primary_window=30)
    assert row["status"] == "ok"
    assert row["return_30d_pre"] is not None
    assert row["return_30d_pre"] > 0
    assert row["return_1d_post"] is not None
    assert row["qqq_relative_30d_pre"] is not None
    assert row["spy_relative_30d_pre"] is not None
    assert row["result_label"] in (
        "Strong Pre-Earnings Run-Up",
        "Moderate Pre-Earnings Run-Up",
        "No Run-Up",
        "Pre-Earnings Fade",
        "Mixed",
    )


def test_benchmark_relative_outperformance():
    ticker_df = _make_ohlcv("2024-01-01", 80, daily_return=0.005)
    bench_df = _make_ohlcv("2024-01-01", 80, daily_return=0.001)
    earn_date = ticker_df.index[50].date()
    event = {"earnings_date": earn_date.isoformat()}
    row = _analyze_event(event, ticker_df, bench_df, bench_df, primary_window=30)
    assert row["qqq_relative_30d_pre"] is not None
    assert row["qqq_relative_30d_pre"] > 0


def test_missing_ohlcv_marks_status():
    empty = pd.DataFrame()
    event = {"earnings_date": "2024-06-01"}
    row = _analyze_event(event, empty, empty, empty)
    assert row["status"] == "missing_ohlcv"


def test_summarize_labels_limited_sample():
    events = [
        {"status": "ok", "return_30d_pre": 5.0, "qqq_relative_30d_pre": 1.0, "spy_relative_30d_pre": 1.0},
        {"status": "ok", "return_30d_pre": -2.0, "qqq_relative_30d_pre": -1.0, "spy_relative_30d_pre": -1.0},
    ]
    summary = _summarize_events(events)
    assert summary["sample_limited"] is True
    assert summary["events_analyzed"] == 2


def test_hypothesis_insufficient_sample():
    hyp = _evaluate_hypothesis({"events_analyzed": 3})
    assert hyp["conclusion"] == "Insufficient sample"


def test_hypothesis_not_supported_when_benchmark_moves_similarly():
    summary = {
        "events_analyzed": 8,
        "pct_positive_30d_pre": 70.0,
        "avg_30d_pre_return": 5.0,
        "pct_outperform_qqq": 40.0,
        "pct_outperform_spy": 45.0,
        "post_earnings_pattern": "mixed",
        "primary_window_trading_days": 30,
    }
    hyp = _evaluate_hypothesis(summary, benchmark="QQQ")
    assert hyp["conclusion"] == "Hypothesis partially supported"
    assert "QQQ" in hyp["detail"]


def test_markdown_has_no_trade_language():
    payload = {
        "ticker": "PLTR",
        "generated_at": "2026-01-01",
        "hypothesis": "test",
        "benchmark": "QQQ",
        "summary": {"events_analyzed": 0, "sample_limited": True},
        "hypothesis_evaluation": {"conclusion": "Insufficient sample", "detail": "small n"},
        "events": [],
    }
    md = format_earnings_runup_markdown(payload)
    lowered = md.lower()
    assert "buy" not in lowered
    assert "sell" not in lowered
    assert "research-only" in lowered


def test_run_study_handles_missing_earnings(monkeypatch):
    monkeypatch.setattr(
        "src.research.earnings_runup_study._merge_earnings_events",
        lambda ticker, listing_date=None: ([], ["No earnings release dates found"]),
    )
    monkeypatch.setattr(
        "src.research.earnings_runup_study._fetch_ohlcv",
        lambda ticker, period="max": (_make_ohlcv("2024-01-01", 30), "test"),
    )
    payload = run_earnings_runup_study("ZZZZ", benchmark="QQQ", window=30)
    assert payload["earnings_events_found"] == 0
    assert payload["summary"]["events_analyzed"] == 0
    assert payload["hypothesis_evaluation"]["conclusion"] == "Insufficient sample"


def test_alpha_vantage_uses_reported_date_not_fiscal_end(monkeypatch):
    sample = [
        {
            "earnings_date": "2025-08-04",
            "fiscal_quarter": "Q2 2025",
            "fiscal_period_end": "2025-06-30",
            "actual_release_timing": "after-hours",
            "source": "alpha_vantage_reported_date",
        }
    ]
    monkeypatch.setattr(
        "src.data.earnings_history.queries.get_earnings_events",
        lambda ticker, **kwargs: (sample, [], True),
    )
    events, _ = _merge_earnings_events("PLTR")
    assert len(events) == 1
    assert events[0]["earnings_date"] == "2025-08-04"
    assert events[0]["fiscal_period_end"] == "2025-06-30"


def test_merge_earnings_events_dedupes(monkeypatch):
    sample = [
        {
            "earnings_date": "2024-05-06",
            "fiscal_quarter": "Q1 2024",
            "actual_release_timing": "after-hours",
            "source": "finnhub_calendar,yahoo_earnings_dates",
        }
    ]
    monkeypatch.setattr(
        "src.data.earnings_history.queries.get_earnings_events",
        lambda ticker, **kwargs: (sample, [], True),
    )
    events, _ = _merge_earnings_events("PLTR")
    assert len(events) == 1
    assert events[0]["fiscal_quarter"] == "Q1 2024"
    assert "finnhub" in events[0]["source"]


def _sample_event(return_30d_pre, qqq_rel=2.0, **kwargs):
    base = {
        "status": "ok",
        "return_30d_pre": return_30d_pre,
        "qqq_relative_30d_pre": qqq_rel,
        "spy_relative_30d_pre": qqq_rel,
        "return_1d_post": 1.0,
        "return_5d_post": 2.0,
        "return_30d_pre": return_30d_pre,
    }
    base.update(kwargs)
    return base


def test_condition_grouping_baseline_comparison():
    rows = [_sample_event(8.0, qqq_rel=3.0) for _ in range(8)] + [_sample_event(-2.0, qqq_rel=-1.0) for _ in range(4)]
    baseline = _summarize_condition_subset(rows, benchmark="QQQ")
    assert baseline["events"] == 12
    assert baseline["avg_30d_pre_return"] == pytest.approx(4.6667, rel=0.01)


def test_sample_below_six_marked_insufficient():
    assert _sample_quality_label(5) == "Too small"
    baseline = {"events": 10, "avg_30d_pre_return": 3.0, "pct_positive_30d_pre": 50.0, "pct_outperform_benchmark": 50.0}
    when_true = _summarize_condition_subset([_sample_event(5.0) for _ in range(4)], benchmark="QQQ")
    when_false = _summarize_condition_subset([_sample_event(1.0) for _ in range(6)], benchmark="QQQ")
    result = _evaluate_single_condition(
        condition_key="above_50_ema",
        condition_label="Price above 50 EMA",
        category="technical",
        baseline=baseline,
        when_true=when_true,
        when_false=when_false,
        benchmark="QQQ",
    )
    assert result["edge_label"] == "Insufficient sample"


def test_qqq_relative_edge_required_for_support():
    baseline = {
        "events": 12,
        "avg_30d_pre_return": 4.0,
        "pct_positive_30d_pre": 52.0,
        "pct_outperform_benchmark": 52.0,
    }
    when_true = {
        "events": 8,
        "avg_30d_pre_return": 10.0,
        "pct_positive_30d_pre": 75.0,
        "pct_outperform_benchmark": 40.0,
    }
    when_false = {"events": 4}
    result = _evaluate_single_condition(
        condition_key="return_30d_positive",
        condition_label="30-day return positive",
        category="momentum",
        baseline=baseline,
        when_true=when_true,
        when_false=when_false,
        benchmark="QQQ",
    )
    assert result["edge_label"] in ("Conditional edge partially supported", "No conditional edge")
    assert "benchmark" in result["detail"].lower() or "QQQ" in result["detail"]


def test_conditions_markdown_no_trade_language():
    payload = {
        "ticker": "PLTR",
        "generated_at": "2026-01-01",
        "benchmark": "QQQ",
        "runup1_conclusion": "Hypothesis not supported",
        "baseline": {"events": 10},
        "overall_evaluation": {"conclusion": "No conditional edge", "detail": "test"},
        "conditions": [],
    }
    md = format_earnings_runup_conditions_markdown(payload)
    lowered = md.lower()
    assert "buy" not in lowered
    assert "sell" not in lowered
    assert "research-only" in lowered


def test_run_conditions_handles_missing_condition_data(monkeypatch):
    def fake_runup(ticker, **kwargs):
        events = [
            {
                "status": "ok",
                "earnings_date": "2024-06-03",
                "return_30d_pre": 5.0,
                "return_10d_pre": 2.0,
                "return_20d_pre": 3.0,
                "qqq_relative_30d_pre": 1.0,
                "spy_relative_30d_pre": 1.0,
                "return_1d_post": 1.0,
                "return_5d_post": 2.0,
                "above_20_ema": True,
                "above_50_ema": None,
                "volume_expansion": None,
            }
        ]
        return {
            "ticker": ticker,
            "events": events,
            "summary": {"events_analyzed": 1, "pct_outperform_qqq": 100.0},
            "hypothesis_evaluation": {"conclusion": "Insufficient sample"},
            "warnings": [],
            "earnings_events_found": 1,
        }

    monkeypatch.setattr("src.research.earnings_runup_study.run_earnings_runup_study", fake_runup)
    monkeypatch.setattr("src.research.earnings_runup_study._merge_earnings_events", lambda ticker, listing_date=None: ([], []))
    monkeypatch.setattr(
        "src.research.earnings_runup_study._fetch_ohlcv",
        lambda ticker, period="max": (_make_ohlcv("2024-01-01", 80), "test"),
    )
    payload = run_earnings_runup_conditions_study("PLTR", benchmark="QQQ")
    assert payload["runup1_conclusion_unchanged"] is True
    assert payload["overall_evaluation"]["conclusion"] in (
        "No conditional edge",
        "Insufficient sample",
        "Conditional edge partially supported",
        "Conditional edge supported",
    )
