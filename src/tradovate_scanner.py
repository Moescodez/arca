"""Compatibility import for the archived Tradovate scanner."""
from legacy_archive.src.scanners.tradovate_scanner import TradovateScanner, main
__all__ = ["TradovateScanner", "main"]
