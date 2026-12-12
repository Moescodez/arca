"""Tests for persistent earnings history cache."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from src.data.earnings_history.cache import cache_path, write_earnings_history_cache
from src.data.earnings_history.merge import merge_earnings_event_sources, seed_events_from_runup_reports
from src.data.earnings_history.queries import get_last_earnings_date, get_earnings_events
from src.data.earnings_history.refresh import refresh_earnings_history_for_ticker


@pytest.fixture
def history_dir(tmp_path, monkeypatch):
    monkeypatch.setattr("src.data.earnings_history.cache.EARNINGS_HISTORY_CACHE_DIR", tmp_path)
    return tmp_path


def test_merge_deduplicates_by_date():
    alpha = [{"earnings_date": "2025-05-01", "source": "alpha_vantage_reported_date", "eps_actual": 1.2}]
    finnhub = [{"earnings_date": "2025-05-01", "source": "finnhub_calendar", "eps_estimate": 1.0}]
    with patch("src.research.earnings_runup_study._alpha_vantage_earnings_events", return_value=alpha), patch(
        "src.research.earnings_runup_study._yahoo_earnings_events", return_value=[]
    ), patch("src.research.earnings_runup_study._finnhub_earnings_events", return_value=finnhub), patch(
        "src.research.earnings_runup_study._read_finnhub_cache_events", return_value=[]
    ):
        events, _warnings, _counts = merge_earnings_event_sources("TEST", include_future=False)
    assert len(events) == 1
    assert events[0]["eps_actual"] == 1.2
    assert "finnhub" in events[0]["source"]


def test_refresh_writes_cache(history_dir):
    sample = [
        {"earnings_date": "2024-01-25", "source": "alpha_vantage_reported_date"},
        {"earnings_date": "2024-04-25", "source": "alpha_vantage_reported_date"},
        {"earnings_date": "2024-07-25", "source": "alpha_vantage_reported_date"},
        {"earnings_date": "2024-10-25", "source": "alpha_vantage_reported_date"},
        {"earnings_date": "2025-01-29", "source": "alpha_vantage_reported_date"},
        {"earnings_date": "2025-04-29", "source": "alpha_vantage_reported_date"},
        {"earnings_date": "2027-08-01", "source": "finnhub_calendar"},
    ]
    with patch(
        "src.data.earnings_history.refresh.merge_earnings_event_sources",
        return_value=(sample, [], {"alpha_vantage": 6, "finnhub_calendar": 1}),
    ), patch("src.data.earnings_history.refresh.seed_events_from_runup_reports", return_value=[]):
        payload = refresh_earnings_history_for_ticker("PLTR")
    assert payload["past_event_count"] == 6
    assert payload["backtest_ready"] is True
    assert payload["last_earnings_date"] == "2025-04-29"
    assert payload["next_earnings_date"] == "2027-08-01"
    assert cache_path("PLTR").exists()


def test_get_earnings_events_uses_fresh_cache(history_dir):
    payload = {
        "fetched_at": "2099-01-01T00:00:00+00:00",
        "past_events": [{"earnings_date": "2025-04-29", "source": "test"}],
        "warnings": [],
    }
    write_earnings_history_cache("AMD", payload)
    events, _warnings, from_cache = get_earnings_events("AMD", refresh_if_stale=False)
    assert from_cache is True
    assert len(events) == 1
    assert events[0]["earnings_date"] == "2025-04-29"


def test_get_last_earnings_date(history_dir):
    write_earnings_history_cache(
        "NVDA",
        {
            "fetched_at": "2099-01-01T00:00:00+00:00",
            "last_earnings_date": "2026-05-20",
            "past_events": [],
        },
    )
    assert get_last_earnings_date("NVDA", refresh_if_stale=False) == "2026-05-20"


def test_seed_from_runup_report(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    reports.mkdir()
    report = {
        "events": [
            {"earnings_date": "2024-05-06", "fiscal_quarter": "Q1 2024", "eps_actual": 0.4},
            {"earnings_date": "2024-08-05", "fiscal_quarter": "Q2 2024", "eps_actual": 0.5},
        ]
    }
    (reports / "earnings_runup_PLTR_test.json").write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setattr("configs.earnings_history.REPO_ROOT", tmp_path)
    seeded = seed_events_from_runup_reports("PLTR")
    assert len(seeded) == 2
    assert seeded[0]["earnings_date"] == "2024-05-06"


def test_build_earnings_timing_context(history_dir):
    from datetime import date, timedelta

    from src.data.earnings_history.cache import write_earnings_history_cache
    from src.data.earnings_history.timing import build_earnings_timing_context

    next_d = date.today() + timedelta(days=20)
    write_earnings_history_cache(
        "PLTR",
        {
            "fetched_at": "2099-01-01T00:00:00+00:00",
            "last_earnings_date": "2025-04-29",
            "next_earnings_date": next_d.isoformat(),
            "past_event_count": 10,
            "backtest_ready": True,
            "future_events": [
                {
                    "earnings_date": next_d.isoformat(),
                    "fiscal_quarter": "Q2 2026",
                    "actual_release_timing": "after-hours",
                },
                {
                    "earnings_date": (next_d + timedelta(days=90)).isoformat(),
                    "fiscal_quarter": "Q3 2026",
                    "actual_release_timing": "premarket",
                },
            ],
        },
    )
    ctx = build_earnings_timing_context("PLTR", thesis_window_days=30)
    assert ctx["next_earnings_date"] == next_d.isoformat()
    assert ctx["days_until_next_earnings"] == 20
    assert ctx["in_thesis_window"] is True
    assert ctx["timing_phase"] == "in_thesis_window"
    assert ctx["report_timing"] == "After market close (AMC)"
    assert len(ctx["future_events"]) == 2
    assert "pre-earnings window" in ctx["trade_timing_note"].lower()
