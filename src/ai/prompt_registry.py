"""TERMINAL-8 — Versioned prompt registry."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import yaml

ROOT = Path(__file__).resolve().parents[2]
PROMPTS_CONFIG = ROOT / "configs" / "ai_prompts.yaml"
GUARDRAILS_CONFIG = ROOT / "configs" / "ai_guardrails.yaml"


def _load_yaml(path: Path) -> Dict[str, Any]:
    if path.exists():
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {}


def get_system_prompt() -> str:
    cfg = _load_yaml(GUARDRAILS_CONFIG)
    return (cfg.get("system_prompt") or "").strip()


def get_prompt_spec(name: str) -> Dict[str, Any]:
    cfg = _load_yaml(PROMPTS_CONFIG)
    prompts = cfg.get("prompts") or {}
    return prompts.get(name) or {}


def build_prompt(name: str, evidence_json: str, *, extra: str = "") -> str:
    spec = get_prompt_spec(name)
    system = get_system_prompt()
    task = spec.get("task") or name
    rules = spec.get("rules") or []
    rules_text = "\n".join(f"- {r}" for r in rules)
    schema = spec.get("output_schema") or "AIResearchBrief"
    version = _load_yaml(PROMPTS_CONFIG).get("version") or "1.0"
    return f"""{system}

## Prompt: {name} (v{version})
Task: {task}
Output schema: {schema}

Rules:
{rules_text}

{extra}

## Evidence packet (ONLY source of truth — do not use model memory)
{evidence_json}
"""
