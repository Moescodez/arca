from unittest.mock import patch


def test_failed_fundamentals_preserves_cache(tmp_path, monkeypatch):
    from src.data.datafill import refresh_fundamentals as module
    monkeypatch.setattr(module, 'FUND_CACHE', tmp_path)
    path = tmp_path / 'AMD_fundamentals_normalized.json'
    path.write_text('{"fields_present": 5}')
    with patch('src.strategy.company_evaluation.fetch_yahoo_fundamentals', return_value={'available': False}), patch('src.strategy.company_evaluation.fetch_alpha_vantage_fundamentals', return_value={'available': False}):
        result = module.refresh_fundamentals_for_ticker('AMD')
    assert result['status'] == 'UNAVAILABLE'
    assert result['cache_preserved']
    assert path.read_text() == '{"fields_present": 5}'


def test_missing_backtest_data_is_not_zero_trade_success(tmp_path, monkeypatch):
    from src.data.datafill import refresh_pattern_backtests as module
    monkeypatch.setattr(module, 'BACKTEST_CACHE', tmp_path)
    path = tmp_path / 'QQQ_pattern_backtest.json'
    path.write_text('{"sample_size": 21}')
    with patch('src.backtest.pattern_backtester.PatternBacktestEngine.run', return_value=([], ['QQQ:1d'])):
        result = module.refresh_pattern_backtests_for_ticker('QQQ', safe=False)
    assert result['status'] == 'UNAVAILABLE'
    assert result['missing_data'] == ['QQQ:1d']
    assert path.read_text() == '{"sample_size": 21}'


def test_executor_ok_requires_gap_to_resolve(monkeypatch):
    from src.supervisor import auto_improver as module
    monkeypatch.setitem(module.GAP_EXECUTORS, 'fundamentals', lambda *a: {'status': 'ok'})
    monkeypatch.setattr(module, '_load_record_for_gap_scan', lambda *a: {})
    monkeypatch.setattr(module, 'detect_gaps_for_ticker', lambda *a: {'gaps': [{'gap': 'fundamentals'}]})
    with patch('src.research.board_sync.resync_board_overlay'):
        result = module.execute_gap_action('AMD', 'fundamentals')
    assert result['status'] == 'partial'
    assert result['verification'] == 'unresolved'


def test_utc_fetch_date_uses_market_timezone():
    from datetime import date
    from src.app.trading_workspace import freshness
    assert freshness('2026-10-09T00:30:00+00:00', date(2026,10,8)) == 'recent'


def test_legacy_portfolio_surfaces_signal_calculation_errors():
    import pandas as pd
    from types import SimpleNamespace
    from src.backtest.engine import PortfolioBacktester

    frame = pd.DataFrame(
        {
            "Open": [100.0] * 220,
            "High": [101.0] * 220,
            "Low": [99.0] * 220,
            "Close": [100.0] * 220,
            "Volume": [1000.0] * 220,
        },
        index=pd.bdate_range("2025-01-01", periods=220),
    )
    fetcher = SimpleNamespace(get_data=lambda *_args: frame.copy())
    indicators = SimpleNamespace(calculate=lambda *_args: (_ for _ in ()).throw(RuntimeError("boom")))
    scorer = SimpleNamespace(score=lambda *_args: None)

    _trades, metrics = PortfolioBacktester(["AMD"]).run(fetcher, indicators, scorer)
    assert metrics["run_status"] == "failed"
    assert metrics["simulation_errors"]
    assert metrics["simulation_errors"][0]["error_type"] == "RuntimeError"
