"""
AI-RESEARCH1 — Optional LLM provider abstraction (OpenAI default).
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Optional

from src.research.research_packet import PROMPT_TEMPLATE

FORBIDDEN_IN_OUTPUT = re.compile(
    r"\b(buy|sell|trade now|guaranteed|risk-free|sure profit|must enter|take this contract)\b",
    re.I,
)

DEFAULT_MODEL = "gpt-4o-mini"


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, str(default)).strip().lower()
    return raw in ("1", "true", "yes", "on")


def is_llm_available() -> bool:
    if not _env_bool("LLM_ENABLED", False):
        return False
    key = (os.getenv("OPENAI_API_KEY") or "").strip()
    return bool(key) and not key.lower().startswith("your_")


def _load_prompt_template() -> str:
    if PROMPT_TEMPLATE.exists():
        return PROMPT_TEMPLATE.read_text(encoding="utf-8")
    return "You are a research reviewer. Return JSON only. No buy/sell advice."


def _compact_packet(packet: Dict[str, Any]) -> Dict[str, Any]:
    """Redact secrets and trim large nested blobs for LLM input."""
    safe = json.loads(json.dumps(packet, default=str))
    for key in list(safe.keys()):
        if key.startswith("_") or "api_key" in key.lower() or "secret" in key.lower():
            safe.pop(key, None)
    excerpt = safe.get("strategy_rules_excerpt")
    if isinstance(excerpt, str) and len(excerpt) > 3500:
        safe["strategy_rules_excerpt"] = excerpt[:3500] + "\n...[truncated]"
    return safe


def build_prompt(packet: Dict[str, Any]) -> str:
    template = _load_prompt_template()
    body = json.dumps(_compact_packet(packet), indent=2, default=str)
    return f"{template}\n\n---\n\n## User message — research packet\n\n{body}"


def parse_llm_response(response: str) -> Dict[str, Any]:
    text = (response or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.S)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
    return {}


def call_llm(prompt: str, *, api_key: Optional[str] = None) -> Optional[str]:
    key = (api_key or os.getenv("OPENAI_API_KEY") or "").strip()
    if not key or key.lower().startswith("your_"):
        return None
    provider = (os.getenv("LLM_PROVIDER") or "openai").strip().lower()
    model = (os.getenv("LLM_MODEL") or DEFAULT_MODEL).strip()
    if provider != "openai":
        return None
    try:
        from openai import OpenAI

        client = OpenAI(api_key=key)
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": "Research reviewer only. JSON output. No buy/sell advice.",
                },
                {"role": "user", "content": prompt[:120000]},
            ],
            temperature=0.2,
            response_format={"type": "json_object"},
        )
        return resp.choices[0].message.content
    except Exception:
        return None


def safe_llm_evaluate(packet: Dict[str, Any]) -> tuple[Optional[Dict[str, Any]], str]:
    """
    Attempt LLM evaluation. Returns (parsed_dict_or_none, status_message).
    Never raises; never prints API key.
    """
    if not is_llm_available():
        return None, "LLM unavailable — rules-only evaluation used"
    prompt = build_prompt(packet)
    raw = call_llm(prompt)
    if not raw:
        return None, "LLM call failed — rules-only evaluation used"
    parsed = parse_llm_response(raw)
    if not parsed:
        return None, "LLM response parse failed — rules-only evaluation used"
    if FORBIDDEN_IN_OUTPUT.search(json.dumps(parsed)):
        return None, "LLM output contained forbidden language — rules-only evaluation used"
    return parsed, "LLM evaluation used"
