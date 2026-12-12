"""Independent execution and leakage regressions with hand-checkable prices."""
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from src.backtest.execution import completed_bar_view, simulate_bracket, validate_ohlcv
from src.backtest.pattern_backtester import PatternBacktestConfig, PatternBacktestEngine, _resolve_trade_levels
from src.processors.patterns import PatternMatch
from src.utils.market_session import ET


def bars(rows):
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close", "Volume"],
                        index=pd.date_range("2024-01-01", periods=len(rows), freq="B"))


@pytest.mark.parametrize("direction,row,expected", [
    ("bullish", (80, 85, 75, 82, 100), 80),
    ("bearish", (120, 125, 115, 122, 100), 120),
])
def test_gap_stops_fill_at_observed_open(direction, row, expected):
    stop, target = (90, 130) if direction == "bullish" else (110, 70)
    frame = bars([(100, 101, 99, 100, 100), row])
    result = simulate_bracket(frame, 0, direction, 100, stop, target, cost_bps=0)
    assert result["exit_price"] == expected
    assert result["rr_realized"] == -2
    assert result["exit_reason"] == "gap_stop"


def test_next_open_entry_checks_entry_bar_and_stop_wins_ambiguity():
    frame = bars([(100, 125, 85, 110, 100), (110, 112, 108, 111, 100)])
    result = simulate_bracket(frame, 0, "bullish", 100, 90, 120, cost_bps=0)
    assert result["exit_idx"] == 0 and result["exit_price"] == 90
    assert result["outcome"] == "loss"


def test_profitable_timeout_is_a_win_with_signed_actual_rr():
    frame = bars([(100, 106, 99, 105, 100)])
    result = simulate_bracket(frame, 0, "bullish", 100, 90, 130, max_hold_bars=1, cost_bps=0)
    assert result["outcome"] == "win" and result["exit_reason"] == "timeout"
    assert result["rr_realized"] == .5


def test_costs_can_turn_small_gross_gain_into_net_loss():
    frame = bars([(100, 101, 99, 100.1, 100)])
    result = simulate_bracket(frame, 0, "bullish", 100, 90, 130, max_hold_bars=1, cost_bps=10)
    assert result["gross_rr_realized"] > 0 and result["rr_realized"] < 0
    assert result["outcome"] == "loss"


def test_invalid_gap_does_not_move_structural_stop_to_manufacture_trade():
    frame = bars([(100, 101, 99, 100, 100), (80, 85, 79, 82, 100)])
    match = PatternMatch("Breakout", "bullish", .7, 2, 100, 90, 120, "fixed")
    with pytest.raises(ValueError, match="geometry"):
        _resolve_trade_levels(frame, 0, match, SimpleNamespace(price=100), PatternBacktestConfig(tickers=["TEST"]))


@pytest.mark.parametrize("mutation", ["duplicate", "unordered", "nan", "geometry"])
def test_corrupt_bars_are_rejected(mutation):
    frame = bars([(100, 101, 99, 100, 100), (100, 101, 99, 100, 100)])
    if mutation == "duplicate": frame.index = [frame.index[0], frame.index[0]]
    elif mutation == "unordered": frame = frame.iloc[::-1]
    elif mutation == "nan": frame.iloc[0, 0] = np.nan
    else: frame.iloc[0, 1] = 90
    with pytest.raises(ValueError): validate_ohlcv(frame)


def test_data_hash_is_stable_when_equivalent_index_is_utc_normalized():
    from src.backtest.execution import data_fingerprint
    frame = bars([(100, 101, 99, 100, 100)]*5)
    frame.index = frame.index.tz_localize("America/New_York")
    utc = frame.copy()
    utc.index = utc.index.tz_convert("UTC")
    assert data_fingerprint(frame) == data_fingerprint(utc)


def test_strategy_implementation_manifest_hashes_every_declared_dependency(tmp_path):
    from src.data.datafill import refresh_pattern_backtests as refresh

    for relative in refresh.STRATEGY_IMPLEMENTATION_PATHS:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"frozen:{relative}\n", encoding="utf-8")

    first = refresh.strategy_implementation_hashes(root=tmp_path)
    assert set(first) == set(refresh.STRATEGY_IMPLEMENTATION_PATHS)
    assert all(len(value) == 64 for value in first.values())

    changed = tmp_path / refresh.STRATEGY_IMPLEMENTATION_PATHS[0]
    changed.write_text("changed implementation\n", encoding="utf-8")
    second = refresh.strategy_implementation_hashes(root=tmp_path)
    assert second[refresh.STRATEGY_IMPLEMENTATION_PATHS[0]] != first[
        refresh.STRATEGY_IMPLEMENTATION_PATHS[0]
    ]
    assert all(
        second[key] == first[key]
        for key in refresh.STRATEGY_IMPLEMENTATION_PATHS[1:]
    )


