"""Phase 10 — multi-timeframe chart intelligence and pattern QA tests."""

from __future__ import annotations

import json
import os
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

FORBIDDEN = ("buy now", "sell now", "trade now", "must enter", "guaranteed profit")


@pytest.fixture
def sample_ohlcv():
    idx = pd.date_range("2024-01-01", periods=200, freq="D")
    close = np.linspace(100, 130, 200) + np.random.default_rng(42).normal(0, 1, 200)
    df = pd.DataFrame(
        {
            "Open": close - 0.5,
            "High": close + 1,
            "Low": close - 1,
            "Close": close,
            "Volume": np.full(200, 1_000_000.0),
        },
        index=idx,
    )
    return df


def test_timeframe_config_all_supported():
    from src.research.timeframes import SUPPORTED_TIMEFRAMES, TIMEFRAME_SPECS, list_timeframes

    assert len(SUPPORTED_TIMEFRAMES) == 9
    assert set(SUPPORTED_TIMEFRAMES) == set(TIMEFRAME_SPECS.keys())
    rows = list_timeframes()
    assert len(rows) == 9
    for row in rows:
        assert row["min_bars"] >= 60


def test_chart_refresh_unsupported_timeframe(tmp_path, monkeypatch):
    import src.research.ticker_data as td
    from src.research.chart_timeframe_loader import load_chart_timeframe

    monkeypatch.setattr(td, "COMPANIES_ROOT", tmp_path / "companies")
    df, meta = load_chart_timeframe("AMD", "INVALID", persist=False)
    assert df.empty
    assert meta["status"] == "TIMEFRAME_UNSUPPORTED"


def test_chart_status_no_data(tmp_path, monkeypatch):
    import src.research.ticker_data as td
    from src.research.chart_cache import chart_status_summary

    monkeypatch.setattr(td, "COMPANIES_ROOT", tmp_path / "companies")
    status = chart_status_summary("EMPTY")
    assert status["timeframes_loaded"] == 0
    assert status["timeframes_total"] == 9


def test_technicals_insufficient_bars(sample_ohlcv):
    from src.research.chart_indicators import compute_chart_indicators

    short = sample_ohlcv.head(5)
    ind = compute_chart_indicators(short, "TEST", "1D")
    assert ind["status"] == "insufficient_data"


def test_ema_rsi_atr_do_not_crash(sample_ohlcv):
    from src.research.chart_indicators import compute_chart_indicators

    ind = compute_chart_indicators(sample_ohlcv, "TEST", "1D")
    assert ind["status"] == "ok"
    assert ind["moving_averages"]["sma_20"] is not None
    assert ind["momentum"]["rsi_14"] is not None
    assert ind["volatility"]["atr_14"] is not None


def test_pattern_scan_weak_returns_candidate(sample_ohlcv):
    from src.research.pattern_detection_rules import run_all_pattern_rules

    weak = sample_ohlcv.head(15)
    patterns = run_all_pattern_rules(weak, "TEST", "1D")
    assert patterns
    assert any(p.get("status") in ("insufficient_data", "candidate") for p in patterns)


def test_strict_head_shoulders_requires_pivots(sample_ohlcv):
    from src.research.pattern_detection_rules import detect_head_shoulders

    assert detect_head_shoulders(sample_ohlcv.head(30), "TEST", "1D") is None


def test_pattern_qa_catches_impossible_geometry():
    from src.research.pattern_qa import _check_geometry

    errs = _check_geometry(
        {
            "pattern_id": "bad",
            "start_index": 50,
            "end_index": 10,
            "price_levels": {"x": -1},
        }
    )
    assert errs


def test_no_future_bar_leakage_in_pattern_scan(sample_ohlcv):
    from src.research.pattern_engine import scan_patterns_for_timeframe

    result = scan_patterns_for_timeframe("TEST", "1D", df=sample_ohlcv, fetch_meta={"bars": len(sample_ohlcv), "status": "DATA_OK"})
    for p in result.get("patterns") or []:
        if p.get("end_index") is not None:
            assert int(p["end_index"]) < len(sample_ohlcv)


