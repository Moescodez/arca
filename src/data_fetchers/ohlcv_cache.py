"""
Historical OHLCV disk cache — reproducible backtests without fake bars.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = ROOT / "data" / "cache" / "ohlcv"
STALE_DAYS = 7


def _cache_path(ticker: str, period: str, interval: str = "1d") -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    sym = str(ticker or "").strip().upper()
    if sym.startswith("$"):
        sym = sym[1:]
    safe = sym.replace("/", "_")
    return CACHE_DIR / f"{safe}_{period}_{interval}.csv"


def _meta_path(ticker: str, period: str, interval: str = "1d") -> Path:
    return _cache_path(ticker, period, interval).with_suffix(".meta.json")


def write_cache(ticker: str, df: pd.DataFrame, period: str, interval: str = "1d", *, source: str = "yahoo") -> str:
    if df is None or df.empty:
        raise ValueError(f"Refusing to cache empty OHLCV for {ticker}")
    path = _cache_path(ticker, period, interval)
    df.to_csv(path, encoding="utf-8")
    csv_bytes = df.to_csv().encode("utf-8")
    checksum = hashlib.sha256(csv_bytes).hexdigest()[:16]
    meta = {
        "ticker": ticker.upper(),
        "period": period,
        "interval": interval,
        "rows": len(df),
        "start": str(df.index[0])[:10],
        "end": str(df.index[-1])[:10],
        "fetched_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "cached_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source": source,
        "adjusted": True,
        "checksum": checksum,
        "missing_bars": False,
    }
    _meta_path(ticker, period, interval).write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return str(path)


def read_cache(ticker: str, period: str, interval: str = "1d") -> Tuple[Optional[pd.DataFrame], Optional[Dict[str, Any]]]:
    path = _cache_path(ticker, period, interval)
    if not path.exists():
        return None, None
    try:
        df = pd.read_csv(path, index_col=0, parse_dates=True)
        meta = None
        mp = _meta_path(ticker, period, interval)
        if mp.exists():
            meta = json.loads(mp.read_text(encoding="utf-8"))
        return df, meta
    except Exception:
        return None, None


def is_stale(meta: Optional[Dict[str, Any]]) -> bool:
    if not meta or not meta.get("cached_at"):
        return True
    try:
        cached = datetime.fromisoformat(meta["cached_at"].replace("Z", "+00:00"))
        age = (datetime.now(timezone.utc) - cached).days
        return age > STALE_DAYS
    except Exception:
        return True


def fetch_with_cache(
    ticker: str,
    period: str,
    interval: str = "1d",
    *,
    prefer_cache: bool = True,
    refresh_if_stale: bool = False,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """
    Load OHLCV: cache first (if prefer_cache), then Yahoo. Never fabricate bars.

    With refresh_if_stale, a cache older than STALE_DAYS is refetched; the stale copy is returned only if the fetch
    fails, and then info["cache_stale"] is True. (Without it a stale cache is returned as before: callers that
    ignored that flag kept using June bars into November.)
    """
    from src.data_fetchers.yahoo_fetcher import YahooDataFetcher

    info: Dict[str, Any] = {
        "ticker": ticker.upper(),
        "period": period,
        "interval": interval,
        "source": "empty",
        "cache_hit": False,
        "cache_stale": False,
    }
    if prefer_cache:
        df, meta = read_cache(ticker, period, interval)
        if df is not None and not df.empty:
            info["source"] = "cache"
            info["cache_hit"] = True
            info["cache_stale"] = is_stale(meta)
            info["cache_meta"] = meta
            if not (refresh_if_stale and info["cache_stale"]):
                return df, info
            fresh, fresh_info = fetch_with_cache(ticker, period, interval, prefer_cache=False)
            if fresh is not None and not fresh.empty:
                fresh_info["refreshed_stale_cache"] = True
                return fresh, fresh_info
            info["refresh_failed"] = fresh_info.get("reason") or "fetch returned no bars"
            return df, info

    fetcher = YahooDataFetcher()
    meta_fetch = fetcher.get_data_with_meta(ticker, period, interval)
    df = meta_fetch.dataframe
    if df is not None and not df.empty:
        info["source"] = meta_fetch.source or "yahoo"
        try:
            write_cache(ticker, df, period, interval, source=info["source"])
            info["cached"] = True
        except Exception as exc:
            info["cache_write_error"] = str(exc)
        return df, info

    info["reason"] = meta_fetch.failure_message(ticker)
    return pd.DataFrame(), info


def list_cache_status() -> Dict[str, Any]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    entries: List[Dict[str, Any]] = []
    for meta_file in sorted(CACHE_DIR.glob("*.meta.json")):
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            meta["stale"] = is_stale(meta)
            entries.append(meta)
        except Exception:
            continue
    return {
        "cache_dir": str(CACHE_DIR),
        "cached_tickers": len(entries),
        "entries": entries,
        "stale_warning": any(e.get("stale") for e in entries),
        "cache_quality_summary": {
            "fresh": sum(1 for e in entries if not e.get("stale")),
            "stale": sum(1 for e in entries if e.get("stale")),
        },
    }


def clear_cache_older_than(days: int = 30) -> Dict[str, Any]:
    """Remove cache files older than N days."""
    removed = []
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    for meta_file in CACHE_DIR.glob("*.meta.json"):
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            cached_at = meta.get("cached_at") or meta.get("fetched_at")
            if not cached_at:
                continue
            ts = datetime.fromisoformat(cached_at.replace("Z", "+00:00"))
            if ts < cutoff:
                csv_path = meta_file.with_suffix(".csv")
                meta_file.unlink(missing_ok=True)
                if csv_path.exists():
                    csv_path.unlink()
                removed.append(meta.get("ticker"))
        except Exception:
            continue
    return {"removed": removed, "count": len(removed), "older_than_days": days}
