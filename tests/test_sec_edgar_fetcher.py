"""Tests for SEC EDGAR fetcher and enrichment."""

import json
from unittest.mock import MagicMock, patch

from src.data_fetchers.sec_edgar_fetcher import (
    SecJsonResult,
    _looks_like_ticker_map,
    _parse_company_tickers_payload,
    classify_earnings_quality,
    classify_management_tone,
    extract_guidance_comment,
    fetch_sec_filing_context,
    load_ticker_cik_map,
    resolve_cik,
)
from src.strategy.sec_catalyst_enrichment import enrich_sec_document_context
from src.strategy.sec_coverage_summary import (
    build_sec_coverage_stats,
    format_sec_coverage_console,
)


SEC_COMPANY_TICKERS_SAMPLE = {
    "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
    "1": {"cik_str": 1045810, "ticker": "NVDA", "title": "NVIDIA CORP"},
}


def test_parse_company_tickers_includes_aapl_and_nvda():
    mapping = _parse_company_tickers_payload(SEC_COMPANY_TICKERS_SAMPLE)
    assert mapping["AAPL"] == "320193"
    assert mapping["NVDA"] == "1045810"


def test_looks_like_ticker_map_rejects_raw_sec_payload():
    assert _looks_like_ticker_map(SEC_COMPANY_TICKERS_SAMPLE) is False
    assert _looks_like_ticker_map({"AAPL": "320193", "NVDA": "1045810"}) is True


def test_load_ticker_cik_map_parses_raw_sec_cache(tmp_path, monkeypatch):
    monkeypatch.setattr("src.data_fetchers.sec_edgar_fetcher.CACHE_DIR", tmp_path)
    cache_path = tmp_path / "company_tickers.json"
    cache_path.write_text(json.dumps(SEC_COMPANY_TICKERS_SAMPLE), encoding="utf-8")

    with patch("src.data_fetchers.sec_edgar_fetcher._get_json") as mock_get:
        mapping = load_ticker_cik_map()

    assert mapping["AAPL"] == "320193"
    mock_get.assert_not_called()


def test_resolve_cik_network_error_vs_missing_ticker():
    def _load_network_error(*_args, **kwargs):
        err = kwargs.get("error_out")
        if err is not None:
            err.append("network_error")
        return {}

    with patch(
        "src.data_fetchers.sec_edgar_fetcher.load_ticker_cik_map",
        side_effect=_load_network_error,
    ):
        cik, reason = resolve_cik("AAPL")
        assert cik is None
        assert reason == "network_error"

    with patch(
        "src.data_fetchers.sec_edgar_fetcher.load_ticker_cik_map",
        return_value={"MSFT": "789019"},
    ):
        cik, reason = resolve_cik("AAPL")
        assert cik is None
        assert reason == "ticker_not_in_map"

    with patch(
        "src.data_fetchers.sec_edgar_fetcher.load_ticker_cik_map",
        return_value={"AAPL": "320193"},
    ):
        cik, reason = resolve_cik("aapl")
        assert cik == "320193"
        assert reason is None


def test_classify_tone_and_quality():
    text = "Company exceeded expectations and raised guidance with strong demand."
    assert classify_management_tone(text) == "Bullish"
    assert classify_earnings_quality(text) == "Strong"
    assert "guidance" in extract_guidance_comment(text).lower()


def test_enrich_sec_skips_etf():
    out = enrich_sec_document_context({"ticker": "SPY", "instrument_type": "etf"})
    assert out.get("sec_filings_available") is False


def test_enrich_sec_fallback_fields():
    mock_ctx = MagicMock()
    mock_ctx.available = True
    mock_ctx.cik = "320193"
    mock_ctx.company_name = "Apple Inc."
    mock_ctx.latest_10k_date = "2025-10-31"
    mock_ctx.latest_10q_date = "2026-01-31"
    mock_ctx.latest_8k_date = "2026-02-01"
    mock_ctx.latest_8k_description = "Results of Operations"
    mock_ctx.document_excerpt = "Apple exceeded revenue guidance and strong outlook for services."
    mock_ctx.guidance_comment = "strong outlook for services"
    mock_ctx.management_tone_label = "Bullish"
    mock_ctx.earnings_quality_label = "Strong"
    mock_ctx.key_risks = ""
    mock_ctx.document_summary = "Apple exceeded revenue guidance"
    mock_ctx.to_dict.return_value = {"available": True}

    with patch(
        "src.strategy.sec_catalyst_enrichment.fetch_sec_filing_context",
        return_value=mock_ctx,
    ):
        out = enrich_sec_document_context({"ticker": "AAPL"})

    assert out["sec_filings_available"] is True
    assert out["sec_catalyst_fallback"] is True
    assert out["management_tone_label"] == "Bullish"
    assert out["data_integrations"]["sec_edgar"] == "available"


def test_sec_coverage_summary_dedupes_tickers():
    ranked = [
        {"ticker": "AAPL", "sec_filings_available": True, "sec_catalyst_fallback": True},
        {"ticker": "AAPL", "sec_filings_available": False},
        {"ticker": "SPY", "sec_filings_available": False},
    ]
    stats = build_sec_coverage_stats(ranked)
    assert stats["total_tickers"] == 2
    assert stats["sec_available_count"] == 1
    assert stats["sec_missing_count"] == 1
    assert "AAPL" in stats["sec_available_tickers"]
    assert "SPY" in stats["sec_missing_tickers"]

    console = format_sec_coverage_console(ranked)
    assert "SEC EDGAR COVERAGE" in console
    assert "Tickers: 2" in console


def test_fetch_sec_context_with_mocked_submissions(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.data_fetchers.sec_edgar_fetcher.CACHE_DIR",
        tmp_path / "sec",
    )

    ticker_map = {"AAPL": "320193"}

    submissions = {
        "name": "Apple Inc.",
        "filings": {
            "recent": {
                "form": ["8-K", "10-Q", "10-K"],
                "filingDate": ["2026-02-01", "2026-01-15", "2025-10-31"],
                "accessionNumber": ["0000320193-26-000001", "0000320193-26-000002", "0000320193-25-000099"],
                "primaryDocument": ["a8k.htm", "q10.htm", "10k.htm"],
                "primaryDocDescription": ["Results of Operations", "Quarterly report", "Annual report"],
                "items": ["2.02", "", ""],
            }
        },
    }

    with patch(
        "src.data_fetchers.sec_edgar_fetcher.load_ticker_cik_map",
        return_value=ticker_map,
    ):
        with patch(
            "src.data_fetchers.sec_edgar_fetcher.fetch_submissions",
            return_value=submissions,
        ):
            with patch(
                "src.data_fetchers.sec_edgar_fetcher.fetch_filing_excerpt",
                return_value="Apple raised guidance and strong demand in the quarter.",
            ):
                ctx = fetch_sec_filing_context("AAPL")

    assert ctx.available is True
    assert ctx.latest_8k_date == "2026-02-01"
    assert ctx.management_tone_label == "Bullish"
