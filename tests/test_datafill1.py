"""DATAFILL1 — real data coverage and provider enrichment tests."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from configs.data_source_capabilities import build_source_capability_matrix, capability_summary
from src.data.provider_interface import make_response
from src.data.provider_registry import get_provider_registry
from src.data.datafill.refresh_prices import _price_sanity
from src.data.datafill.refresh_fundamentals import _compare_sources, _normalize_merged
from src.data.datafill.refresh_catalysts import _dedupe_headlines
from src.research.outcome_quality import evaluate_outcome_legitimacy, TOP5_LEGITIMACY_THRESHOLD


def test_provider_response_sanitizes_secrets():
    r = make_response(
        success=False,
        source_name="test",
        ticker="AMD",
        data_category="price",
        error_message="api_key=sk-secret123 failed",
    )
    assert "sk-" not in (r.error_message or "")


def test_capability_matrix_detects_modules():
    caps = build_source_capability_matrix()
    assert len(caps) >= 8
    yahoo = next(c for c in caps if c.source_name == "Yahoo Finance" and c.category == "price_ohlcv")
    assert yahoo.implemented is True


def test_capability_summary():
    s = capability_summary()
    assert s["total_sources"] >= 8
    assert "by_category" in s


def test_provider_registry():
    reg = get_provider_registry()
    assert reg.list_capabilities()
    assert reg.by_category("fundamentals")


def test_price_sanity_blocks_suspicious():
    price_payload = {"corroborated": {"canonical_value": 200.0, "agreement_status": "Conflict"}}
    ohlcv_payload = {"closes": {"yahoo": 100.0}}
    sanity = _price_sanity("AMD", price_payload, ohlcv_payload)
    assert sanity["suspicious_price_flag"] is True


def test_price_sanity_single_source_ok_with_match():
    price_payload = {"corroborated": {"canonical_value": 100.0, "agreement_status": "Single Source"}}
    ohlcv_payload = {"closes": {"yahoo": 100.0}}
    sanity = _price_sanity("AMD", price_payload, ohlcv_payload)
    assert sanity["suspicious_price_flag"] is False


def test_fundamentals_source_conflict():
    sources = {
        "yahoo": {"revenue": 1000000},
        "alpha": {"revenue": 2000000},
    }
    comp = _compare_sources(sources)
    assert "revenue" in comp["conflicting_fields"]


def test_fundamentals_single_source_warning():
    sources = {"yahoo": {"revenue": 1000000}}
    comp = _compare_sources(sources)
    assert "revenue" in comp["single_source_fields"]


def test_normalize_merged_maps_fields():
    merged = {"available": True, "market_cap": 1e11, "trailing_pe": 25.0, "sector": "Technology", "profit_margin": 0.2}
    norm = _normalize_merged(merged)
    assert norm["market_cap"] == 1e11
    assert norm["trailing_pe"] == 25.0
    assert norm["net_margin"] == 0.2


def test_catalyst_dedupe_headlines():
    items = [{"title": "Same Story"}, {"title": "Same Story"}, {"title": "Other"}]
    assert len(_dedupe_headlines(items)) == 2


def test_outcome_legitimacy_low_for_sparse_record():
    rec = {"ticker": "AMD", "data_status": "BAD_DATA", "historical_dependability_label": "INSUFFICIENT"}
    with patch("src.opportunity.evidence_completeness_gate.evaluate_evidence_completeness") as mock_ev:
        mock_ev.return_value = {
            "evidence_completeness_score": 20,
            "evidence_completeness_label": "Failed",
            "high_conviction_allowed": False,
            "manual_review_required": True,
            "data_coverage_label": "Missing",
        }
        with patch("src.opportunity.research_board_export.research_board_row", return_value={"research_classification": "Avoid / Poor Evidence", "risk_label": "BAD_RISK"}):
            with patch("src.opportunity.target_projection.build_target_projection", return_value={}):
                with patch("src.opportunity.backtest_first_ranker._check_price_sanity", return_value=(False, ["price_missing"], [])):
                    with patch("src.opportunity.backtest_first_ranker._top5_evidence_blocks", return_value=(["BAD_RISK"], [])):
                        out = evaluate_outcome_legitimacy(rec)
    assert out["outcome_legitimacy_score"] < TOP5_LEGITIMACY_THRESHOLD
    assert out["top5_legitimacy_allowed"] is False


def test_sec_provider_missing_user_agent(tmp_path, monkeypatch):
    monkeypatch.delenv("SEC_EDGAR_USER_AGENT", raising=False)
    from src.data import sec_edgar_provider

    monkeypatch.setattr(sec_edgar_provider, "SEC_CACHE", tmp_path)
    result = sec_edgar_provider.refresh_sec_filings_for_ticker("AMD")
    assert result["sec_status"] == "KEY_MISSING"
    assert (tmp_path / "AMD_sec_summary.json").exists()


def test_options_manual_checklist_when_no_chain(tmp_path, monkeypatch):
    from src.data.datafill import refresh_options as ro

    monkeypatch.setattr(ro, "OPTIONS_CACHE", tmp_path / "options")
    monkeypatch.setattr(ro, "MANUAL_OPTIONS", tmp_path / "manual")
    with patch("src.data.multi_source_fetcher.fetch_options_multi_source") as mock:
        mock.return_value = {"chain_available": False, "expirations": []}
        result = ro.refresh_options_for_ticker("AMD", safe=True)
    assert result["options_data_status"] == "MANUAL_REVIEW_REQUIRED"
    assert result.get("manual_checklist_path")


def test_fetch_gap_formatting_helper():
    from src.data.fetch_gap_planner import _normalize_command_spacing

    fixed = _normalize_command_spacing("pythonmain.py refresh-multi-source-data --tickers AMD--safe")
    assert "AMD --safe" in fixed
    assert "python main.py" in fixed


def test_enrich_record_applies_fundamentals_cache(tmp_path, monkeypatch):
    from src.data import datafill
    from src.data.datafill import enrichment_bridge as bridge

    fund_dir = tmp_path / "data" / "cache" / "fundamentals"
    fund_dir.mkdir(parents=True)
    (fund_dir / "AMD_fundamentals_normalized.json").write_text(
        '{"normalized": {"revenue": 1e9, "sector": "Technology"}, "fields_present": 2}',
        encoding="utf-8",
    )
    monkeypatch.setattr(bridge, "ROOT", tmp_path)
    rec = {"ticker": "AMD", "data_status": "BAD_DATA"}
    out = bridge.enrich_record_from_datafill(rec)
    assert out["fundamentals_snapshot"]["revenue"] == 1e9
    assert out["datafill_enrichment"].get("fundamentals_cache_fields") == 2


def test_cache_field_value_from_fundamentals(tmp_path, monkeypatch):
    from src.data.datafill import enrichment_bridge as bridge

    fund_dir = tmp_path / "data" / "cache" / "fundamentals"
    fund_dir.mkdir(parents=True)
    (fund_dir / "NVDA_fundamentals_normalized.json").write_text(
        '{"normalized": {"eps": 5.2}}', encoding="utf-8"
    )
    monkeypatch.setattr(bridge, "ROOT", tmp_path)
    assert bridge.cache_field_value("NVDA", "eps") == 5.2


def test_datafill_baseline_structure():
    with patch("src.data.data_edge_verification.run_verify_data_edge", return_value={"DATA_EDGE_VERIFIED": "NO"}):
        with patch("src.data.source_health_check.run_source_health_check", return_value={"overall_status": "ENABLED"}):
            with patch("src.data.data_coverage_audit.run_data_coverage_audit", return_value={"tickers": []}):
                with patch("src.data.fetch_gap_planner.run_fetch_gap_plan", return_value={"plans": []}):
                    with patch("src.opportunity.backtest_first_ranker.rank_top_candidates_from_latest", return_value={"candidates": [], "blocked_candidates": []}):
                        with patch("src.data.datafill.baseline.write_report", return_value={"markdown": "/tmp/x.md", "json": "/tmp/x.json"}):
                            from src.data.datafill.baseline import capture_datafill_baseline

                            payload = capture_datafill_baseline()
    assert payload["data_edge_verdict"] == "NO"
    assert "top_blocked_reasons" in payload
