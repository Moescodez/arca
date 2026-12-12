"""Append-only gold research decisions and dataset acquisitions to the shared registry.

Uses the registry's own checksum chain (``append_event``). Existing rows are never
read for edit, rewritten or removed.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from src.research import experiment_registry as registry

EVENT_TYPES = {"research_decision", "dataset_acquisition_registration", "dataset_acquisition_receipt",
               "dataset_admission"}


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def find(event_type: str, name: str) -> list[dict[str, Any]]:
    return [row for row in registry.read_registry() if row.get("event_type") == event_type and row.get("name") == name]


def record(event_type: str, name: str, payload: dict[str, Any], *, source: str) -> dict[str, Any]:
    """Append one event. Idempotent on (type, name, payload). A changed payload under the
    same name is refused: changes need a new versioned name."""
    if event_type not in EVENT_TYPES:
        raise ValueError(f"unknown gold event type {event_type}")
    payload_sha = digest(payload)
    existing = find(event_type, name)
    if existing:
        if existing[0]["payload_sha256"] != payload_sha:
            raise RuntimeError(f"{name} is already registered with different content; use a new version")
        return existing[0]
    event = {"event_id": digest({"event": event_type, "name": name, "payload_sha256": payload_sha}),
             "event_type": event_type, "name": name, "instrument": payload.get("instrument", "MGC"),
             "recorded_at": datetime.now(timezone.utc).isoformat(), "payload": payload,
             "payload_sha256": payload_sha, "source": source, "broker_execution_enabled": False}
    registry.append_event(event)
    return find(event_type, name)[0]


def require(event_type: str, name: str) -> dict[str, Any]:
    rows = find(event_type, name)
    if len(rows) != 1:
        raise RuntimeError(f"{event_type} {name} must be registered first")
    return rows[0]
