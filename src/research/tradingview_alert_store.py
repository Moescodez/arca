"""Persist TradingView webhook alerts as external observations (no scraping)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from configs.chart_watcher import TRADINGVIEW_ALERTS_PATH


def store_tradingview_alert(payload: Dict[str, Any], *, raw: Optional[str] = None) -> Dict[str, Any]:
    TRADINGVIEW_ALERTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "received_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source": "tradingview_webhook",
        "payload": payload,
        "raw_preview": (raw or "")[:500],
        "ticker": _extract_ticker(payload),
        "alert_type": _extract_alert_type(payload),
        "validated": False,
    }
    with TRADINGVIEW_ALERTS_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, default=str) + "\n")
    return entry


def load_recent_tradingview_alerts(ticker: Optional[str] = None, *, limit: int = 20) -> List[Dict[str, Any]]:
    if not TRADINGVIEW_ALERTS_PATH.exists():
        return []
    rows: List[Dict[str, Any]] = []
    for line in TRADINGVIEW_ALERTS_PATH.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    if ticker:
        sym = ticker.upper()
        rows = [r for r in rows if str(r.get("ticker") or "").upper() == sym]
    return list(reversed(rows[-limit:]))


def _extract_ticker(payload: Dict[str, Any]) -> Optional[str]:
    for key in ("ticker", "symbol", "sym"):
        val = payload.get(key)
        if val:
            return str(val).upper().replace("NASDAQ:", "").replace("NYSE:", "").split(":")[-1][:8]
    text = str(payload.get("message") or payload.get("text") or "")
    for token in text.replace(",", " ").split():
        if token.isalpha() and 1 < len(token) <= 5:
            return token.upper()
    return None


def _extract_alert_type(payload: Dict[str, Any]) -> str:
    for key in ("alert_type", "condition", "strategy", "event"):
        if payload.get(key):
            return str(payload[key]).lower().replace(" ", "_")
    msg = str(payload.get("message") or payload.get("text") or "").lower()
    if "vwap" in msg:
        return "vwap_alert"
    if "wedge" in msg:
        return "wedge_alert"
    if "rsi" in msg:
        return "rsi_alert"
    return "generic_alert"
