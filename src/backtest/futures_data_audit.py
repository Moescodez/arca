"""Fail-closed ES/NQ data-source audit for historical validation."""

from __future__ import annotations

import os
import re
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

import pandas as pd
import requests


ROOT = Path(__file__).resolve().parents[2]
MASSIVE_BASE_URL = "https://api.massive.com"
EXACT_CONTRACT = re.compile(r"^(ES|NQ|RTY|M2K)[HMUZ]\d{1,2}$")
TICK_SIZE_BY_PRODUCT = {"ES": 0.25, "NQ": 0.25, "RTY": 0.10, "M2K": 0.10}
REQUIRED_FIELDS = (
    "open", "high", "low", "close", "volume", "window_start",
    "session_end_date", "ticker",
)


def quarterly_contract(product: str, as_of: Optional[date] = None) -> str:
    """Return the nearest non-expired quarterly code for access probing only."""
    as_of = as_of or date.today()
    product = product.upper()
    if product not in TICK_SIZE_BY_PRODUCT:
        raise ValueError("product must be ES, NQ, RTY, or M2K")
    month_codes = ((3, "H"), (6, "M"), (9, "U"), (12, "Z"))
    for month, code in month_codes:
        if as_of.month <= month:
            return f"{product}{code}{as_of.year % 10}"
    return f"{product}H{(as_of.year + 1) % 10}"


def _configured(name: str) -> bool:
    value = str(os.getenv(name) or "").strip()
    return bool(value) and not any(token in value.lower() for token in ("your_", "replace", "changeme", "example"))


