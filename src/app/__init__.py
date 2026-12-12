"""
Application runners: daily scan, automation, universe scans.
"""

__all__ = [
    "DailyScanner",
    "quick_scan",
    "orb_scan",
    "structure_scan",
    "swing_scan",
    "options_scan",
    "live_mode",
]


def __getattr__(name: str):
    if name in __all__:
        from src.app import daily_scan

        return getattr(daily_scan, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
