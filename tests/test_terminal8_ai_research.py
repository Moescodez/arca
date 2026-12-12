"""TERMINAL-8 — AI research intelligence tests."""

from __future__ import annotations

import json
import os
from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True)
def isolate_ai_artifacts(tmp_path, monkeypatch):
    from src.research import ticker_data
    from src.ai import llm_cache

    monkeypatch.setattr(ticker_data, "COMPANIES_ROOT", tmp_path / "companies")
    monkeypatch.setattr(llm_cache, "CACHE_ROOT", tmp_path / "ai_cache")


def test_evidence_packet_compiles_with_missing_data():
    from src.ai.evidence_compiler import compile_evidence_packet

    packet = compile_evidence_packet("ZZZZTEST")
    assert packet["ticker"] == "ZZZZTEST"
    assert "sections" in packet
    assert isinstance(packet.get("missing_data"), list)
    assert packet.get("packet_hash")


def test_evidence_packet_includes_source_freshness_fields():
    from src.ai.evidence_compiler import compile_evidence_packet

    packet = compile_evidence_packet("AMD")
    for sec in (packet.get("sections") or {}).values():
        assert "source" in sec
        assert "freshness" in sec
        assert "missing_or_available" in sec


def test_rules_only_brief_without_api_key():
    from src.ai.pipeline import run_ai_research_brief

    with patch.dict(os.environ, {"THESIQ_LLM_ENABLED": "false", "LLM_ENABLED": "false"}, clear=False):
        brief = run_ai_research_brief("AMD", mode="rules-only", use_cache=False)
    assert brief.get("mode") == "rules_only"
    assert brief.get("summary")
    assert "buy now" not in (brief.get("summary") or "").lower()


def test_llm_mode_refuses_when_disabled():
    from src.ai.pipeline import run_ai_research_brief

    with patch.dict(os.environ, {"THESIQ_LLM_ENABLED": "false"}, clear=False):
        brief = run_ai_research_brief("AMD", mode="llm", use_cache=False)
    assert brief.get("mode") == "rules_only"
    assert "LLM" in str(brief.get("provider_status") or brief.get("guardrail_warnings"))


def test_provider_health_missing_api_key():
    from src.ai.llm_health import run_provider_health

    with patch.dict(os.environ, {"THESIQ_LLM_ENABLED": "true", "OPENAI_API_KEY": "your_openai_api_key_here"}, clear=False):
        health = run_provider_health()
    assert health.get("llm_enabled") is False


def test_output_schema_validates():
    from src.ai.output_schemas import validate_output_dict

    out = validate_output_dict({"summary": "test", "confidence_label": "INVALID"})
    assert out["confidence_label"] == "LOW_CONFIDENCE_MISSING_DATA"


def test_forbidden_language_detected():
    from src.ai.llm_guardrails import scan_forbidden_language

    hits = scan_forbidden_language("You must enter this trade now for guaranteed profit")
    assert hits


def test_fake_citation_detected():
    from src.ai.llm_guardrails import detect_fake_citations

    packet = {"sections": {"technicals": {}, "risk_plan": {}}}
    warnings = detect_fake_citations({"source_references": [{"section": "totally_unknown_xyz"}]}, packet)
    assert warnings


def test_unsupported_target_guardrail():
    from src.ai.llm_guardrails import detect_analyst_target_misuse

    packet = {"sections": {"analysts": {"value": {"analyst_view": {"price_target_range": "500-600"}}}}}
    warnings = detect_analyst_target_misuse({"summary": "analyst target becomes system target"}, packet)
    assert isinstance(warnings, list)


def test_ai_thesis_tab_renders_rules_only():
    from src.ui.ticker_research_page import render_ticker_research_page

    payload = {
        "ticker": "AMD",
        "data_loaded": True,
        "active_tab": "ai_thesis",
        "overview": {},
        "ai_thesis": {
            "source_status": "verified",
            "evaluation_mode": "rules_only",
            "ai_research_brief": "Rules-only brief.",
            "bullish_thesis": "Bull case from evidence.",
            "bearish_thesis": "Bear case.",
            "guardrail_status": "ok",
            "model_used": "rules-only",
        },
        "chart": {"status": "missing"},
    }
    html = render_ticker_research_page(payload)
    assert "Rules-only" in html or "rules_only" in html
    assert "Traceback" not in html


def test_stale_data_warning_in_freshness_check():
    from src.ai.pipeline import run_ai_freshness_check

    r = run_ai_freshness_check("ZZZZTEST")
    assert r.get("freshness_label") in (
        "READY_FOR_AI_REVIEW",
        "READY_WITH_STALE_WARNINGS",
        "NOT_READY_MISSING_CORE_DATA",
    )


def test_ai_news_brief_handles_empty():
    from src.ai.pipeline import run_ai_news_brief

    r = run_ai_news_brief("ZZZZTEST", mode="rules-only")
    assert r.get("metadata_only") is True or r.get("missing_evidence")


def test_ai_options_review_missing_chain():
    from src.ai.pipeline import run_ai_options_review

    r = run_ai_options_review("ZZZZTEST")
    assert "options_research" in str(r.get("missing_evidence") or r.get("summary"))


def test_ai_confluence_low_score():
    from src.ai.pipeline import run_ai_confluence_explain

    r = run_ai_confluence_explain("ZZZZTEST")
    assert r.get("manual_review_required") is True or r.get("missing_evidence")


def test_batch_review_safe_limits():
    from src.ai.pipeline import run_ai_batch_review

    r = run_ai_batch_review(["A", "B", "C", "D", "E", "F", "G"], mode="rules-only", safe=True)
    assert len(r.get("tickers") or []) <= 5


def test_cost_report_works():
    from src.ai.llm_cost_control import cost_report

    r = cost_report()
    assert "calls_today" in r


def test_no_api_key_in_provider_status():
    from src.ai.provider_registry import get_provider_status

    with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-secret-test-key"}, clear=False):
        s = get_provider_status()
    blob = json.dumps(s)
    assert "sk-secret" not in blob