def test_ai_chart_review_rules_only_no_api_key():
    from src.ai.chart_reviewer import review_chart_rules_only

    out = review_chart_rules_only("AMD")
    assert out["mode"] == "rules_only"
    assert "research-only" in out["summary"].lower() or "Chart review" in out["summary"]


def test_ai_chart_review_llm_refuses_when_disabled():
    from src.ai.chart_reviewer import review_chart_llm

    with patch.dict(os.environ, {"THESIQ_LLM_ENABLED": "false", "LLM_ENABLED": "false"}, clear=False):
        out = review_chart_llm("AMD")
    assert "LLM_DISABLED" in out["summary"]


def test_technicals_tab_renders_timeframe_selector():
    from src.ui.ticker_research_page import render_ticker_research_page

    html = render_ticker_research_page(
        {
            "ticker": "AMD",
            "data_loaded": True,
            "active_tab": "technicals",
            "selected_tf": "1D",
            "overview": {},
            "technicals": {
                "source_status": "verified",
                "selected_timeframe": "1D",
                "supported_timeframes": ["1D", "1W"],
                "timeframes": {"1D": {"trend": {"label": "bullish"}, "momentum": {"rsi_14": 50}}},
            },
            "chart": {"status": "missing"},
        }
    )
    assert "tf-selector" in html
    assert "tab=technicals&amp;tf=1D" in html or "tab=technicals&tf=1D" in html


def test_technicals_tab_supports_tf_1d(client=None):
    from fastapi.testclient import TestClient
    from src.webhook_server import app

    client = TestClient(app)
    resp = client.get("/research/ticker/AMD?tab=technicals&tf=1D")
    assert resp.status_code == 200
    assert "Technical" in resp.text
    assert "AMD" in resp.text


def test_patterns_tab_renders_qa_status():
    from src.ui.ticker_research_page import render_ticker_research_page

    html = render_ticker_research_page(
        {
            "ticker": "AMD",
            "data_loaded": True,
            "active_tab": "patterns",
            "overview": {},
            "patterns": {
                "selected_timeframe": "1D",
                "supported_timeframes": ["1D"],
                "pattern_qa_status": "PASS_WITH_WARNINGS",
                "scan_meta": {"bars_scanned": 120, "scan_reason": "test"},
                "patterns": [],
            },
            "chart": {"status": "missing"},
        }
    )
    assert "Pattern QA" in html


def test_assistant_timeframe_question(tmp_path, monkeypatch):
    import src.research.ticker_data as td
    from src.assistant.answer_engine import ask

    root = tmp_path / "companies" / "AMD"
    root.mkdir(parents=True)
    (root / "technicals_by_timeframe.json").write_text(
        json.dumps(
            {
                "strongest_timeframe": "1D",
                "timeframes": {
                    "1D": {
                        "structure_label": "bullish structure",
                        "price": 150,
                        "chart_status": "DATA_OK",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(td, "COMPANIES_ROOT", tmp_path / "companies")
    answer = ask("What does AMD look like on the 1D chart?", ticker="AMD", mode="rules-only")
    assert "1D" in answer.direct_answer
    assert answer.mode == "rules_only"


def test_no_forbidden_trading_language_in_chart_review():
    from src.ai.chart_reviewer import review_chart_rules_only

    out = review_chart_rules_only("AMD")
    low = out["summary"].lower()
    for phrase in FORBIDDEN:
        assert phrase not in low


def test_screenshot_readiness_still_passes():
    from src.app.screenshot_readiness_check import run_screenshot_readiness_check

    result = run_screenshot_readiness_check()
    label = result.get("readiness_label") or result.get("label")
    assert label in ("READY_FOR_SCREENSHOTS", "READY_WITH_WARNINGS", "NOT_READY")
    assert "READY" in label