def test_strategy_implementation_manifest_fails_on_missing_dependency(tmp_path):
    from src.data.datafill import refresh_pattern_backtests as refresh

    with pytest.raises(FileNotFoundError, match="dependency missing"):
        refresh.strategy_implementation_hashes(root=tmp_path)


def test_replay_rejects_snapshot_outside_ticker_directory(tmp_path, monkeypatch):
    import json
    from src.backtest import replay
    from src.backtest.execution import METHOD_VERSION
    monkeypatch.setattr(replay, "ROOT", tmp_path)
    path = tmp_path / "data/research/companies/TEST/strategy_backtests.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"methodology_version": METHOD_VERSION,
                                "input_snapshot": {"path": str(tmp_path / "unrelated_file")}}))
    with pytest.raises(ValueError, match="outside"):
        replay.replay_saved_backtest("TEST")


def fixed_engine(frame, *, now_provider=None):
    from src.processors.indicators import IndicatorEngine
    base = IndicatorEngine()._default_snapshot("TEST", "1D")
    class Indicators:
        def calculate(self, window, *args):
            return replace(base, price=float(window.Close.iloc[-1]))
    class Patterns:
        def detect(self, window, *args):
            px = float(window.Close.iloc[-1])
            return [PatternMatch("Fixed", "bullish", .7, 2, px, px*.9, px*1.2, "fixed")]
    return PatternBacktestEngine(fetcher=SimpleNamespace(get_data=lambda *args: frame.copy()),
                                 indicator_engine=Indicators(), pattern_engine=Patterns(),
                                 now_provider=now_provider)


def dated_daily_bars(end: str, periods: int = 80):
    frame = bars([(100, 101, 99, 100, 100)] * periods)
    frame.index = pd.bdate_range(end=end, periods=periods)
    return frame


def test_completed_bar_view_excludes_current_daily_bar_before_close():
    frame = dated_daily_bars("2026-10-20")
    filtered, provenance = completed_bar_view(
        frame, "1d", now=datetime(2026, 10, 20, 14, 0, tzinfo=ET)
    )
    assert filtered.index[-1] == pd.Timestamp("2026-10-19")
    assert provenance["partial_bars_excluded"] == 1
    assert provenance["last_completed_session"] == "2026-10-19"


def test_daily_backtest_retains_current_bar_after_close_and_records_provenance():
    frame = dated_daily_bars("2026-10-20")
    engine = fixed_engine(
        frame,
        now_provider=lambda: datetime(2026, 10, 20, 16, 1, tzinfo=ET),
    )
    _trades, missing = engine.run(PatternBacktestConfig(tickers=["TEST"]))
    assert missing == []
    assert engine.frames["TEST:1d"].index[-1] == pd.Timestamp("2026-10-20")
    provenance = engine.data_provenance["TEST:1d"]
    assert provenance["partial_bars_excluded"] == 0
    assert provenance["last_completed_session"] == "2026-10-20"


def test_daily_backtest_excludes_current_bar_before_close_and_records_provenance():
    frame = dated_daily_bars("2026-10-20")
    engine = fixed_engine(
        frame,
        now_provider=lambda: datetime(2026, 10, 20, 14, 0, tzinfo=ET),
    )
    _trades, missing = engine.run(PatternBacktestConfig(tickers=["TEST"]))
    assert missing == []
    assert engine.frames["TEST:1d"].index[-1] == pd.Timestamp("2026-10-19")
    provenance = engine.data_provenance["TEST:1d"]
    assert provenance["partial_bars_excluded"] == 1
    assert provenance["last_completed_session"] == "2026-10-19"


def test_future_timestamp_is_rejected_before_partial_bar_filtering():
    frame = dated_daily_bars("2026-10-21")
    engine = fixed_engine(
        frame,
        now_provider=lambda: datetime(2026, 10, 20, 14, 0, tzinfo=ET),
    )
    trades, missing = engine.run(PatternBacktestConfig(tickers=["TEST"]))
    assert trades == []
    assert missing == ["TEST:1d:future_timestamp"]
    assert engine.frames == {}


def test_indicator_failure_is_reported_instead_of_becoming_zero_trade_success():
    frame = dated_daily_bars("2026-10-19", periods=120)

    class BrokenIndicators:
        def calculate(self, *_args, **_kwargs):
            raise RuntimeError("calculation failed")

    engine = PatternBacktestEngine(
        fetcher=SimpleNamespace(get_data=lambda *args: frame.copy()),
        indicator_engine=BrokenIndicators(),
        pattern_engine=SimpleNamespace(detect=lambda *args: []),
        now_provider=lambda: datetime(2026, 10, 20, 16, 1, tzinfo=ET),
    )
    trades, missing = engine.run(PatternBacktestConfig(tickers=["TEST"]))
    assert trades == [] and missing == []
    assert engine.calculation_errors == ["TEST:1d:indicator_error:RuntimeError"]


