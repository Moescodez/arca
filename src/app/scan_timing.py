"""Lightweight scan section timing for console progress."""

from __future__ import annotations

import time
from typing import Dict, Optional


class ScanSectionTimer:
    """Print started/finished lines with elapsed seconds."""

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled
        self._starts: dict[str, float] = {}
        self.elapsed: Dict[str, float] = {}

    def start(self, label: str) -> None:
        if not self.enabled:
            return
        self._starts[label] = time.monotonic()
        print(f"⏱ {label} started")

    def finish(self, label: str, *, note: str = "") -> float:
        if not self.enabled:
            return 0.0
        started = self._starts.pop(label, None)
        elapsed = time.monotonic() - started if started is not None else 0.0
        self.elapsed[label] = elapsed
        suffix = f" ({note})" if note else ""
        print(f"⏱ {label} finished ({elapsed:.1f}s){suffix}")
        return elapsed

    def print_summary(self, *, total_elapsed: Optional[float] = None) -> None:
        if not self.enabled or not self.elapsed:
            return
        print("\n⏱ SCAN TIMING SUMMARY")
        mapping = {
            "sentiment fetch": "sentiment time",
            "market data fetch": "market data time",
            "analyst reports": "analyst report time",
            "export": "export time",
        }
        for key, label in mapping.items():
            if key in self.elapsed:
                print(f"   · {label}: {self.elapsed[key]:.1f}s")
        if total_elapsed is not None:
            print(f"   · total time: {total_elapsed:.1f}s")