def _local_candidates(roots: Iterable[Path]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    token = re.compile(r"(^|[^A-Z])(ES|NQ)([HMUZ]\d{1,2})?([^A-Z]|$)", re.IGNORECASE)
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if not path.is_file() or not token.search(path.name):
                continue
            candidates.append({
                "path": str(path.relative_to(ROOT)),
                "bytes": path.stat().st_size,
                "format": path.suffix.lower().lstrip("."),
                "admitted": False,
                "reason": "filename_match_only; schema/timestamps/contract identity not verified",
            })
    return candidates


def validate_futures_bars(frame: pd.DataFrame, ticker: str) -> Dict[str, Any]:
    """Validate contract-specific minute bars without filling or sorting data."""
    symbol = str(ticker or "").upper()
    errors: list[str] = []
    if not EXACT_CONTRACT.fullmatch(symbol):
        errors.append("exact_contract_ticker_required")
    if frame is None or frame.empty:
        errors.append("empty_data")
        return {"admitted": False, "errors": errors, "rows": 0}
    missing = [field for field in REQUIRED_FIELDS if field not in frame.columns]
    if missing:
        errors.append("missing_fields:" + ",".join(missing))
        return {"admitted": False, "errors": errors, "rows": len(frame)}

    timestamps = pd.to_datetime(frame["window_start"], unit="ns", utc=True, errors="coerce")
    if timestamps.isna().any():
        errors.append("invalid_utc_nanosecond_timestamp")
    if not timestamps.is_monotonic_increasing or timestamps.duplicated().any():
        errors.append("unordered_or_duplicate_timestamps")
    if set(frame["ticker"].astype(str).str.upper()) != {symbol}:
        errors.append("mixed_or_wrong_contract")
    numeric = frame[["open", "high", "low", "close", "volume"]].apply(pd.to_numeric, errors="coerce")
    if numeric.isna().any().any():
        errors.append("non_numeric_ohlcv")
    else:
        prices = numeric[["open", "high", "low", "close"]]
        if (prices <= 0).any().any() or (numeric["volume"] < 0).any():
            errors.append("nonpositive_price_or_negative_volume")
        if ((numeric.high < prices.max(axis=1)) | (numeric.low > prices.min(axis=1))).any():
            errors.append("invalid_ohlc_geometry")
        product = next(key for key in TICK_SIZE_BY_PRODUCT if symbol.startswith(key))
        tick_size = TICK_SIZE_BY_PRODUCT[product]
        ticks = (prices / tick_size).round()
        if ((prices / tick_size - ticks).abs() > 1e-8).any().any():
            errors.append("off_tick_price")
    if frame["session_end_date"].isna().any():
        errors.append("missing_session_end_date")
    return {
        "admitted": not errors,
        "errors": errors,
        "rows": len(frame),
        "ticker": symbol,
        "first_timestamp": timestamps.iloc[0].isoformat() if len(timestamps) and not timestamps.isna().iloc[0] else None,
        "last_timestamp": timestamps.iloc[-1].isoformat() if len(timestamps) and not timestamps.isna().iloc[-1] else None,
    }


def _probe_massive(product: str, api_key: str) -> Dict[str, Any]:
    ticker = quarterly_contract(product)
    response = requests.get(
        f"{MASSIVE_BASE_URL}/futures/v1/aggs/{ticker}",
        params={"resolution": "1min", "limit": 5, "sort": "window_start.desc", "apiKey": api_key},
        timeout=20,
    )
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    rows = payload.get("results") or []
    safe = {
        "ticker": ticker,
        "http_status": response.status_code,
        "rows": len(rows),
        "status": payload.get("status"),
        "error": str(payload.get("error") or payload.get("message") or "")[:160],
        "recent_minute_access": response.status_code == 200 and bool(rows),
        "historical_depth_verified": False,
    }
    if rows:
        safe["fields"] = sorted(rows[0])
        safe["latest_session_end_date"] = rows[0].get("session_end_date")
    return safe


def audit_futures_data(*, probe_provider: bool = False) -> Dict[str, Any]:
    """Inventory local data and authorized providers without fallback substitution."""
    massive_key = os.getenv("MASSIVE_API_KEY") or os.getenv("POLYGON_API_KEY") or ""
    local = _local_candidates((ROOT / "data", ROOT / "reports"))
    probes: Dict[str, Any] = {}
    if probe_provider and massive_key:
        for product in ("ES", "NQ"):
            try:
                probes[product] = _probe_massive(product, massive_key)
            except requests.RequestException as exc:
                probes[product] = {"recent_minute_access": False, "error": type(exc).__name__}
    admitted_local = [row for row in local if row["admitted"]]
    admission_path = ROOT / "reports" / "futures" / "futures_dataset_admission.json"
    admission = None
    if admission_path.exists():
        try:
            admission = __import__("json").loads(admission_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            admission = None
    historical_ready = bool(admission and admission.get("backtest_permitted")) or bool(admitted_local) or all(
        probes.get(product, {}).get("historical_depth_verified") for product in ("ES", "NQ")
    )
    return {
        "schema_version": "futures_data_audit_v1",
        "products": ["ES", "NQ"],
        "local_candidates": local,
        "admitted_local_datasets": admitted_local,
        "provider_configuration": {
            "massive_or_polygon": bool(massive_key),
            "databento": _configured("DATABENTO_API_KEY"),
            "ibkr": _configured("IBKR_TOKEN"),
            "tradovate": _configured("TRADOVATE_ACCESS_TOKEN"),
            "rithmic": _configured("RITHMIC_API_KEY"),
        },
        "provider_probes": probes,
        "dataset_admission": admission,
        "forbidden_substitutions": ["ES=F", "NQ=F", "SPY", "QQQ", "synthetic_prices"],
        "historical_backtest_ready": historical_ready,
        "decision": "DATA_NOT_ADMITTED" if not historical_ready else "DATA_ADMITTED",
        "requirements": [
            "contract-specific one-minute bars with UTC nanosecond timestamps",
            "session_end_date and exchange schedule/holiday coverage",
            "point-in-time contract definitions and a causal roll ledger",
            "documented completeness, duplicates, gaps, tick-grid, and checksum checks",
            "sufficient chronological history for development, validation, and untouched holdout",
        ],
    }
