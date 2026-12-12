"""Legacy Excel dashboard reporter (archived)."""

from src.utils.legacy_shim import load_legacy_module

_mod = load_legacy_module("output/excel_reporter.py")
SOXLExcelReporter = _mod.SOXLExcelReporter

__all__ = ["SOXLExcelReporter"]
