"""CLI helpers for validation lab commands."""

from __future__ import annotations

import sys
from typing import List, Optional

from src.backtest.validation_lab.common import ValidationLabConfig, parse_horizons


def _parse_list_flag(name: str, default: Optional[List[str]] = None) -> Optional[List[str]]:
    for i, arg in enumerate(sys.argv):
        if arg == name and i + 1 < len(sys.argv):
            rest = []
            for a in sys.argv[i + 1 :]:
                if a.startswith("--"):
                    break
                rest.extend(a.split(","))
            return [v.strip() for v in rest if v.strip()] or default
    return default


def _parse_flag(name: str, default: Optional[str] = None) -> Optional[str]:
    for i, arg in enumerate(sys.argv):
        if arg == name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return default


def build_config_from_argv(*, default_tickers: Optional[List[str]] = None) -> ValidationLabConfig:
    tickers = [t.upper() for t in (_parse_list_flag("--tickers") or default_tickers or ["PLTR", "AMD", "NVDA"])]
    period = _parse_flag("--period", "6mo") or "6mo"
    horizons = parse_horizons(_parse_list_flag("--horizons"))
    max_samples = None
    limit = _parse_flag("--max-samples")
    if limit:
        try:
            max_samples = int(limit)
        except ValueError:
            pass
    return ValidationLabConfig(
        tickers=tickers,
        period=period,
        start=_parse_flag("--start"),
        end=_parse_flag("--end"),
        horizons=horizons,
        timeframes=_parse_list_flag("--timeframes", ["1d"]) or ["1d"],
        fast="--fast" in sys.argv,
        skip_news="--no-news" in sys.argv or "--fast" in sys.argv,
        max_samples=max_samples,
    )
