"""Phase 8 — SOXL-focused scan universe and grouped output."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configs.settings import (
    SCAN_GROUP_PRIMARY_LEVERAGED,
    SCAN_GROUP_SEMICONDUCTOR_LEADERS,
    SCAN_GROUP_MARKET_CONTEXT,
    SOXL_QUICK_SCAN_TICKERS,
    SOXL_FULL_SCAN_TICKERS,
    get_scan_plan,
    ticker_scan_group,
    soxl_focused_tickers,
)


def test_primary_etfs_include_soxl_soxs():
    assert "SOXL" in SCAN_GROUP_PRIMARY_LEVERAGED
    assert "SOXS" in SCAN_GROUP_PRIMARY_LEVERAGED


def test_semiconductor_leaders_core():
    for sym in ("NVDA", "AMD", "SMH", "SOXX"):
        assert sym in SCAN_GROUP_SEMICONDUCTOR_LEADERS


def test_market_context_spy_qqq():
    assert SCAN_GROUP_MARKET_CONTEXT == ["SPY", "QQQ"]


def test_quick_scan_tickers_order():
    tickers = SOXL_QUICK_SCAN_TICKERS
    assert tickers[0] == "SOXL"
    assert tickers[1] == "SOXS"
    assert "SPY" in tickers and "QQQ" in tickers
    assert len(tickers) == len(set(tickers))


def test_full_scan_includes_extended():
    assert len(SOXL_FULL_SCAN_TICKERS) > len(SOXL_QUICK_SCAN_TICKERS)


def test_scan_plan_groups():
    quick = get_scan_plan("quick")
    assert len(quick) == 3
    assert quick[0][0] == "primary_leveraged_etfs"

    full = get_scan_plan("full")
    assert len(full) >= 3
    keys = [g[0] for g in full]
    assert "extended_holdings" in keys


def test_ticker_scan_group_mapping():
    assert ticker_scan_group("SOXL") == "primary_leveraged_etfs"
    assert ticker_scan_group("NVDA") == "semiconductor_leaders"
    assert ticker_scan_group("SPY") == "market_context"
    assert ticker_scan_group("INTC") == "extended_holdings"


def test_focused_universe_no_duplicates():
    assert len(soxl_focused_tickers()) == len(set(soxl_focused_tickers()))
