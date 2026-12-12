"""Legacy ML predictor (archived)."""

from src.utils.legacy_shim import load_legacy_module

_mod = load_legacy_module("ml/predictor.py")
MLPredictor = _mod.MLPredictor

__all__ = ["MLPredictor"]
