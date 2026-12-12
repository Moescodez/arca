"""Per-ticker pipeline configuration with global defaults fallback."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict

from src.utils.instrument_id import contained_instrument_dir, normalize_instrument_id

ROOT = Path(__file__).resolve().parents[2]
DEFAULTS_PATH = ROOT / "configs" / "ticker_pipeline_defaults.json"
COMPANIES_ROOT = ROOT / "data" / "research" / "companies"


def _normalize_ticker(ticker: str) -> str:
    return normalize_instrument_id(ticker)


def _load_json(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def load_pipeline_config(ticker: str) -> Dict[str, Any]:
    """Merge global defaults with per-ticker pipeline_config.json when present."""
    sym = _normalize_ticker(ticker)
    config = deepcopy(_load_json(DEFAULTS_PATH))
    ticker_cfg = _load_json(contained_instrument_dir(COMPANIES_ROOT, sym) / "pipeline_config.json")
    if ticker_cfg:
        config.update(ticker_cfg)
    config["ticker"] = sym
    return config


def pipeline_config_path(ticker: str) -> Path:
    return contained_instrument_dir(COMPANIES_ROOT, ticker) / "pipeline_config.json"
