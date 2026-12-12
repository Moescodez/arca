"""Filesystem cache for earnings history."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, Optional

from configs.earnings_history import EARNINGS_HISTORY_CACHE_DIR, EARNINGS_HISTORY_TTL_SEC


def cache_path(ticker: str) -> Path:
    return EARNINGS_HISTORY_CACHE_DIR / f"{ticker.upper().strip()}.json"


def is_stale(payload: Optional[Dict[str, Any]], *, ttl_sec: int = EARNINGS_HISTORY_TTL_SEC) -> bool:
    if not payload or not payload.get("fetched_at"):
        return True
    try:
        from datetime import datetime

        ts = datetime.fromisoformat(str(payload["fetched_at"]).replace("Z", "+00:00"))
        age = time.time() - ts.timestamp()
        return age > ttl_sec
    except Exception:
        return True


def load_earnings_history_cache(ticker: str) -> Optional[Dict[str, Any]]:
    path = cache_path(ticker)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def write_earnings_history_cache(ticker: str, payload: Dict[str, Any]) -> Path:
    EARNINGS_HISTORY_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = cache_path(ticker)
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    payload["cache_path"] = str(path)
    return path
