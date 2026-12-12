"""
Optional OpenAI second-pass for weekly brief — evidence-bound, no trade advice.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

BANNED_TERMS = re.compile(
    r"\b(buy|sell|take trade|guaranteed|automatic signal|entry now|final decision)\b",
    re.I,
)

SUPPORTED_SECTIONS = (
    "executive_summary",
    "market_recap",
    "this_week_focus",
    "strategy_candidates",
    "contradictions_or_warnings",
    "manual_checks",
    "human_approval_required",
)


def _empty_result() -> Dict[str, Any]:
    return {
        "executive_summary": [],
        "market_recap": [],
        "this_week_focus": [],
        "strategy_candidates": [],
        "contradictions_or_warnings": [],
        "manual_checks": [],
        "human_approval_required": [],
        "confidence": "Low",
        "unsupported_claims_removed": [],
    }


def _sanitize_list(items: Any, *, section: str) -> List[str]:
    out: List[str] = []
    removed: List[str] = []
    if not isinstance(items, list):
        return out
    for raw in items:
        text = str(raw).strip()
        if not text:
            continue
        if BANNED_TERMS.search(text):
            removed.append(text)
            continue
        if not text.lower().startswith(f"[{section}]") and section:
            text = f"[{section}] {text}"
        out.append(text)
    return out


def filter_openai_output(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Remove banned language and normalize list sections."""
    result = _empty_result()
    removed: List[str] = []
    for key in SUPPORTED_SECTIONS:
        cleaned = _sanitize_list(payload.get(key), section=key)
        if isinstance(payload.get(key), list):
            for raw in payload.get(key):
                if BANNED_TERMS.search(str(raw)):
                    removed.append(str(raw))
        result[key] = cleaned
    result["confidence"] = str(payload.get("confidence") or "Medium")
    if result["confidence"] not in ("High", "Medium", "Low"):
        result["confidence"] = "Medium"
    result["unsupported_claims_removed"] = list(
        dict.fromkeys((payload.get("unsupported_claims_removed") or []) + removed)
    )
    return result


def generate_weekly_brief_with_openai(
    evidence_bundle: Dict[str, Any],
    *,
    api_key: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Call OpenAI to refine weekly brief sections from local evidence only.
    Returns None if OpenAI unavailable or disabled.
    """
    key = (api_key or "").strip()
    if not key or key.lower().startswith("your_"):
        return None

    try:
        from openai import OpenAI
    except ImportError:
        return None

    system = (
        "You are a research operations editor for a professional market research lab. "
        "Use ONLY the evidence JSON provided. Do not invent market facts, prices, or news. "
        "If data is missing, say missing. Do not give buy/sell advice or trade commands. "
        "Use terms: market context, research focus, evidence quality, source confidence, "
        "validation context, manual review required, strategy candidate, watch condition, "
        "invalidation condition, human approval required. "
        "Prefix each bullet with [section_name] matching the JSON field. "
        "Return valid JSON only with keys: executive_summary, market_recap, this_week_focus, "
        "strategy_candidates, contradictions_or_warnings, manual_checks, human_approval_required, "
        "confidence, unsupported_claims_removed."
    )
    user = json.dumps(evidence_bundle, indent=2, default=str)[:120000]

    try:
        client = OpenAI(api_key=key)
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=0.2,
            response_format={"type": "json_object"},
        )
        content = resp.choices[0].message.content or "{}"
        parsed = json.loads(content)
        return filter_openai_output(parsed)
    except Exception:
        return None