def test_nonoverlapping_positions_and_next_session_entries():
    frame = bars([(100, 101, 99, 100, 100)]*150)
    cfg = PatternBacktestConfig(tickers=["TEST"], max_hold_bars=5, cooldown_bars=1)
    trades, missing = fixed_engine(frame).run(cfg)
    assert trades and not missing
    for previous, current in zip(trades, trades[1:]):
        assert pd.Timestamp(current.entry_date) > pd.Timestamp(previous.exit_date)
    assert all(pd.Timestamp(t.entry_date) > pd.Timestamp(t.signal_date) for t in trades)


def test_future_price_mutation_cannot_change_completed_prefix_trades():
    frame = bars([(100, 101, 99, 100, 100)]*180)
    cfg = PatternBacktestConfig(tickers=["TEST"], max_hold_bars=5, cooldown_bars=1)
    baseline, _ = fixed_engine(frame).run(cfg)
    changed = frame.copy()
    changed.iloc[120:, :4] *= 2
    altered, _ = fixed_engine(changed).run(cfg)
    cutoff = frame.index[119]
    before = [t.to_dict() for t in baseline if pd.Timestamp(t.exit_date) <= cutoff]
    after = [t.to_dict() for t in altered if pd.Timestamp(t.exit_date) <= cutoff]
    assert before and before == after


def test_weekly_monday_stamp_is_not_available_before_friday():
    from src.backtest.manifest_sr_backtest import _weekly_levels_at_date
    frame = bars([(100, 110, 90, 100, 100)]*6)
    frame.index = pd.date_range("2024-01-01", periods=6, freq="W-MON")
    with patch("src.backtest.manifest_sr_backtest._support_resistance_levels", return_value=([90], [110])) as levels:
        _weekly_levels_at_date(frame, pd.Timestamp("2024-02-07"))
    assert len(levels.call_args.args[0]) == 5  # Sixth weekly bar completes Feb 9.


def test_manifest_uses_daily_data_even_if_weekly_input_contains_future_prices():
    from src.backtest.manifest_sr_backtest import run_manifest_sr_backtest
    frame = bars([(100+i*.1, 102+i*.1, 99+i*.1, 101+i*.1, 100) for i in range(260)])
    # Build a valid frame without depending on a vendor weekly timestamp convention.
    weekly = frame.resample("W-FRI").agg({"Open":"first", "High":"max", "Low":"min", "Close":"last", "Volume":"sum"})
    first = run_manifest_sr_backtest("TEST", daily_df=frame, weekly_df=weekly)
    weekly.iloc[:, :4] *= 100
    second = run_manifest_sr_backtest("TEST", daily_df=frame, weekly_df=weekly)
    assert first["trades"] == second["trades"]
    assert first["data_hash"] == second["data_hash"]


def test_empty_validation_never_becomes_dependable():
    from src.backtest.evidence_validation import validate_pattern_evidence
    frame = bars([(100, 101, 99, 100, 100)]*500)
    result = validate_pattern_evidence([], frame, PatternBacktestConfig(tickers=["TEST"]))
    assert not result["promotion_eligible"]
    assert result["overall"]["win_rate"] is None


def test_temporal_windows_include_purge_gap_and_no_shared_trade_labels():
    from src.backtest.evidence_validation import validate_pattern_evidence
    frame = bars([(100, 101, 99, 100, 100)]*500)
    cfg = PatternBacktestConfig(tickers=["TEST"], max_hold_bars=5)
    trades, _ = fixed_engine(frame).run(cfg)
    result = validate_pattern_evidence(trades, frame, cfg)
    windows = result["windows"]
    assert pd.Timestamp(windows["development"]["end"]) < pd.Timestamp(windows["validation"]["start"])
    assert pd.Timestamp(windows["validation"]["end"]) < pd.Timestamp(windows["holdout"]["start"])
    assert result["purge_bars"] == 5


def test_lab_keeps_warmup_and_does_not_label_past_window_end():
    from src.backtest.validation_lab.common import ValidationLabConfig
    from src.backtest.validation_lab.research_board_backtest import run_research_board_backtest
    frame = bars([(100, 101, 99, 100, 100)]*200)
    cfg = ValidationLabConfig(tickers=["TEST"], start=str(frame.index[100].date()),
                              end=str(frame.index[150].date()), horizons=[5], step_bars=1)
    observed = []
    def record(ticker, window, **kwargs):
        observed.append(window.copy())
        return {"trade_bias": "long", "research_classification": "Watchlist", "volume_regime": "normal"}
    with patch("src.backtest.validation_lab.research_board_backtest._build_point_in_time_record", side_effect=record):
        result = run_research_board_backtest(cfg, frames={"TEST": frame})
    assert result["samples"] and observed[0].index[0] == frame.index[0]
    assert all(frame.index[100] <= pd.Timestamp(s["entry_date"]) <= frame.index[145] for s in result["samples"])


