"""Tests for TradingView-style ticker logo helpers."""

from __future__ import annotations

from src.ui.ticker_logo import (
    initials_avatar_data_uri,
    resolve_company_name,
    resolve_logo_url,
    ticker_initials,
    ticker_logo_api_payload,
    ticker_logo_html,
    ticker_symbol_cell_html,
    tradingview_slug,
)


def test_tradingview_slug_known_tickers():
    assert tradingview_slug("NVDA") == "nvidia"
    assert tradingview_slug("AMD") == "advanced-micro-devices"
    assert tradingview_slug("BRK.B") == "berkshire-hathaway"


def test_tradingview_slug_fallback():
    assert tradingview_slug("xyz") == "xyz"
    assert tradingview_slug("BRK.A") == "berkshire-hathaway"


def test_resolve_logo_url_tradingview_cdn():
    url = resolve_logo_url("NVDA")
    assert url == "https://s3-symbol-logo.tradingview.com/nvidia--big.svg"


def test_resolve_logo_url_record_override():
    custom = "https://example.com/logo.svg"
    assert resolve_logo_url("NVDA", custom) == custom


def test_ticker_initials():
    assert ticker_initials("NVDA") == "NV"
    assert ticker_initials("A") == "A"
    assert ticker_initials("BRK.B") == "BR"


def test_initials_avatar_data_uri():
    uri = initials_avatar_data_uri("AMD")
    assert uri.startswith("data:image/svg+xml,")
    assert "AM" in uri or "%41%4D" in uri.upper()


def test_ticker_logo_html_includes_onerror():
    html = ticker_logo_html("PLTR")
    assert "ticker-logo" in html
    assert "palantir--big.svg" in html
    assert "onerror=" in html


def test_ticker_symbol_cell_html_structure():
    html = ticker_symbol_cell_html(
        "NVDA",
        company_name="NVIDIA Corporation",
        href="/research/ticker/NVDA",
    )
    assert 'class="ticker-symbol-cell"' in html
    assert "NVIDIA Corporation" in html
    assert 'class="ticker-symbol-link"' in html
    assert "NVDA" in html


def test_ticker_logo_api_payload():
    payload = ticker_logo_api_payload(
        "AMD",
        {"company_name": "Advanced Micro Devices, Inc."},
    )
    assert payload["ticker"] == "AMD"
    assert "advanced-micro-devices" in payload["logo_url"]
    assert payload["initials"] == "AM"
    assert payload["company_name"] == "Advanced Micro Devices, Inc."


def test_resolve_company_name_pltr_map():
    assert resolve_company_name("PLTR", overview={"company_name": "PLTR"}) == "Palantir Technologies Inc."


def test_resolve_company_name_prefers_real_record_name():
    assert resolve_company_name(
        "PLTR",
        record={"company_name": "Palantir Technologies Inc."},
    ) == "Palantir Technologies Inc."


def test_build_research_row_includes_logo_fields():
    from src.app.research_dashboard import build_research_row

    row = build_research_row(
        {
            "ticker": "NVDA",
            "company_name": "NVIDIA Corporation",
            "current_price": 950.25,
            "daily_change_pct": 1.42,
        }
    )
    assert row["company_name"] == "NVIDIA Corporation"
    assert "nvidia--big.svg" in row["logo_url"]
    assert row["current_price"] == 950.25
    assert row["daily_change_pct"] == 1.42
