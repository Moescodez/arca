"""Sparkline + peer carousel UI helpers."""

from __future__ import annotations

from src.ui.peer_carousel import build_peer_cards, peer_carousel_html
from src.ui.sparkline import load_sparkline_closes, sparkline_html, sparkline_svg


def test_sparkline_svg_renders():
    svg = sparkline_svg([100.0, 102.0, 101.0, 105.0, 104.0])
    assert "sparkline" in svg
    assert "polyline" in svg
    assert "#089981" in svg or "#f23645" in svg


def test_sparkline_empty():
    svg = sparkline_svg([])
    assert "sparkline-empty" in svg


def test_load_sparkline_closes_optional():
    # May be None without cache — function must not raise
    result = load_sparkline_closes("ZZZZNOTICKER")
    assert result is None or isinstance(result, list)


def test_sparkline_html():
    html = sparkline_html("NVDA", closes=[10.0, 11.0, 10.5, 12.0])
    assert "svg" in html


def test_build_peer_cards_excludes_self():
    records = [
        {"ticker": "NVDA", "sector": "Electronic technology", "current_price": 100},
        {"ticker": "AMD", "sector": "Electronic technology", "current_price": 50},
    ]
    cards = build_peer_cards("NVDA", records, max_peers=5)
    tickers = [c["ticker"] for c in cards]
    assert "NVDA" not in tickers
    assert len(cards) >= 1


def test_peer_carousel_html_structure():
    peers = [
        {
            "ticker": "AMD",
            "company_name": "Advanced Micro Devices",
            "logo_url": "https://example.com/amd.svg",
            "current_price": 150.0,
            "daily_change_pct": 1.2,
        }
    ]
    html = peer_carousel_html("NVDA", peers)
    assert "peer-carousel-track" in html
    assert "peer-card" in html
    assert "AMD" in html


def test_build_research_row_sparkline_field():
    from src.app.research_dashboard import build_research_row

    row = build_research_row({"ticker": "NVDA", "company_name": "NVIDIA"})
    assert "sparkline_closes" in row
    assert row["sparkline_closes"] is None or isinstance(row["sparkline_closes"], list)
