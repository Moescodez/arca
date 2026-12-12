"""TERMINAL-8 — Route LLM calls by alias with safe fallback."""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Optional, Tuple

from src.ai.provider_registry import is_llm_enabled, resolve_model_alias

FORBIDDEN = re.compile(
    r"\b(buy now|sell now|trade now|must enter|guaranteed profit|sure win|profit call)\b",
    re.I,
)


def _parse_json_response(text: str) -> Dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    return {}


def call_model(
    prompt: str,
    *,
    alias: str = "standard",
    system_prompt: str = "",
) -> Tuple[Optional[Dict[str, Any]], str, Dict[str, Any]]:
    """
    Call LLM by alias. Returns (parsed_dict, status, meta).
    Never raises; never prints API keys.
    """
    meta = resolve_model_alias(alias)
    if not is_llm_enabled() or meta.get("provider") == "rules":
        return None, "RULES_ONLY_FALLBACK", meta

    key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not key or key.lower().startswith("your_"):
        return None, "PROVIDER_AUTH_FAILED", meta

    provider = meta.get("provider", "openai")
    if provider != "openai":
        return None, "LLM_UNAVAILABLE", meta

    timeout = float(os.getenv("THESIQ_LLM_TIMEOUT_SECONDS") or "60")
    try:
        from openai import OpenAI

        client = OpenAI(api_key=key, timeout=timeout)
        resp = client.chat.completions.create(
            model=meta["model"],
            messages=[
                {"role": "system", "content": system_prompt or "Research-only JSON output."},
                {"role": "user", "content": prompt[:120000]},
            ],
            temperature=0.2,
            max_tokens=meta.get("max_tokens") or 4096,
            response_format={"type": "json_object"},
        )
        raw = resp.choices[0].message.content or ""
        parsed = _parse_json_response(raw)
        if not parsed:
            return None, "LLM_UNAVAILABLE", meta
        if FORBIDDEN.search(json.dumps(parsed)):
            return None, "NEEDS_REVIEW", meta
        meta["usage"] = {
            "prompt_tokens": getattr(resp.usage, "prompt_tokens", None),
            "completion_tokens": getattr(resp.usage, "completion_tokens", None),
        }
        return parsed, "LLM_OK", meta
    except Exception as exc:
        err = str(exc).lower()
        if "rate" in err or "429" in err:
            return None, "PROVIDER_RATE_LIMITED", meta
        if "auth" in err or "401" in err or "403" in err:
            return None, "PROVIDER_AUTH_FAILED", meta
        return None, "LLM_UNAVAILABLE", meta
