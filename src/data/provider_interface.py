"""
DATAFILL1 — Unified data provider response interface.

Research-only. All providers return normalized envelopes; failures never crash pipelines.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


@dataclass
class ProviderResponse:
    success: bool
    source_name: str
    ticker: str
    data_category: str
    fetched_at: str
    as_of: Optional[str] = None
    stale_after: Optional[str] = None
    data: Dict[str, Any] = field(default_factory=dict)
    raw_path: Optional[str] = None
    error_type: Optional[str] = None
    error_message: Optional[str] = None
    rate_limited: bool = False
    key_missing: bool = False
    confidence_rank: int = 3

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def make_response(
    *,
    success: bool,
    source_name: str,
    ticker: str,
    data_category: str,
    data: Optional[Dict[str, Any]] = None,
    raw_path: Optional[str] = None,
    error_type: Optional[str] = None,
    error_message: Optional[str] = None,
    rate_limited: bool = False,
    key_missing: bool = False,
    confidence_rank: int = 3,
    as_of: Optional[str] = None,
    stale_after: Optional[str] = None,
) -> ProviderResponse:
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    msg = error_message
    if msg and any(s in msg.lower() for s in ("api_key", "sk-", "token=")):
        msg = "provider error (sanitized)"
    return ProviderResponse(
        success=success,
        source_name=source_name,
        ticker=ticker.upper().strip(),
        data_category=data_category,
        fetched_at=now,
        as_of=as_of or now,
        stale_after=stale_after,
        data=data or {},
        raw_path=raw_path,
        error_type=error_type,
        error_message=msg,
        rate_limited=rate_limited,
        key_missing=key_missing,
        confidence_rank=confidence_rank,
    )


class BaseDataProvider:
    """Optional base class for provider implementations."""

    source_name: str = "unknown"
    data_category: str = "general"
    confidence_rank: int = 3

    def health_check(self) -> ProviderResponse:
        return make_response(
            success=True,
            source_name=self.source_name,
            ticker="",
            data_category="health",
            data={"status": "ok"},
            confidence_rank=self.confidence_rank,
        )
