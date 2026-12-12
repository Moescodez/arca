"""SOXL Ultimate Prediction Engine — configuration package."""
from .settings import Settings, get_settings, validate_config, TEST_MODE

__all__ = ["Settings", "get_settings", "validate_config", "TEST_MODE"]
