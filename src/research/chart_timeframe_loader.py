"""Phase 10 — load OHLCV for a timeframe with clean status codes."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from src.research.chart_cache import chart_artifact_path, save_chart_artifact
from src.research.timeframes import (
    STATUS_DATA_OK,
    STATUS_INSUFFICIENT_BARS,
    STATUS_PROVIDER_RATE_LIMITED,
    STATUS_STALE_DATA,
    STATUS_TIMEFRAME_UNSUPPORTED,
    get_timeframe_spec,
    normalize_timeframe,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _parse_ts(ts: Any) -> Optional[datetime]:
    try:
        return pd.Timestamp(ts).to_pydatetime().replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _freshness_status(last_bar: Optional[datetime], max_hours: float) -> str:
    if not last_bar:
        return STATUS_INSUFFICIENT_BARS
    age_h = (datetime.now(timezone.utc) - last_bar.replace(tzinfo=timezone.utc)).total_seconds() / 3600
    if age_h > max_hours:
        return STATUS_STALE_DATA
    return STATUS_DATA_OK


def load_chart_timeframe(
    ticker: str,
    timeframe: str,
    *,
    safe: bool = True,
    refresh: bool = False,
    persist: bool = True,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Fetch OHLCV for one timeframe. Never fabricates bars."""
    sym = ticker.upper().strip()
    tf = normalize_timeframe(timeframe)
    spec = get_timeframe_spec(tf)
    meta: Dict[str, Any] = {
        "ticker": sym,
        "timeframe": tf,
        "provider": None,
        "bars": 0,
        "start_timestamp": None,
        "end_timestamp": None,
        "freshness": None,
        "status": STATUS_TIMEFRAME_UNSUPPORTED,
        "artifact_path": str(chart_artifact_path(sym, tf)),
        "warnings": [],
        "research_only": True,
    }

    if not spec:
        meta["warnings"].append(f"Unsupported timeframe: {timeframe}")
        return pd.DataFrame(), meta

    from src.data_fetchers.ohlcv_cache import fetch_with_cache
    from src.research.chart_indicators import resample_ohlcv

    period = spec["yahoo_period"]
    interval = spec["yahoo_interval"]
    try:
        df, fetch_meta = fetch_with_cache(sym, period, interval, prefer_cache=safe and not refresh)
    except Exception as exc:
        meta["warnings"].append(str(exc))
        meta["status"] = STATUS_PROVIDER_RATE_LIMITED
        return pd.DataFrame(), meta

    meta["provider"] = fetch_meta.get("source", "yahoo")
    if fetch_meta.get("rate_limited") or fetch_meta.get("error"):
        meta["status"] = STATUS_PROVIDER_RATE_LIMITED
        meta["warnings"].append(str(fetch_meta.get("error") or "provider rate limited"))
        return pd.DataFrame(), meta

    if df is None or df.empty:
        meta["status"] = STATUS_INSUFFICIENT_BARS
        meta["warnings"].append("No OHLCV returned from provider")
        return pd.DataFrame(), meta

    if spec.get("resample_from"):
        before = len(df)
        df = resample_ohlcv(df, spec["resample_from"])
        meta["resampled"] = True
        meta["resample_rule"] = spec["resample_from"]
        meta["bars_before_resample"] = before
        if df.empty:
            meta["status"] = STATUS_INSUFFICIENT_BARS
            meta["warnings"].append("Resampling produced no bars")
            return pd.DataFrame(), meta

    bars = len(df)
    meta["bars"] = bars
    meta["start_timestamp"] = str(df.index[0])[:19] if bars else None
    meta["end_timestamp"] = str(df.index[-1])[:19] if bars else None
    last_ts = _parse_ts(df.index[-1]) if bars else None
    fresh_status = _freshness_status(last_ts, spec["freshness_hours"])
    meta["freshness"] = meta["end_timestamp"]

    if bars < spec["min_bars"]:
        meta["status"] = STATUS_INSUFFICIENT_BARS
        meta["warnings"].append(f"Only {bars} bars; minimum {spec['min_bars']} required")
    elif fresh_status == STATUS_STALE_DATA:
        meta["status"] = STATUS_STALE_DATA
        meta["warnings"].append(f"Data older than {spec['freshness_hours']}h freshness threshold")
    else:
        meta["status"] = STATUS_DATA_OK

    if bars > spec["max_bars"]:
        df = df.tail(spec["max_bars"])
        meta["bars"] = len(df)
        meta["warnings"].append(f"Trimmed to max_bars={spec['max_bars']}")

    if persist:
        save_chart_artifact(
            sym,
            tf,
            {
                **meta,
                "yahoo_period": period,
                "yahoo_interval": interval,
                "saved_at": _now_iso(),
            },
        )

    return df, meta


def refresh_timeframes(
    ticker: str,
    timeframes: Optional[List[str]] = None,
    *,
    all_timeframes: bool = False,
    safe: bool = True,
) -> Dict[str, Any]:
    from src.research.timeframes import SUPPORTED_TIMEFRAMES

    sym = ticker.upper().strip()
    tfs = list(SUPPORTED_TIMEFRAMES) if all_timeframes else (timeframes or ["1D"])
    results = []
    for tf in tfs:
        _, meta = load_chart_timeframe(sym, tf, safe=safe, refresh=not safe, persist=True)
        results.append(meta)
    return {"ticker": sym, "refreshed": results, "research_only": True}
