"""Phase 6: canonical package layout and legacy shims."""

import importlib


def test_legacy_daily_scan_shim():
    from src.daily_scan import DailyScanner, quick_scan, orb_scan

    assert DailyScanner is not None
    assert callable(quick_scan)
    assert callable(orb_scan)


def test_legacy_auto_backtest_shim():
    from src.auto_backtest import run_daemon, run_all_once, create_stop_flag

    assert callable(run_daemon)
    assert callable(run_all_once)
    assert callable(create_stop_flag)


def test_app_package_exports():
    from src.app import DailyScanner, quick_scan, orb_scan

    assert DailyScanner is not None
    assert callable(quick_scan)
    assert callable(orb_scan)


def test_canonical_data_package():
    mod = importlib.import_module("src.data")
    assert hasattr(mod, "YahooDataFetcher")
    assert hasattr(mod, "get_tv_fetcher")


def test_canonical_features_package():
    mod = importlib.import_module("src.features")
    for name in ("IndicatorEngine", "PatternEngine", "SentimentAnalyzer"):
        assert hasattr(mod, name)


def test_canonical_strategy_engine_package():
    mod = importlib.import_module("src.strategy_engine")
    assert hasattr(mod, "get_rules_grader")
    assert hasattr(mod, "get_legacy_scorer")
    assert hasattr(mod, "ORBFVGStrategy")


def test_canonical_risk_package():
    mod = importlib.import_module("src.risk")
    assert hasattr(mod, "BacktestEngine")


def test_canonical_integrations_package():
    mod = importlib.import_module("src.integrations")
    assert hasattr(mod, "SOXLExcelReporter")
    assert hasattr(mod, "app")
