"""Phase A / STABILIZE-PR1 — ThesisIQ product branding."""

from configs.branding import (
    DASHBOARD_REPORT_PREFIX,
    DASHBOARD_TITLE,
    ENGINE_FOOTER,
    ENGINE_NAME,
    ENGINE_TAGLINE,
    WATCHLIST_JSON_PREFIX,
)
from configs.opportunity_universes import (
    OPPORTUNITY_UNIVERSE_KEYS,
    build_default_opportunity_tickers,
    get_opportunity_universe,
)


class TestPhaseARebrand:
    def test_branding_constants(self):
        assert ENGINE_NAME == "ARCA"
        assert "Backtest-supported" in ENGINE_FOOTER
        assert "ARCA" in DASHBOARD_TITLE
        assert "Opportunity_Engine_Dashboard" in DASHBOARD_REPORT_PREFIX
        assert WATCHLIST_JSON_PREFIX == "opportunity_watchlist"

    def test_opportunity_scan_universe_exists(self):
        assert "opportunity_scan" in OPPORTUNITY_UNIVERSE_KEYS
        uni = get_opportunity_universe("opportunity_scan")
        assert len(uni.tickers) >= 20
        assert "NVDA" in uni.tickers
        assert "UNH" in uni.tickers

    def test_soxl_not_center_of_default_universe(self):
        tickers = build_default_opportunity_tickers()
        assert "SOXL" in tickers  # still present as ETF ticker
        assert "SOXS" in tickers
        # default universe is much broader than SOXL-only
        assert len(tickers) > 15
        assert "JPM" in tickers or "XOM" in tickers

    def test_soxl_focus_is_legacy_labeled(self):
        uni = get_opportunity_universe("soxl_focus")
        assert "Legacy" in uni.label

    def test_scan_opportunities_entrypoint(self):
        from src.app.opportunity_scan import scan_default_opportunities

        assert callable(scan_default_opportunities)

    def test_main_has_scan_opportunities_command(self):
        import main

        assert hasattr(main, "run_scan_opportunities")
