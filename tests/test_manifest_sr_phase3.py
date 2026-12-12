"""Phase 3 — HTF S/R, volume delta, manifest backtest tests."""

from __future__ import annotations

import json
from io import StringIO
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from src.backtest.manifest_sr_backtest import format_manifest_sr_console, run_manifest_sr_backtest
from src.research import ticker_orchestrator as orch
from src.ui.ticker_manifest_page import (
    _collect_htf_sr_levels,
    _volume_delta_bar,
    render_ticker_research_page,
)


def _synthetic_daily(days: int = 250) -> pd.DataFrame:
    dates = pd.date_range(end="2026-06-26", periods=days, freq="B")
    base = 100.0 + np.arange(days, dtype=float) * 0.1
    close = base + np.sin(np.arange(days) * 0.2) * 2.0
    high = close + 1.5
    low = close - 1.2
    volume = 1_000_000 + (np.arange(days) % 5) * 50_000
    return pd.DataFrame(
        {"Open": close - 0.1, "High": high, "Low": low, "Close": close, "Volume": volume},
        index=dates,
    )


def _synthetic_weekly(weeks: int = 104) -> pd.DataFrame:
    dates = pd.date_range(end="2026-06-26", periods=weeks, freq="W-FRI")
    close = 95.0 + np.arange(weeks, dtype=float) * 0.5
    return pd.DataFrame(
        {
            "Open": close - 0.5,
            "High": close + 2.0,
            "Low": close - 2.0,
            "Close": close,
            "Volume": 5_000_000 + np.arange(weeks) * 10_000,
        },
        index=dates,
    )


class TestVolumeDeltaProxy:
    def test_close_near_high_has_high_upper_location_share(self):
        result = orch.compute_volume_delta_proxy(110.0, 100.0, 109.0, 1_000_000)
        assert result["buyer_ratio_pct"] > 55.0
        assert result["seller_ratio_pct"] < 45.0
        assert result["buyer_ratio_pct"] + result["seller_ratio_pct"] == pytest.approx(100.0, abs=0.1)
        assert result["measurement_type"] == "ohlcv_close_location_volume_proxy"
        assert result["trade_level_order_flow"] is False
        assert result["signed_volume_delta_available"] is False
        assert result["upper_close_location_volume_proxy"] == result["buyer_vol_delta"]

    def test_flat_bar_splits_evenly(self):
        result = orch.compute_volume_delta_proxy(100.0, 100.0, 100.0, 500_000)
        assert result["buyer_ratio_pct"] == 50.0
        assert result["seller_ratio_pct"] == 50.0

    def test_volume_delta_bar_html(self):
        html = _volume_delta_bar({"buyer_ratio_pct": 62.0, "seller_ratio_pct": 38.0, "bar_date": "2026-06-26"})
        assert "From low 62.0%" in html
        assert "From high 38.0%" in html


class TestHtfSupportResistance:
    def test_build_sr_block(self):
        df = _synthetic_daily(80)
        block = orch._build_sr_block(df, 50)
        assert isinstance(block["supports"], list)
        assert isinstance(block["resistances"], list)
        assert block["lookback_bars"] <= 50

    def test_collect_htf_levels(self):
        sr = {
            "supports": [98.0],
            "resistances": [112.0],
            "daily": {"supports": [98.5], "resistances": [111.5]},
            "weekly": {"supports": [90.0], "resistances": [120.0]},
        }
        levels = _collect_htf_sr_levels(sr)
        assert any(l["timeframe"] == "weekly" for l in levels)
        assert any(l["timeframe"] == "daily" for l in levels)

    def test_unified_state_export_includes_htf_fields(self, tmp_path):
        out_dir = tmp_path / "AMD"
        out_path = out_dir / "unified_state.json"
        daily = _synthetic_daily(250)
        weekly = _synthetic_weekly(104)

        with (
            patch.object(orch, "_output_dir", return_value=out_dir),
            patch.object(orch, "_output_path", return_value=out_path),
            patch.object(orch, "_fetch_ohlcv", return_value=(daily.copy(), [])),
            patch.object(orch, "_fetch_interval_ohlcv", return_value=(weekly.copy(), [])),
            patch.object(orch, "_fetch_macro_close", side_effect=[(16.5, True), (4.1, True)]),
            patch.object(orch, "_fetch_holdings", return_value={"source": "none", "top_holdings": []}),
            patch("src.research.ticker_analyst_network.run_analyst_network", return_value={}),
        ):
            result = orch.run_ticker_research("AMD", run_analysts=True)

        state = result["unified_state"]
        assert "volume_delta" in state
        assert state["volume_delta"].get("buyer_ratio_pct") is not None
        sr = state["support_resistance"]
        assert "weekly" in sr
        assert "daily" in sr
        assert out_path.is_file()