def test_legacy_Aplus_engine_uses_only_prior_bars_and_global_position_cap():
    from src.backtest.engine import BacktestEngine
    frame = bars([(100, 101, 99, 100, 100)]*240)
    observed = []
    class Indicators:
        def calculate(self, history, ticker, *args):
            observed.append((ticker, len(history)))
            return SimpleNamespace(price=float(history.Close.iloc[-1]), trend="bullish", atr=2)
    scorer = SimpleNamespace(score=lambda *args: SimpleNamespace(grade="A+"))
    engine = BacktestEngine(max_days=5)
    engine.patterns = SimpleNamespace(detect=lambda *args: [])
    trades = engine.simulate_portfolio({"AAA": frame, "BBB": frame, "CCC": frame, "NVDA": frame}, Indicators(), scorer)
    assert trades and not any(t.ticker == "NVDA" for t in trades)
    assert all(t.grade == "A+" for t in trades)
    assert all(row["open_positions"] <= 2 for row in engine.equity_curve)
    assert all(n >= 200 for _, n in observed)
    first = trades[0]
    assert pd.Timestamp(first.entry_date) == frame.index[200]
    for date in frame.index:
        active = sum(pd.Timestamp(t.entry_date) <= date <= pd.Timestamp(t.exit_date) for t in trades)
        assert active <= 2
    metrics = engine.metrics(trades)
    assert metrics["drawdown_basis"] == "daily_close_mark_to_market"
    assert metrics["max_drawdown_pct"] < 0  # Costs accrue even with flat prices.
    assert all(t.position_size <= engine.initial_capital*.2 for t in trades)


def test_legacy_requires_Aplus_and_flattens_final_positions():
    from src.backtest.engine import BacktestEngine
    with pytest.raises(ValueError, match="A\\+"):
        BacktestEngine(min_grade="A")
    frame = bars([(100, 101, 99, 100, 100)]*202)
    engine = BacktestEngine(max_days=10)
    engine.patterns = SimpleNamespace(detect=lambda *args: [])
    indicators = SimpleNamespace(calculate=lambda *args: SimpleNamespace(trend="bullish", atr=2))
    scorer = SimpleNamespace(score=lambda *args: SimpleNamespace(grade="A+"))
    trades = engine.simulate("TEST", frame, indicators, scorer)
    assert trades and any(t.exit_reason == "end_of_data" for t in trades)
    assert engine.equity_curve[-1]["open_positions"] == 0


def test_legacy_trailing_cannot_use_todays_high_before_todays_low():
    from src.backtest.engine import BacktestEngine
    frame = bars([(100, 101, 99, 100, 100)]*203)
    frame.iloc[200] = [100, 112, 95, 110, 100]
    frame.iloc[201] = [105, 108, 103, 104, 100]
    engine = BacktestEngine(max_days=10)
    engine.patterns = SimpleNamespace(detect=lambda *args: [])
    indicators = SimpleNamespace(calculate=lambda *args: SimpleNamespace(trend="bullish", atr=10))
    scorer = SimpleNamespace(score=lambda *args: SimpleNamespace(grade="A+"))
    trades = engine.simulate("TEST", frame, indicators, scorer)
    first = next(t for t in trades if t.entry_date == str(frame.index[200])[:10])
    assert first.exit_date == str(frame.index[201])[:10]
    assert first.exit_reason == "gap_stop"


def test_saved_backtest_evidence_endpoint_is_offline(tmp_path, monkeypatch):
    import json
    from fastapi.testclient import TestClient
    from src.webhook_server import app
    from src.app import workspace_routes
    monkeypatch.setenv("THESIQ_AUTH_ENABLED", "false")
    monkeypatch.setattr(workspace_routes, "ROOT", tmp_path)
    path = tmp_path / "data/research/companies/QQQ/strategy_backtests.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"sample_size": 30, "validation_status": "needs_more_evidence", "validation": {"promotion_eligible": False}}))
    with patch("requests.sessions.Session.request", side_effect=AssertionError("network forbidden")):
        result = TestClient(app).get("/api/workspace/backtest-evidence/QQQ")
    assert result.status_code == 200 and result.json()["cached_only"]
    assert not result.json()["promotion_eligible"]
