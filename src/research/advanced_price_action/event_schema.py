"""Minimal shared event contract for causal technical research."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Literal


Direction = Literal["BULLISH", "BEARISH", "NEUTRAL"]
AdmissionStatus = Literal["ADMITTED", "ADMITTED_WITH_EXCLUSIONS", "UNAVAILABLE"]


def _aware(value: datetime, field_name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")


@dataclass(frozen=True)
class ResearchEvent:
    """Only information available by ``available_at`` belongs in this record."""

    instrument: str
    contract: str
    exchange: str
    timezone: str
    session_definition: str
    timeframe: str
    data_source: str
    admission_status: AdmissionStatus
    family: str
    version: str
    parameters_sha256: str
    event_start: datetime
    formation_at: datetime
    available_at: datetime
    direction: Direction
    price_boundaries: dict[str, float | None]
    invalidation: dict[str, Any]
    required_history: dict[str, Any]
    feature_availability: dict[str, str]
    trend_state: str
    market_regime: str
    evidence: dict[str, Any]
    units: dict[str, str]
    quality_flags: tuple[str, ...] = field(default_factory=tuple)
    research_labels: tuple[str, ...] = field(default_factory=tuple)
    event_id: str = ""

    def __post_init__(self) -> None:
        for name in ("event_start", "formation_at", "available_at"):
            _aware(getattr(self, name), name)
        if self.event_start > self.formation_at or self.formation_at > self.available_at:
            raise ValueError("event timestamps must satisfy start <= formation <= availability")
        if len(self.parameters_sha256) != 64:
            raise ValueError("parameters_sha256 must be a SHA-256 digest")
        forbidden = {"future_return", "outcome", "mfe", "mae", "profitable"}
        if forbidden.intersection(self.evidence):
            raise ValueError("future outcome fields must not be stored in event evidence")
        if not self.event_id:
            identity = {
                "instrument": self.instrument,
                "contract": self.contract,
                "timeframe": self.timeframe,
                "family": self.family,
                "version": self.version,
                "formation_at": self.formation_at.isoformat(),
                "available_at": self.available_at.isoformat(),
                "direction": self.direction,
                "price_boundaries": self.price_boundaries,
                "evidence": self.evidence,
            }
            object.__setattr__(self, "event_id", hashlib.sha256(
                json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest())

    def to_dict(self) -> dict[str, Any]:
        row = asdict(self)
        for name in ("event_start", "formation_at", "available_at"):
            row[name] = getattr(self, name).isoformat()
        row["quality_flags"] = list(self.quality_flags)
        row["research_labels"] = list(self.research_labels)
        return row


@dataclass(frozen=True)
class OutcomeLabel:
    """Forward-looking labels stored separately from event-time features."""

    event_id: str
    label_version: str
    horizon_bars: int
    horizon_end: datetime
    signed_return_points: float
    signed_return_atr: float | None
    maximum_favorable_excursion_atr: float | None
    maximum_adverse_excursion_atr: float | None
    continuation_success: bool | None
    reversal_success: bool | None
    censored: bool

    def __post_init__(self) -> None:
        _aware(self.horizon_end, "horizon_end")
        if self.horizon_bars < 1:
            raise ValueError("horizon_bars must be positive")

    def to_dict(self) -> dict[str, Any]:
        row = asdict(self)
        row["horizon_end"] = self.horizon_end.isoformat()
        return row
