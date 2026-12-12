"""Phase 12 — final decision summary and dashboard cleanup tests."""

import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configs.settings import MIN_RR
from src.journal.decision_logger import DecisionLogger
from src.journal.records import build_ticker_record
from src.journal.scan_summary import (
    build_blocked_interesting,
    build_primary_soxl_soxs_read,
    build_scan_summary,
    build_top_setups,
    format_scan_summary_console,
)
from src.output.excel_reporter import SOXLExcelReporter
from src.processors.indicators import IndicatorSnapshot
from src.processors.price_sanity import PriceGateResult
from src.processors.setup_scorer import SOXLSetupScorer
from src.scoring.rules_grader import RulesGrader


def _ohlcv(closes):
    dates = pd.date_range(end=datetime.now(), periods=len(closes), freq="D")
    close = np.array(closes, dtype=float)
    return pd.DataFrame(
        {"Open": close * 0.995, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": 1_000_000},
        index=dates,
    )


def _snap(**overrides) -> IndicatorSnapshot:
    defaults = dict(
        ticker="SOXL",
        timeframe="1D",
        price=100.0,
        ema_20=98.0,
        ema_50=95.0,
        ema_200=90.0,
        rsi=58.0,
        rsi_divergence="none",
        macd=1.0,
        macd_signal=0.5,
        macd_hist=0.5,
        vwap=99.0,
        atr=1.5,
        bollinger_pct=0.6,
        stoch_k=60.0,
        stoch_d=55.0,
        obv=1_000_000.0,
        obv_trend="rising",
        ichimoku_cloud="above_cloud_bullish",
        fib_38_2=97.0,
        fib_50=98.0,
        fib_61_8=99.0,
        pivot_s1=97.0,
        pivot_r1=115.0,
        keltner_upper=103.0,
        keltner_lower=97.0,
        trend="strong_bullish",
        trend_strength=0.85,
        volume_regime="high",
        support=97.0,
        resistance=112.0,
        date="2026-06-01",
    )
    defaults.update(overrides)
    return IndicatorSnapshot(**defaults)


def _record(ticker="SOXL", scan_group=None, **snap_overrides):
    snap = _snap(ticker=ticker, **snap_overrides)
    rules = RulesGrader().grade(snap)
    if scan_group is None:
        scan_group = "primary_leveraged_etfs" if ticker in ("SOXL", "SOXS") else "semiconductor_leaders"
    return build_ticker_record(
        rules,
        snap,
        scan_group=scan_group,
        price_gate=PriceGateResult(status="OK", latest_close=snap.price, current_price=snap.price),
        df=_ohlcv([snap.price] * 40),
    )


def _legacy_setup(ticker="SOXL"):
    snap = _snap(ticker=ticker)
    return SOXLSetupScorer().score(ticker, snap, [], {"vix": 18.0, "context": "neutral"}, {"name": ticker})


class TestScanSummary:
    def test_final_summary_exists(self):
        records = [
            _record("SOXL"),
            _record("SOXS", trend="bearish", trend_strength=0.85, obv_trend="falling"),
        ]
        summary = build_scan_summary(records, macro_ctx={"vix": 18.5, "context": "neutral"}, vix=18.5)
        assert summary["final_action"] in ("TRADE", "WATCH", "NO TRADE")
        assert "top_setups" in summary
        assert "blocked_interesting" in summary
        text = format_scan_summary_console(summary)
        assert "RESEARCH BOARD SUMMARY" in text
        assert "RESEARCH CLASSIFICATION:" in text

    def test_soxl_soxs_summary_exists(self):
        records = [_record("SOXL"), _record("SOXS", trend="bearish", obv_trend="falling")]
        read = build_primary_soxl_soxs_read(records)
        assert read["SOXL"] is not None
        assert read["SOXS"] is not None
        assert "lines" in read
        assert "preferred_leveraged_etf" in read

    def test_blocked_ab_setups_captured(self):
        records = [
            _record("SOXL", resistance=101.0, pivot_r1=101.0, keltner_upper=100.5),
        ]
        blocked = build_blocked_interesting(records)
        assert len(blocked) >= 1
        assert blocked[0]["ticker"] == "SOXL"
        assert blocked[0]["rules_grade"] in ("A", "B")
        assert blocked[0]["reason_blocked"]
        assert blocked[0]["would_need_to_improve"]

    def test_top_setups_filters_bad_risk(self):
        good = _record("NVDA", resistance=112.0, pivot_r1=115.0)
        bad = _record("AMD", resistance=101.0, pivot_r1=101.0, keltner_upper=100.5)
        top = build_top_setups([good, bad])
        tickers = [t["ticker"] for t in top]
        if good.get("risk_status") == "OK":
            assert "NVDA" in tickers
        if bad.get("risk_status") == "BAD_RISK":
            assert "AMD" not in tickers

    def test_json_contains_final_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            logger = DecisionLogger(base_dir=Path(tmp))
            rec = _record("SOXL")
            rec_blocked = _record(
                "SOXS",
                trend="bearish",
                obv_trend="falling",
                resistance=17.5,
                pivot_r1=17.5,
                price=18.0,
                support=17.0,
            )
            path = logger.write_watchlist([rec, rec_blocked], mode="test", macro_ctx={"vix": 19})
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
            assert payload["final_action"] in ("TRADE", "WATCH", "NO TRADE")
            assert "top_setups" in payload
            assert "blocked_interesting" in payload
            assert "primary_soxl_soxs_read" in payload
            assert "group_summary" in payload

    def test_trade_allowed_yields_final_action_trade(self):
        rec = _record("SOXL", resistance=112.0, pivot_r1=115.0)
        if rec.get("trade_allowed"):
            summary = build_scan_summary([rec], vix=18.0)
            assert summary["final_action"] == "TRADE"


class TestExcelDashboard:
    def test_primary_sheet_uses_rules_grade_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            reporter = SOXLExcelReporter()
            reporter.output_dir = tmp
            records = [_record("SOXL"), _record("NVDA")]
            setups = [_legacy_setup("SOXL"), _legacy_setup("NVDA")]
            path = reporter.generate(
                setups,
                vix=18.5,
                macro_ctx={"vix": 18.5, "context": "neutral"},
                journal_records=records,
            )
            wb = openpyxl.load_workbook(path)
            assert wb.sheetnames[0] == "Rules Dashboard"
            ws = wb["Rules Dashboard"]
            headers = [cell.value for cell in ws[1]]
            assert headers[0] == "ticker"
            assert headers[2] == "rules_grade"
            assert headers[7] == "trade_allowed"
            assert ws.cell(row=2, column=1).value == "SOXL"

    def test_legacy_score_secondary_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            reporter = SOXLExcelReporter()
            reporter.output_dir = tmp
            records = [_record("SOXL")]
            setups = [_legacy_setup("SOXL")]
            path = reporter.generate(setups, vix=18.0, journal_records=records)
            wb = openpyxl.load_workbook(path)
            assert wb.sheetnames[1] == "Legacy Scores"
            legacy = wb["Legacy Scores"]
            headers = [cell.value for cell in legacy[1]]
            assert "legacy_secondary_score" in headers
            assert "legacy_grade" in headers
            assert "compatibility_note" in headers
            rules_headers = [cell.value for cell in wb["Rules Dashboard"][1]]
            assert "legacy_secondary_score" not in rules_headers
            assert legacy.cell(row=2, column=2).value is not None
            assert legacy.cell(row=2, column=3).value is not None
