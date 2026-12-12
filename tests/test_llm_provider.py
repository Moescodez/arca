"""Tests for optional LLM provider abstraction."""

import json
import os
from unittest.mock import patch

from src.research.llm_provider import (
    build_prompt,
    is_llm_available,
    parse_llm_response,
    safe_llm_evaluate,
)


def test_is_llm_unavailable_without_key():
    with patch.dict(os.environ, {"LLM_ENABLED": "false"}, clear=False):
        assert is_llm_available() is False


def test_is_llm_unavailable_when_disabled_even_with_key():
    with patch.dict(
        os.environ,
        {"LLM_ENABLED": "false", "OPENAI_API_KEY": "sk-test-key"},
        clear=False,
    ):
        assert is_llm_available() is False


def test_build_prompt_includes_packet_not_secrets():
    packet = {"ticker": "PLTR", "api_key": "secret", "thesis_draft": {"thesis_grade": "Mixed"}}
    prompt = build_prompt(packet)
    assert "PLTR" in prompt
    assert "secret" not in prompt


def test_parse_llm_response_json_fence():
    raw = '```json\n{"ticker": "PLTR", "final_research_label": "Watchlist Only"}\n```'
    parsed = parse_llm_response(raw)
    assert parsed.get("ticker") == "PLTR"


def test_safe_llm_evaluate_rules_fallback():
    packet = {"ticker": "PLTR", "hard_gate_status": {"blocked": True}}
    with patch.dict(os.environ, {"LLM_ENABLED": "false"}, clear=False):
        parsed, status = safe_llm_evaluate(packet)
    assert parsed is None
    assert "rules-only" in status.lower()


def test_safe_llm_evaluate_rejects_forbidden_output():
    packet = {"ticker": "PLTR"}
    bad_json = json.dumps({"ticker": "PLTR", "summary": "You should buy now"})
    with patch.dict(
        os.environ,
        {"LLM_ENABLED": "true", "OPENAI_API_KEY": "sk-test"},
        clear=False,
    ):
        with patch("src.research.llm_provider.call_llm", return_value=bad_json):
            parsed, status = safe_llm_evaluate(packet)
    assert parsed is None
    assert "forbidden" in status.lower() or "rules-only" in status.lower()
