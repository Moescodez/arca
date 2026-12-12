"""Phase 13-Lite — Market Pulse tests."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

FORBIDDEN = ("buy now", "sell now", "trade now", "must enter", "guaranteed profit")


@pytest.fixture
def sample_ohlcv():
    idx = pd.date_range(end=datetime.now(), periods=260, freq="B")
    close = pd.Series(range(100, 360), index=idx, dtype=float)
    df = pd.DataFrame(
        {
            "Open": close - 0.5,
            "High": close + 1,
            "Low": close - 1,
            "Close": close,
            "Volume": 1_000_000,
        },
        index=idx,
    )
    return df


@pytest.fixture
def universe():
    from src.research.market_pulse import load_universe

    return load_universe()


def test_universe_loads(universe):
    groups = universe.get("groups") or {}
    assert "core_index" in groups
    assert "SPY" in groups["core_index"]["symbols"]
    assert "VIX" in groups["volatility"]["symbols"]
    spy = groups["core_index"]["symbols"]["SPY"]
    for field in (
        "category",
        "role",
        "bullish_meaning",
        "bearish_meaning",
        "risk_on_off_interpretation",
        "fallback_symbol",
        "refresh_priority",
    ):
        assert field in spy


def test_works_with_missing_data():
    from src.research.market_pulse import analyze_symbol

    fetcher = MagicMock()
    empty_meta = MagicMock(dataframe=pd.DataFrame(), source="empty", reason="missing", fallback_used=None)
    fetcher.get_data_with_meta.return_value = empty_meta
    row = analyze_symbol("FAKE", {"category": "test"}, fetcher=fetcher)
    assert row["status"] == "missing"
    assert row["trend"] == "unknown"


def test_missing_key_data_when_core_missing():
    from src.research.market_pulse import _derive_market_mood

    core = {"read_label": "Needs Refresh", "symbols": []}
    vol = {"read_label": "Mixed Tape"}
    tech = {"read_label": "Mixed Tape"}
    mood = _derive_market_mood(core, vol, tech, core_missing=True)
    assert mood == "Missing Key Data"


def test_volatility_pressure_logic():
    from src.research.market_pulse import _volatility_read

    high = _volatility_read({"symbol": "VIX", "status": "ok", "price": 28.0, "change_pct": 6.0})
    assert high["read_label"] == "Risk Too High"

    calm = _volatility_read({"symbol": "VIX", "status": "ok", "price": 13.0, "change_pct": -3.0})
    assert calm["read_label"] == "Bullish Lean"

    missing = _volatility_read(None)
    assert missing["read_label"] == "Needs Refresh"


def test_tech_semi_leadership_with_fixtures():
    from src.research.market_pulse import _read_group

    symbols = [
        {"symbol": "SMH", "status": "ok", "trend": "bullish", "change_pct": 1.2},
        {"symbol": "NVDA", "status": "ok", "trend": "bullish_lean", "change_pct": 0.8},
        {"symbol": "AMD", "status": "ok", "trend": "mixed", "change_pct": -0.1},
    ]
    grp = _read_group(symbols, "tech_ai_semis", {"label": "Tech/Semis Leadership"})
    assert grp["read_label"] == "Bullish Lean"
    assert grp["bull_count"] >= 2


def test_cli_runs(sample_ohlcv, tmp_path, monkeypatch):
    from src.research import market_pulse as mp

    monkeypatch.setattr(mp, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(mp, "LATEST_PATH", tmp_path / "latest.json")
    monkeypatch.setattr(mp, "HISTORY_PATH", tmp_path / "history.jsonl")

    meta = MagicMock(dataframe=sample_ohlcv, source="yahoo_test", reason=None, fallback_used=None)

    with patch.object(mp.YahooDataFetcher, "get_data_with_meta", return_value=meta):
        payload = mp.run_market_pulse(groups=["core_index", "volatility"], fast=True, save=True)

    assert payload["market_mood"] in ("Bullish", "Bearish", "Mixed", "Choppy", "Missing Key Data")
    assert (tmp_path / "latest.json").exists()
    text = mp.format_market_pulse_console(payload)
    for phrase in FORBIDDEN:
        assert phrase not in text.lower()


def test_dashboard_route_loads(client=None):
    from fastapi.testclient import TestClient
    from src.webhook_server import app

    c = client or TestClient(app)
    with patch("src.ui.market_pulse_page.build_market_pulse_payload") as mock_build:
        mock_build.return_value = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "market_mood": "Mixed",
            "risk_mode": "Rotation",
            "final_label": "Keep Watching",
            "what_to_watch": ["Mixed tape — wait for cleaner alignment"],
            "groups": {
                "core_index": {
                    "label": "Core Index Direction",
                    "read_label": "Mixed Tape",
                    "symbols": [{"symbol": "SPY", "status": "ok", "change_pct": 0.1, "trend": "mixed"}],
                },
            },
        }
        resp = c.get("/research/market-pulse", follow_redirects=True)
    assert resp.status_code == 200
    text = resp.text
    assert "Market Pulse" in text
    assert "Market Mood" in text
    for phrase in FORBIDDEN:
        assert phrase not in text.lower()


def test_assistant_refuses_stale_read():
    from src.assistant.answer_engine import ask

    with patch("src.research.market_pulse.load_latest_market_pulse", return_value=None):
        with patch("src.research.market_pulse.is_market_pulse_fresh", return_value=False):
            ans = ask("What is the market mood today?", mode="rules-only")
    assert "fresh market-pulse run" in ans.direct_answer.lower()
    assert any("market-pulse" in c for c in ans.suggested_commands)


def test_assistant_answers_fresh_pulse():
    from src.assistant.answer_engine import ask

    pulse = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "market_mood": "Mixed",
        "risk_mode": "Rotation",
        "final_label": "Keep Watching",
        "what_to_watch": ["Tech/semi leadership intact"],
    }
    with patch("src.research.market_pulse.load_latest_market_pulse", return_value=pulse):
        with patch("src.research.market_pulse.is_market_pulse_fresh", return_value=True):
            ans = ask("What is the market mood today?", mode="rules-only")
    assert "Mixed" in ans.direct_answer
    assert "Rotation" in ans.direct_answer


def test_no_forbidden_trading_language(sample_ohlcv, monkeypatch):
    from src.research import market_pulse as mp

    out = tmp = Path("/tmp/mp_test")
    monkeypatch.setattr(mp, "OUTPUT_DIR", tmp)
    meta = MagicMock(dataframe=sample_ohlcv, source="yahoo_test", reason=None, fallback_used=None)
    with patch.object(mp.YahooDataFetcher, "get_data_with_meta", return_value=meta):
        payload = mp.run_market_pulse(groups=["core_index"], fast=True, save=False)
    blob = json.dumps(payload)
    for phrase in FORBIDDEN:
        assert phrase not in blob.lower()


def test_screenshot_readiness_includes_market_pulse():
    from src.app.screenshot_readiness_check import run_screenshot_readiness_check

    with patch("src.ui.market_pulse_page.build_market_pulse_payload") as mock_build:
        mock_build.return_value = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "market_mood": "Mixed",
            "risk_mode": "Not Clean",
            "final_label": "Keep Watching",
            "what_to_watch": [],
            "groups": {},
        }
        result = run_screenshot_readiness_check()
    routes = [c["check"] for c in result.get("checks", []) if c["check"].startswith("route_")]
    assert any("/research/market-pulse" in r for r in routes)


def test_backtest_light_structure(sample_ohlcv):
    from src.research.market_pulse import run_market_pulse_backtest

    meta = MagicMock(dataframe=sample_ohlcv, source="yahoo_test")
    with patch("src.research.market_pulse.YahooDataFetcher") as cls:
        inst = cls.return_value
        inst.get_data_with_meta.return_value = meta
        report = run_market_pulse_backtest("SPY", years=1)
    assert report["status"] == "ok"
    assert "forward_1d" in report["bullish_signal"]
    assert report["caveats"]
