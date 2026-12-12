"""Tests for TV-MIRROR1 TradingView-equivalent data mirror."""

from pathlib import Path

import pytest

from configs.tradingview_equivalent_field_map import (
    build_tradingview_equivalent_field_map,
    field_map_summary,
    fields_for_group,
)
from src.data.canonical_field_resolver import (
    ProviderFieldValue,
    detect_period_mismatch,
    normalize_unit_scale,
    resolve_canonical_field,
    resolve_field_group,
)
from src.data.tv_equivalent.run import build_capabilities_report, build_coverage_report


def test_field_map_has_no_tradingview_scrape_source():
    fields = build_tradingview_equivalent_field_map()
    for f in fields:
        assert f.preferred_machine_source != "tradingview_scraper"
        assert "scrape" not in f.preferred_machine_source.lower()
        assert f.tradingview_direct_pull_status in (
            "official_external_source_available",
            "display_only_not_pulled",
            "webhook_only",
            "unavailable_without_license",
        )


def test_reported_date_vs_fiscal_period_detected():
    msg = detect_period_mismatch(
        {"reported_date": "2025-08-04", "period_type": "event"},
        {"fiscal_period": "2025-08-04", "period_type": "quarterly"},
    )
    assert msg is not None


def test_annual_vs_ttm_mismatch_detected():
    msg = detect_period_mismatch(
        {"period_type": "annual"},
        {"period_type": "TTM"},
    )
    assert "period_type mismatch" in msg


def test_unit_scale_normalized():
    val, scale = normalize_unit_scale(1.5, "millions")
    assert val == 1_500_000
    assert scale == "raw"


def test_conflicting_providers_flagged():
    res = resolve_canonical_field(
        "market_cap",
        [
            ProviderFieldValue(provider="yahoo_finance", value=100.0),
            ProviderFieldValue(provider="alpha_vantage", value=200.0),
        ],
    )
    assert res.agreement_status == "Conflict"


def test_canonical_source_selected_with_reason():
    res = resolve_canonical_field(
        "eps_diluted",
        [
            ProviderFieldValue(provider="alpha_vantage", value=0.33, period_type="quarterly"),
            ProviderFieldValue(provider="yahoo_finance", value=0.32, period_type="quarterly"),
        ],
        source_priority=["alpha_vantage", "yahoo_finance"],
    )
    assert res.canonical_source == "alpha_vantage"
    assert res.canonical_value == 0.33


def test_resolve_field_group_missing_safe():
    out = resolve_field_group(["market_cap", "pe_ratio"], {})
    assert "market_cap" in out["missing_fields"]
    assert "pe_ratio" in out["missing_fields"]


def test_capabilities_report_no_scraping():
    payload = build_capabilities_report()
    assert payload["no_scraping_policy"] is True
    md_guardrails = " ".join(payload["guardrails"]).lower()
    assert "scraping" in md_guardrails
    assert "no tradingview page scraping" in md_guardrails


def test_coverage_report_structure():
    payload = build_coverage_report("PLTR")
    assert payload["tickers"][0]["ticker"] == "PLTR"


def test_markdown_and_docs_no_buy_sell_language():
    payload = build_capabilities_report()
    text = str(payload).lower()
    assert "buy" not in text
    assert "sell" not in text


def test_no_tradingview_scraper_module_in_repo():
    root = Path(__file__).resolve().parents[1]
    forbidden_files = list(root.glob("**/tradingview_scraper*.py")) + list(root.glob("**/scrape_tradingview*.py"))
    assert forbidden_files == []
    for path in (root / "src").rglob("*.py"):
        if path.name.startswith("test_"):
            continue
        content = path.read_text(encoding="utf-8", errors="ignore").lower()
        assert "def scrape_tradingview" not in content
        assert "tradingview_scraper" not in content


def test_group_fields_non_empty():
    assert len(fields_for_group("overview")) >= 5
    assert len(fields_for_group("earnings")) >= 5


def test_field_map_summary_counts():
    summary = field_map_summary()
    assert summary["total_fields"] > 50
    assert summary["no_scraping_policy"] is True
