"""TERMINAL-8 — LLM response cache (runtime — not committed)."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[2]
CACHE_ROOT = ROOT / "data" / "ai_cache"


def _cache_dir(ticker: str) -> Path:
    return CACHE_ROOT / ticker.upper().strip()


def cache_key(
    ticker: str,
    *,
    packet_hash: str,
    prompt_name: str,
    model_alias: str,
    prompt_version: str = "1.0",
) -> str:
    raw = f"{ticker}|{packet_hash}|{prompt_name}|{model_alias}|{prompt_version}"
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def cache_path(ticker: str, key: str) -> Path:
    return _cache_dir(ticker) / f"{key}.json"


def get_cached(ticker: str, key: str) -> Optional[Dict[str, Any]]:
    path = cache_path(ticker, key)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def set_cached(ticker: str, key: str, payload: Dict[str, Any]) -> Path:
    path = cache_path(ticker, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload.setdefault("cached_at", datetime.now(timezone.utc).replace(microsecond=0).isoformat())
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return path


def clear_cache(ticker: str) -> int:
    d = _cache_dir(ticker)
    if not d.exists():
        return 0
    count = 0
    for f in d.glob("*.json"):
        f.unlink(missing_ok=True)
        count += 1
    return count


def cache_status(ticker: Optional[str] = None) -> Dict[str, Any]:
    if ticker:
        d = _cache_dir(ticker)
        files = list(d.glob("*.json")) if d.exists() else []
        return {"ticker": ticker.upper(), "entries": len(files), "path": str(d)}
    if not CACHE_ROOT.exists():
        return {"entries": 0, "path": str(CACHE_ROOT)}
    total = sum(1 for _ in CACHE_ROOT.rglob("*.json"))
    return {"entries": total, "path": str(CACHE_ROOT)}
