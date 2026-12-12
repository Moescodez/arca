"""Compatibility surface for the archived optional ML research helper."""

import os

from src.utils.legacy_shim import load_legacy_module
from src.ml.predictor import MLPredictor

_mod = load_legacy_module("ml/scan_helpers.py")
OptionalMLResearch = _mod.OptionalMLResearch


def is_ml_scan_enabled() -> bool:
    """Read the opt-in dynamically so tests and CLI overrides are deterministic."""
    return os.getenv("ENABLE_ML_SCAN", "").lower() in ("1", "true", "yes", "on")


_mod.is_ml_scan_enabled = is_ml_scan_enabled

__all__ = ["MLPredictor", "OptionalMLResearch", "is_ml_scan_enabled"]
