"""TERMINAL-8 — Config-driven LLM provider registry."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

ROOT = Path(__file__).resolve().parents[2]
MODELS_CONFIG = ROOT / "configs" / "ai_models.yaml"


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, str(default)).strip().lower()
    return raw in ("1", "true", "yes", "on")


def _load_models_config() -> Dict[str, Any]:
    if MODELS_CONFIG.exists():
        return yaml.safe_load(MODELS_CONFIG.read_text(encoding="utf-8")) or {}
    return {}


def is_llm_enabled() -> bool:
    """True when THESIQ_LLM_ENABLED or legacy LLM_ENABLED is on and key present."""
    if _env_bool("THESIQ_LLM_ENABLED", False) or _env_bool("LLM_ENABLED", False):
        key = (os.getenv("OPENAI_API_KEY") or "").strip()
        return bool(key) and not key.lower().startswith("your_")
    return False


def get_provider_status() -> Dict[str, Any]:
    """Safe provider status — never includes API keys."""
    enabled = is_llm_enabled()
    provider = (os.getenv("THESIQ_LLM_PROVIDER") or os.getenv("LLM_PROVIDER") or "openai").strip()
    key_present = bool((os.getenv("OPENAI_API_KEY") or "").strip()) and not (
        os.getenv("OPENAI_API_KEY") or ""
    ).lower().startswith("your_")
    status = "LLM_AVAILABLE" if enabled else "RULES_ONLY"
    if not key_present and (_env_bool("THESIQ_LLM_ENABLED", False) or _env_bool("LLM_ENABLED", False)):
        status = "PROVIDER_AUTH_FAILED"
    elif not enabled and (key_present or _env_bool("THESIQ_LLM_ENABLED", False)):
        status = "LLM_UNAVAILABLE"
    return {
        "llm_enabled": enabled,
        "rules_only_available": True,
        "provider": provider if enabled else "rules",
        "status": status,
        "model_aliases": list((_load_models_config().get("aliases") or {}).keys()),
        "daily_budget_usd": os.getenv("THESIQ_LLM_DAILY_BUDGET_USD", ""),
        "timeout_seconds": os.getenv("THESIQ_LLM_TIMEOUT_SECONDS", "60"),
        "research_only": True,
    }


def resolve_model_alias(alias: str) -> Dict[str, Any]:
    """Resolve alias to provider + model name."""
    cfg = _load_models_config()
    aliases = cfg.get("aliases") or {}
    spec = aliases.get(alias) or aliases.get("standard") or {}
    if spec.get("provider") == "rules" or alias == "offline_rules_only":
        return {"provider": "rules", "model": "rules-only", "alias": alias, "max_tokens": 0}
    provider = (
        os.getenv(spec.get("provider_env") or "THESIQ_LLM_PROVIDER")
        or os.getenv("LLM_PROVIDER")
        or "openai"
    ).strip()
    model_env = spec.get("model_env") or "THESIQ_LLM_MODEL_STANDARD"
    model = (os.getenv(model_env) or os.getenv("LLM_MODEL") or spec.get("fallback_model") or "gpt-4o-mini").strip()
    max_tok_env = spec.get("max_tokens_env") or "THESIQ_LLM_MAX_TOKENS"
    max_tokens = int(os.getenv(max_tok_env) or spec.get("default_max_tokens") or 4096)
    return {
        "provider": provider,
        "model": model,
        "alias": alias,
        "max_tokens": max_tokens,
    }
