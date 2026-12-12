"""Earnings Intelligence cache I/O."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, Optional

from configs.earnings_intelligence import EARNINGS_INTEL_CACHE_DIR, ENGINE_RESULT_TTL


def ticker_cache_path(ticker: str) -> Path:
    return EARNINGS_INTEL_CACHE_DIR / f"{ticker.upper()}.json"


def read_cache(ticker: str, ttl_sec: int = ENGINE_RESULT_TTL) -> Optional[Dict[str, Any]]:
    path = ticker_cache_path(ticker)
    if not path.exists():
        return None
    try:
        if time.time() - path.stat().st_mtime > ttl_sec:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def write_cache(ticker: str, payload: Dict[str, Any]) -> Path:
    EARNINGS_INTEL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = ticker_cache_path(ticker)
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return path
