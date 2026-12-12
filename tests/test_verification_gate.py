"""
Phase 7 — automated verification gate.

Confirms refactor outcomes from Phases 1–6 without live market scans.
"""

import importlib
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

REPO_ROOT = Path(__file__).resolve().parents[1]


def _synthetic_ohlcv(days: int = 60) -> pd.DataFrame:
    np.random.seed(7)
    dates = pd.date_range(end=pd.Timestamp.now(), periods=days, freq="D")
    close = 100 + np.cumsum(np.random.randn(days) * 0.8)
    return pd.DataFrame(
        {
            "Open": close + np.random.randn(days) * 0.3,
            "High": close + 1.5,
            "Low": close - 1.5,
            "Close": close,
            "Volume": np.random.randint(1_000_000, 5_000_000, size=days),
        },
        index=dates,
    )


class TestPhase7Imports:
    def test_main_module_imports(self):
        import main

        assert hasattr(main, "main")
        assert hasattr(main, "run_scan")

    def test_all_cli_handlers_exist(self):
        import main

        for name in (
            "run_scan",
            "run_quick",
            "run_orb",
            "run_structure",
            "run_universe_scan",
            "run_auto",
            "run_test",
            "run_train",
        ):
            assert callable(getattr(main, name)), f"missing handler {name}"


class TestPhase1Fixes:
    def test_ninjatrader_config_imports(self):
        from configs.settings import NINJATRADER_FUTURES

        assert isinstance(NINJATRADER_FUTURES, dict)
        assert len(NINJATRADER_FUTURES) >= 10

    def test_ninjatrader_scanner_imports(self):
        from src.ninjatrader_scanner import NinjaTraderScanner

        assert NinjaTraderScanner is not None

    def test_orb_duplicate_archived_not_in_processors(self):
        assert not (REPO_ROOT / "src/processors/orb_fvg_strategy.py").exists()
        assert (REPO_ROOT / "archive/processors/orb_fvg_strategy.py").exists()
        assert (REPO_ROOT / "src/strategies/orb_fvg_strategy.py").exists()

    def test_sentiment_no_mock_outside_test_mode(self, monkeypatch):
        monkeypatch.setenv("TEST_MODE", "0")

        import importlib
        import src.config.settings as cfg
        import src.processors.sentiment_analyzer as sa

        importlib.reload(cfg)
        importlib.reload(sa)

        analyzer = sa.SentimentAnalyzer()
        with patch.object(analyzer, "finnhub_key", ""), patch.object(analyzer, "news_api_key", ""):
            result = analyzer.get_combined_sentiment("SOXL")
        assert result.get("data_status") == "missing"
        assert result.get("data_status") != "mock"


class TestPhase2RulesGrader:
    def test_rules_grader_produces_canonical_grades(self):
        from src.scoring.rules_grader import RulesGrader
        from src.processors.indicators import IndicatorSnapshot

        grader = RulesGrader()
        snap = IndicatorSnapshot(
            ticker="SOXL",
            timeframe="1D",
            price=50.0,
            ema_20=48.0,
            ema_50=45.0,
            ema_200=40.0,
            rsi=58.0,
            rsi_divergence="none",
            macd=1.0,
            macd_signal=0.5,
            macd_hist=0.5,
            vwap=49.0,
            atr=2.0,
            bollinger_pct=0.6,
            stoch_k=60.0,
            stoch_d=55.0,
            obv=1_000_000.0,
            obv_trend="rising",
            ichimoku_cloud="above_cloud_bullish",
            fib_38_2=47.0,
            fib_50=48.0,
            fib_61_8=49.0,
            pivot_s1=48.0,
            pivot_r1=52.0,
            keltner_upper=53.0,
            keltner_lower=47.0,
            trend="strong_bullish",
            trend_strength=0.85,
            volume_regime="high",
            support=47.5,
            resistance=52.0,
            date="2026-05-31",
        )
        result = grader.grade(snap, data_status={"market_data": "available", "news": "missing"})
        assert result.setup_grade in ("A", "B", "C", "No Trade")


class TestPhase3JournalPipeline:
    def test_daily_scan_run_returns_structured_result(self, tmp_path, monkeypatch):
        monkeypatch.setenv("ENABLE_ML_SCAN", "0")
        df = _synthetic_ohlcv()

        from src.daily_scan import DailyScanner

        scanner = DailyScanner(tickers=["SOXL"], mode="verification")
        scanner.decision_logger.outputs_dir = tmp_path / "outputs"
        scanner.decision_logger.journal_dir = tmp_path / "logs" / "journal"
        scanner.decision_logger.outputs_dir.mkdir(parents=True, exist_ok=True)
        scanner.decision_logger.journal_dir.mkdir(parents=True, exist_ok=True)

        from src.data.market_data_service import MarketDataSnapshot

        last_close = float(df.iloc[-1]["Close"])
        snap = MarketDataSnapshot(
            ticker="SOXL",
            ohlcv=df,
            last_bar_date=str(df.index[-1])[:10],
            last_bar_close=last_close,
            current_price=last_close,
            live_price=last_close,
            live_quote_source="yahoo_fast_info",
            price_basis="yahoo_auto_adjust_close",
            data_freshness="recent",
        )

        with patch.object(scanner.market_data, "fetch", return_value=snap), patch.object(
            scanner.fetcher, "get_data", return_value=df
        ), patch.object(
            scanner.fetcher, "get_info", return_value={"shortName": "SOXL"}
        ), patch.object(scanner.macro, "get_full_context", return_value={"vix": 18}), patch.object(
            scanner.macro, "get_trading_bias", return_value="risk_on"
        ), patch.object(
            scanner.sentiment, "batch_sentiment", return_value={"SOXL": {"data_status": "missing"}}
        ), patch.object(
            scanner.reporter, "generate", return_value=str(tmp_path / "report.xlsx")
        ), patch("src.app.daily_scan.time.sleep"), patch("time.sleep"):
            result = scanner.run()

        assert isinstance(result, dict)
        for key in ("legacy_setups", "journal_records", "journal_path", "excel_path"):
            assert key in result
        assert len(result["journal_records"]) == 1
        assert result["watchlist_path"] is not None
        assert Path(result["watchlist_path"]).exists()


class TestPhase4UnifiedScanner:
    def test_all_universes_resolve(self):
        from src.scanners import UNIVERSE_CHOICES, get_scanner

        for universe in UNIVERSE_CHOICES:
            scanner = get_scanner(universe)
            assert scanner is not None


class TestPhase5MLOptional:
    def test_ml_disabled_by_default(self, monkeypatch):
        monkeypatch.delenv("ENABLE_ML_SCAN", raising=False)
        import importlib
        import src.config.settings as cfg
        import src.ml.scan_helpers as sh

        importlib.reload(cfg)
        importlib.reload(sh)
        assert sh.is_ml_scan_enabled() is False


class TestPhase6Layout:
    @pytest.mark.parametrize(
        "module_path,attr",
        [
            ("src.data", "YahooDataFetcher"),
            ("src.features", "IndicatorEngine"),
            ("src.strategy_engine", "get_rules_grader"),
            ("src.risk", "BacktestEngine"),
            ("src.integrations", "SOXLExcelReporter"),
            ("src.app", "DailyScanner"),
        ],
    )
    def test_canonical_packages(self, module_path, attr):
        mod = importlib.import_module(module_path)
        assert hasattr(mod, attr)

    def test_legacy_shims_match_app(self):
        from src.daily_scan import DailyScanner as shim_scanner
        from src.app.daily_scan import DailyScanner as app_scanner

        assert shim_scanner is app_scanner
