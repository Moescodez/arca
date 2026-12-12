"""Workflow parity hook for preset TV-XAUUSD-PATTERN-CENSUS-PARITY-v1. Same rules as census_parity_hook, run against the
XAUUSD reference. Verdict is CENSUS_COMPARED or INTEGRITY_FAIL; never a pass by itself."""
from __future__ import annotations

from src.research import census_parity_hook as base

base.pcp.configure('xauusd')
signals_from_export = base.signals_from_export
compare = base.compare
