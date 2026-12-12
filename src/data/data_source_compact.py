"""Compact console line for data source provenance."""

from __future__ import annotations

from typing import Any, Dict


def format_data_source_compact_line(record: Dict[str, Any]) -> str:
    ohlcv = record.get("ohlcv_source") or "unknown"
    quote = record.get("source_agreement_status") or record.get("price_source") or "unknown"
    conf = record.get("source_confidence_label") or record.get("research_board_data_confidence") or "Insufficient"
    cache = "cache" if record.get("cache_used") else "live"
    return f"      Data: OHLCV {ohlcv} ({cache}) | Quote {quote} | Source confidence {conf}"
