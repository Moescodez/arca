"""Legacy ML research helpers (archived — optional scan annotations only)."""

from src.utils.legacy_shim import load_legacy_module

_mod = load_legacy_module("ml/__init__.py")
MLPredictor = _mod.MLPredictor
OptionalMLResearch = _mod.OptionalMLResearch
is_ml_scan_enabled = _mod.is_ml_scan_enabled

__all__ = ["MLPredictor", "OptionalMLResearch", "is_ml_scan_enabled"]
