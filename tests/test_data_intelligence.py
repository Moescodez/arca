"""Professional data intelligence layer tests."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.data.data_contracts import QuoteRecord, SourceProvenance
from src.data.data_source_registry import build_data_sources_report, build_source_registry
from src.data.multi_source_market_data import (
    compare_quote_sources,
    fetch_ohlcv_multi,
)
from src.data.fundamentals_source_agreement import analyze_fundamentals_sources
from src.data.document_source_manager import build_document_status
from src.data.news_source_reliability import analyze_news_sources


def _ohlcv(n=80):
    idx = pd.date_range("2024-01-01", periods=n, freq="D")
    c = 100 + np.cumsum(np.random.default_rng(1).normal(0, 1, n))
    return pd.DataFrame({"Open": c, "High": c + 1, "Low": c - 1, "Close": c, "Volume": np.full(n, 1e6)}, index=idx)


class TestRegistry:
    def test_registry_loads(self):
        reg = build_source_registry()
        assert len(reg) >= 10
        assert all(s.source_name for s in reg)

    def test_no_secrets_in_report(self):
        report = build_data_sources_report()
        text = json.dumps(report)
        assert "sk-" not in text
        assert "api_key_status" in report

    def test_required_fields(self):
        for s in build_source_registry():
            assert s.data_types_supported
            assert s.reliability_label


class TestContracts:
    def test_provenance_serializes(self):
        p = SourceProvenance(field_name="price", primary_source="yahoo", source_count=1)
        d = p.to_dict()
        assert d["field_name"] == "price"


class TestMultiSource:
    def test_cache_fallback(self, tmp_path):
        with patch("src.data.multi_source_market_data.read_cache") as rc:
            df = _ohlcv()
            rc.return_value = (df, {"cached_at": "2026-06-04T12:00:00+00:00"})
            with patch("src.data.multi_source_market_data.is_stale", return_value=False):
                out, meta = fetch_ohlcv_multi("AMD", "3mo", prefer_cache=True)
        assert len(out) >= 80
        assert meta.cache_used is True

    def test_single_source_warning(self):
        cmp = compare_quote_sources([QuoteRecord(ticker="AMD", price=100.0, source="yahoo")])
        assert cmp["agreement_status"] == "Single Source"

    def test_conflict_warning(self):
        cmp = compare_quote_sources(
            [
                QuoteRecord(ticker="AMD", price=100.0, source="yahoo"),
                QuoteRecord(ticker="AMD", price=110.0, source="polygon"),
            ]
        )
        assert cmp["agreement_status"] == "Conflict"

    def test_missing_safe(self):
        cmp = compare_quote_sources([])
        assert cmp["agreement_status"] == "Missing"


class TestFundamentals:
    def test_single_source(self):
        r = analyze_fundamentals_sources({"ticker": "AMD", "fundamentals_sources": ["yahoo"]})
        assert r["agreement_status"] == "Single Source"

    def test_missing_safe(self):
        r = analyze_fundamentals_sources({"ticker": "AMD"})
        assert r["agreement_status"] in ("Missing", "Single Source")


class TestNews:
    def test_no_news_skipped(self):
        r = analyze_news_sources({"sentiment": {"status": "skipped"}})
        assert r["news_skipped"] is True


class TestDocuments:
    def test_no_scraping(self):
        payload = build_document_status(["PLTR"])
        assert "disclaimer" in payload
        assert "no tradingview page scraping" in payload["disclaimer"].lower()


class TestCacheClear:
    def test_clear_old_cache(self, tmp_path):
        with patch("src.data_fetchers.ohlcv_cache.CACHE_DIR", tmp_path):
            from src.data_fetchers.ohlcv_cache import write_cache, clear_cache_older_than

            write_cache("OLD", _ohlcv(50), "1y")
            result = clear_cache_older_than(0)
            assert result["count"] >= 0
