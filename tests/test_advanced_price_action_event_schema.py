from __future__ import annotations

from datetime import datetime, timezone

import pytest

from src.research.advanced_price_action.event_schema import ResearchEvent


def _event(**overrides):
    base = dict(
        instrument="M2K", contract="M2KH5", exchange="XCME",
        timezone="America/New_York", session_definition="RTH 09:30-16:00 ET",
        timeframe="1m", data_source="fixture", admission_status="ADMITTED",
        family="TEST", version="v1", parameters_sha256="0" * 64,
        event_start=datetime(2025, 1, 2, 14, 30, tzinfo=timezone.utc),
        formation_at=datetime(2025, 1, 2, 14, 31, tzinfo=timezone.utc),
        available_at=datetime(2025, 1, 2, 14, 31, tzinfo=timezone.utc),
        direction="BULLISH", price_boundaries={}, invalidation={},
        required_history={}, feature_availability={}, trend_state="NEUTRAL",
        market_regime="UNKNOWN", evidence={}, units={},
    )
    base.update(overrides)
    return ResearchEvent(**base)


def test_event_schema_rejects_future_outcomes_and_naive_timestamps() -> None:
    with pytest.raises(ValueError, match="future outcome"):
        _event(evidence={"future_return": 1.0})
    with pytest.raises(ValueError, match="timezone-aware"):
        _event(available_at=datetime(2025, 1, 2, 14, 31))


def test_event_id_is_deterministic() -> None:
    assert _event().event_id == _event().event_id
