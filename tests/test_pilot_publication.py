"""Regression coverage for the offline pilot boundary and research terminology."""

from datetime import date
import json
from unittest.mock import patch

import pytest

from src.research.pilot_brief import build_packet, render_html
from src.backtest.manifest_sr_backtest import ManifestSrTrade, _compute_metrics, format_manifest_sr_console
from src.ui.ticker_manifest_page import _earnings_run_playbook_html, _volume_delta_bar


def write_state(root, ticker="QQQ", **market):
    path = root / "data" / "research" / "companies" / ticker / "unified_state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "market_data": {"last_close": 100, "last_bar_date": "2026-10-05", "rvol": 1.2, **market},
        "support_resistance": {"supports": [90, 110], "resistances": [80, 120]},
        "private_note": "NEVER_EXPORT_THIS", "api_key": "NEVER_EXPORT_THIS",
        "catalyst": {"upcoming_events": [{"event": "Unverified event"}]},
    }))
    return path


def test_recent_cache_does_not_authorize_publication(tmp_path):
    path = write_state(tmp_path)
    original = path.read_bytes()
    packet = build_packet(tmp_path, ["QQQ"], date(2026, 10, 6))
    row = packet["coverage"][0]
    assert row["freshness"] == "RECENT_CACHE_UNVERIFIED"
    assert packet["publication_status"] == "BLOCKED_INTERNAL_DEMONSTRATION"
    assert row["cached_supports_below_close"] == [90]
    assert row["cached_resistances_above_close"] == [120]
    assert len(row["evidence"]["sha256"]) == 64
    assert "NEVER_EXPORT_THIS" not in json.dumps(packet)
    assert "Unverified event" not in render_html(packet)
    assert path.read_bytes() == original


@pytest.mark.parametrize("cutoff,status", [
    ("2026-06-26", "STALE"), ("2026-10-07", "FUTURE_DATE"),
    ("broken", "UNKNOWN_CUTOFF"),
])
def test_freshness_blocks_unsafe_cutoffs(tmp_path, cutoff, status):
    write_state(tmp_path, last_bar_date=cutoff)
    packet = build_packet(tmp_path, ["QQQ"], date(2026, 10, 6))
    assert packet["coverage"][0]["freshness"] == status
    assert packet["publication_status"].startswith("BLOCKED")


def test_invalid_and_missing_artifacts_do_not_become_research(tmp_path):
    path = write_state(tmp_path)
    path.write_text("{broken")
    packet = build_packet(tmp_path, ["QQQ", "AMD"], date(2026, 10, 6))
    assert all(r["cached_close"] is None for r in packet["coverage"])
    with pytest.raises(ValueError):
        build_packet(tmp_path, ["../journal"], date(2026, 10, 6))


def test_nonfinite_values_are_withheld(tmp_path):
    write_state(tmp_path, last_close=float("nan"), rvol=float("inf"))
    packet = build_packet(tmp_path, ["QQQ"], date(2026, 10, 6))
    assert packet["coverage"][0]["cached_close"] is None
    assert packet["coverage"][0]["cached_rvol"] is None
    json.dumps(packet, allow_nan=False)


def test_zero_loss_profit_factor_is_not_gross_profit():
    trade = ManifestSrTrade("2026-01-01", 100, "2026-01-02", 110, "test", 10)
    metrics = _compute_metrics([trade])
    assert metrics["profit_factor"] is None
    assert metrics["profit_factor_status"] == "no_losing_trades"
    assert metrics["drawdown_basis"] == "closed_trades_only"
    text = format_manifest_sr_console({"ticker": "TEST", "metrics": metrics})
    assert "N/A (no_losing_trades)" in text
    assert "closed trades only" in text


def test_profit_factor_with_losses_and_no_trade_case():
    trades = [ManifestSrTrade("a", 100, "b", 110, "test", 10),
              ManifestSrTrade("c", 100, "d", 95, "test", -5)]
    assert _compute_metrics(trades)["profit_factor"] == 2
    assert _compute_metrics([])["win_rate"] is None
    assert _compute_metrics([])["profit_factor_status"] == "no_trades"


def test_earnings_average_return_is_not_labeled_volatility():
    with patch("src.ui.ticker_manifest_page._load_earnings_runup_panel", return_value={
        "available": True, "summary": {"avg_5d_post_return": -2.0},
    }):
        result = _earnings_run_playbook_html("QQQ")
    assert "Average post-earnings return" in result
    assert "Post-earnings volatility" not in result
    assert "-2.0" in result


def test_close_location_is_explained_without_order_flow_claim():
    result = _volume_delta_bar({"buyer_ratio_pct": 62, "seller_ratio_pct": 38})
    assert "Close 62.0% from low" in result
    assert "not measured buying/selling volume or order flow" in result
    assert "Buyers 62" not in result


def test_legacy_mock_calendar_is_hidden_in_ticker_page():
    from src.ui.ticker_manifest_page import render_ticker_research_page
    with patch("src.ui.ticker_manifest_page._load_earnings_runup_panel", return_value={"available": False}):
        result = render_ticker_research_page("QQQ", {"ticker": "QQQ"}, {
            "catalyst": {"event_risk_level": "ELEVATED", "upcoming_events": [
                {"date": "2026-10-18", "event": "Invented FOMC meeting"},
            ]},
        })
    assert "Invented FOMC meeting" not in result
    assert "Event calendar unverified" in result


@pytest.mark.parametrize("path", ["/api/alert/test", "/webhook/tradingview", "/api/research/trigger/QQQ"])
def test_enabled_auth_blocks_side_effects_without_credentials(monkeypatch, path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.app.auth import install_auth_middleware
    monkeypatch.setenv("THESIQ_AUTH_ENABLED", "true")
    monkeypatch.setenv("THESIQ_APP_PASSWORD", "test-only-password")
    app = FastAPI()
    calls = []

    @app.post(path)
    def action():
        calls.append(True)
        return {"ok": True}

    install_auth_middleware(app)
    with TestClient(app) as client:
        assert client.post(path).status_code == 401
        assert calls == []
        assert client.post(path, auth=("operator", "test-only-password")).status_code == 200
        assert calls == [True]
