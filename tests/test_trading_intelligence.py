"""Tests for Trading Intelligence V1 engines and scan orchestration."""

from __future__ import annotations

from unittest.mock import patch

import pandas as pd

from src.research.trading_intelligence.grading_engine import grade_trade
from src.research.trading_intelligence.relative_strength_engine import (
    compute_weighted_return,
    evaluate_relative_strength,
)
from src.research.trading_intelligence.risk_engine import evaluate_risk_management
from src.research.trading_intelligence.scanner import run_trading_intelligence_scan
from src.research.trading_intelligence.trend_engine import evaluate_trend
from src.research.trading_intelligence.volume_engine import evaluate_volume


def _make_df(*, n: int = 300, slope: float = 0.6, base: float = 100.0, vol: float = 1_000_000) -> pd.DataFrame:
    idx = pd.date_range("2025-01-01", periods=n, freq="D")
    close = [base + (i * slope) for i in range(n)]
    high = [c * 1.01 for c in close]
    low = [c * 0.99 for c in close]
    open_ = [c * 0.997 for c in close]
    volume = [vol for _ in range(n)]
    return pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": volume},
        index=idx,
    )


def test_trend_engine_detects_stage_2():
    df = _make_df()
    out = evaluate_trend(df, "TEST")
    assert out.trend_score == 100.0
    assert out.is_stage_2 is True
    assert out.failed_conditions == []


def test_relative_strength_ranking():
    strong = _make_df(slope=0.9, base=50)
    medium = _make_df(slope=0.3, base=50)
    weak = _make_df(slope=0.05, base=50)

    weighted = {}
    detail = {}
    failed = {}
    for sym, df in {"STRONG": strong, "MED": medium, "WEAK": weak}.items():
        w, d, f = compute_weighted_return(df["Close"])
        weighted[sym] = w
        detail[sym] = d
        failed[sym] = f

    out = evaluate_relative_strength("STRONG", weighted, detail, failed_by_ticker=failed)
    assert out.rank == 1
    assert out.relative_strength_score >= 90


def test_volume_engine_breakout_confirmation():
    df = _make_df(n=80)
    df.loc[df.index[-1], "Volume"] = df["Volume"].tail(20).mean() * 2.0
    df.loc[df.index[-1], "Close"] = df["Close"].iloc[-2] * 1.02
    out = evaluate_volume(df, "TEST")
    assert out.breakout_volume_confirmed is True
    assert out.volume_score > 60


def test_risk_management_rejects_bad_rr():
    out = evaluate_risk_management(
        "TEST",
        entry=100.0,
        stop=90.0,
        target=110.0,
        quality_grade="A",
    )
    assert out.approved is False
    assert "rr_below_1_5" in out.rejection_reasons


def test_trade_grading_no_trade_when_risk_fails():
    df = _make_df()
    trend = evaluate_trend(df, "TEST")
    volume = evaluate_volume(df, "TEST")
    weighted, detail, failed = compute_weighted_return(df["Close"])
    rs = evaluate_relative_strength(
        "TEST",
        {"TEST": weighted},
        {"TEST": detail},
        failed_by_ticker={"TEST": failed},
    )
    risk = evaluate_risk_management("TEST", entry=100.0, stop=99.0, target=100.2, quality_grade="A")
    grade = grade_trade("TEST", trend, rs, volume, risk)
    assert risk.approved is False
    assert grade.final_grade == "No Trade"


def test_compute_weighted_return_handles_multiindex_columns():
    df = _make_df()
    multi = df.copy()
    multi.columns = pd.MultiIndex.from_tuples(
        [("Close", "TEST"), ("Open", "TEST"), ("High", "TEST"), ("Low", "TEST"), ("Volume", "TEST")]
    )
    from src.research.trading_intelligence.ohlcv_utils import ohlcv_series

    close = ohlcv_series(multi, "Close")
    weighted, ret_map, failed = compute_weighted_return(close)
    assert weighted > 0
    assert ret_map["3m"] is not None


def test_scan_orchestration_with_mocked_fetch_and_journal():
    frames = {
        "AAA": _make_df(base=100, slope=0.7),
        "BBB": _make_df(base=80, slope=0.3),
    }

    def _fake_fetch(sym, period, interval, prefer_cache=True):
        return frames[sym], {"source": "test"}

    with patch("src.research.trading_intelligence.scanner.fetch_with_cache", side_effect=_fake_fetch), patch(
        "src.research.trading_intelligence.scanner.append_scan_rows",
        return_value="data/journal/trading_intelligence_scan.jsonl",
    ), patch("src.research.trading_intelligence.scanner.load_artifact", return_value={}):
        payload = run_trading_intelligence_scan(["AAA", "BBB"], safe=True, notes="test")

    assert payload["title"] == "Trading Intelligence V1 Scan"
    assert len(payload["rows"]) == 2
    assert payload["journal_path"].endswith("trading_intelligence_scan.jsonl")
    assert "approved" in payload["rows"][0]