class TestManifestSrBacktest:
    def test_backtest_on_synthetic_data(self):
        payload = run_manifest_sr_backtest(
            "TEST",
            daily_df=_synthetic_daily(250),
            weekly_df=_synthetic_weekly(104),
        )
        assert payload["status"] == "ok"
        assert "total_trades" in payload["metrics"]
        assert "win_rate" in payload["metrics"]
        assert "max_drawdown_pct" in payload["metrics"]
        assert "profit_factor" in payload["metrics"]

    def test_console_output_format(self):
        text = format_manifest_sr_console(
            {
                "ticker": "AMD",
                "status": "ok",
                "metrics": {
                    "total_trades": 3,
                    "win_rate": 66.67,
                    "max_drawdown_pct": 4.2,
                    "profit_factor": 1.8,
                },
            }
        )
        assert "Total Trades" in text
        assert "Win Rate" in text
        assert "Max Drawdown" in text
        assert "Profit Factor" in text


class TestBacktestTickerCli:
    def test_main_backtest_ticker_smoke(self):
        import main

        daily = _synthetic_daily(250)
        weekly = _synthetic_weekly(104)
        with (
            patch("sys.argv", ["main.py", "backtest-ticker", "--ticker", "AMD", "--strategy", "manifest-s-r"]),
            patch(
                "src.backtest.manifest_sr_backtest.run_manifest_sr_backtest",
                return_value={
                    "ticker": "AMD",
                    "status": "ok",
                    "metrics": {
                        "total_trades": 2,
                        "win_rate": 50.0,
                        "max_drawdown_pct": 3.0,
                        "profit_factor": 1.2,
                    },
                },
            ),
        ):
            buf = StringIO()
            with patch("sys.stdout", buf):
                main.main()
        out = buf.getvalue()
        assert "Manifest S/R Backtest" in out
        assert "Total Trades" in out


class TestManifestPageRendering:
    def test_htf_sr_and_volume_delta_in_page(self):
        unified = {
            "ticker": "QQQ",
            "market_data": {"last_close": 500.0, "rsi_14": 55.0, "sma_50": 490.0, "sma_200": 470.0},
            "trend": {"classification": "BULLISH"},
            "support_resistance": {
                "supports": [480.0],
                "resistances": [520.0],
                "daily": {"supports": [480.0], "resistances": [520.0]},
                "weekly": {"supports": [450.0], "resistances": [540.0]},
            },
            "volume_delta": {
                "buyer_ratio_pct": 58.0,
                "seller_ratio_pct": 42.0,
                "bar_date": "2026-06-26",
            },
        }
        evaluations = {
            "technical": {
                "trend_signal": "BULLISH",
                "murphy_trend_hierarchy": {"summary": "Major bullish"},
                "volume_confirmation": {"status": "Confirmed", "rvol": 1.2, "detail": "ok"},
                "trap_alert": {"flagged": False},
            },
            "macro": {"volatility_regime": "LOW", "yield_impact": "neutral", "macro_bias": "RISK_ON"},
            "holdings": {"concentration_risk": "HIGH", "mega_cap_weight_sum": 55.0, "primary_sector": "Tech"},
            "catalyst": {"event_risk_level": "LOW", "upcoming_events": []},
            "risk": {
                "downside_target": 480.0,
                "upside_target": 520.0,
                "reward_to_risk_ratio": 1.5,
                "risk_profile": "MODERATE",
            },
            "final_thesis": {
                "tracking_score": 7.0,
                "overall_bias": "BULLISH",
                "narrative": "Test",
                "confidence_level": "Medium",
            },
        }
        html = render_ticker_research_page("QQQ", unified, evaluations)
        assert "W — Weekly level" in html
        assert "D — Daily level" in html
        assert "Candle close-location proxy" in html
        assert "Earnings Run Playbook" in html
