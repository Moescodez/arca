"""Compatibility import for the ETF scanner retained by the public CLI/tests."""

from legacy_archive.src.scanners.etf_scanner import ETFScanner, main

__all__ = ["ETFScanner", "main"]
