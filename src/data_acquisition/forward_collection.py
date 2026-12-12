"""Explicit forward-collection authorization. It is separate from research-access permission.

`protected.assert_permitted` refuses everything from 2026-07-01 onward, and this module leaves that rule alone.
Forward collection is a different act. It stores new sessions for a frozen, pre-registered forward evaluation (the
MGC forecast journal), and it needs its own owner authorization, recorded in the canonical registry as a
`forward_collection_authorization` event. The gate:

- refuses outright any range touching a sealed holdout, or any date before the authorization's first forward session;
- refuses the 2026-H2 window unless a current, unrevoked authorization covers this instrument, source and range;
- refuses future dates.

A collection authorization never grants research access. Forward observations may not be used to optimise,
discover or select strategies. `assert_research_access` refuses unless a separate `forward_research_access_grant`
exists, and no such grant has been recorded.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from typing import Any

from src.data_acquisition import protected
from src.research import experiment_registry as registry

AUTH_EVENT = "forward_collection_authorization"
REVOKE_EVENT = "forward_collection_revocation"
RESEARCH_GRANT_EVENT = "forward_research_access_grant"
RESEARCH_USE = ("NOT_GRANTED: collection authorization only. Forward observations may not be used to optimise, discover, "
                "select or unseal strategies. Permitted use: the frozen, pre-registered forward evaluation named in scope")


class ForwardCollectionRefused(PermissionError):
    """No authorization covers this forward collection, or it overlaps a sealed window. Nothing was fetched."""


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _rows(event_type: str, rows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    return [r for r in (registry.read_registry() if rows is None else rows) if r.get("event_type") == event_type]


def _sealed(instrument: str) -> list[tuple[date, date, str]]:
    """Windows that no authorization can open: every protected window except the blanket 2026-H2 rule."""
    return [w for w in protected.FAMILIES[protected.family(instrument)] if w != protected.H2_2026]


def record_authorization(*, name: str, instrument: str, source: str, first_session: str, scope: str,
                         owner_statement: str, authorized_on: str) -> dict[str, Any]:
    """Append one owner authorization. It is idempotent by name, and a changed payload needs a new name."""
    start = date.fromisoformat(first_session)
    for a, b, why in _sealed(instrument):
        if start <= b:
            raise ForwardCollectionRefused(f"first forward session {start} is not after sealed window {a}..{b} ({why})")
    payload = {"instrument": instrument.upper(), "source": source, "partition": "forward", "first_session": first_session,
               "scope": scope, "research_use": RESEARCH_USE, "owner_statement": owner_statement,
               "authorized_on": authorized_on, "protected_rule_unchanged": "protected.assert_permitted still refuses 2026-07-01 onward"}
    existing = [r for r in _rows(AUTH_EVENT) if r.get("name") == name]
    if existing:
        if existing[0]["payload_sha256"] != _hash(payload):
            raise RuntimeError(f"{name} already recorded with different content; use a new versioned name")
        return existing[0]
    registry.append_event({"event_id": _hash({"event": AUTH_EVENT, "name": name}), "event_type": AUTH_EVENT, "name": name,
                           "instrument": payload["instrument"], "recorded_at": datetime.now(timezone.utc).isoformat(),
                           "payload": payload, "payload_sha256": _hash(payload),
                           "source": "src/data_acquisition/forward_collection.py", "broker_execution_enabled": False})
    return [r for r in _rows(AUTH_EVENT) if r.get("name") == name][0]


def assert_collection_authorized(instrument: str, source: str, start: date, end: date, *, today: date | None = None,
                                 rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Return the authorization that covers this request, or raise before any byte is fetched."""
    today = today or datetime.now(timezone.utc).date()
    instrument = instrument.upper()
    if end < start:
        raise ValueError("end before start")
    if end > today:
        raise ForwardCollectionRefused(f"{end} is in the future")
    for a, b, why in _sealed(instrument):
        if start <= b and end >= a:
            raise ForwardCollectionRefused(f"{instrument} {start}..{end} overlaps sealed window {a}..{b} ({why}); no authorization opens it")
    rows = registry.read_registry() if rows is None else rows
    revoked = {r["payload"].get("authorization") for r in _rows(REVOKE_EVENT, rows)}
    for auth in _rows(AUTH_EVENT, rows):
        p = auth["payload"]
        if (auth["name"] not in revoked and p["instrument"] == instrument and p["source"] == source
                and p["partition"] == "forward" and start >= date.fromisoformat(p["first_session"])
                and auth["payload_sha256"] == _hash(p)):
            return auth
    raise ForwardCollectionRefused(f"no forward-collection authorization covers {instrument} from {source}, {start}..{end}")


def assert_research_access(instrument: str, rows: list[dict[str, Any]] | None = None) -> None:
    """Research (discovery, optimisation, selection) on forward observations needs its own grant. None is recorded."""
    if not [r for r in _rows(RESEARCH_GRANT_EVENT, rows) if r["payload"].get("instrument") == instrument.upper()]:
        raise ForwardCollectionRefused(f"forward {instrument} observations are not authorized for research use; {RESEARCH_USE}")


# ---- the four access levels, kept separate ------------------------------------------------------------------------
VALIDATION_GRANT_EVENT = "validation_access_grant"
ACCESS_LEVELS = ("collection", "research", "validation", "sealed")


def assert_access(level: str, instrument: str, start: date, end: date, *, today: date | None = None,
                  rows: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """One entry point that keeps the four kinds of access apart. None of them implies another.

    - collection: store new forward sessions (forward-collection authorization). It grants no reading for research.
    - research: development data only. Every protected window is refused (`protected.assert_permitted`), and forward
      data needs a separate `forward_research_access_grant`, which has never been recorded.
    - validation: needs a `validation_access_grant` for this instrument that covers the whole window. Consumed windows
      are never re-granted; that is the owner's record to keep.
    - sealed: always refused.
    """
    if level not in ACCESS_LEVELS:
        raise ValueError(f"unknown access level {level!r}; expected one of {ACCESS_LEVELS}")
    if level == "sealed":
        raise ForwardCollectionRefused("sealed holdouts are never opened by any route")
    if level == "collection":
        return assert_collection_authorized(instrument, "massive", start, end, today=today, rows=rows)
    if level == "research":
        if start >= protected.H2_2026[0] or end >= protected.H2_2026[0]:
            assert_research_access(instrument, rows)
        protected.assert_permitted(instrument, start, end)
        return None
    for a, b, why in _sealed(instrument):
        if start <= b and end >= a:
            raise ForwardCollectionRefused(f"validation window overlaps sealed {a}..{b} ({why})")
    for g in _rows(VALIDATION_GRANT_EVENT, rows):
        p = g.get("payload", {})
        if (p.get("instrument") == instrument.upper() and date.fromisoformat(p["start"]) <= start
                and end <= date.fromisoformat(p["end"])):
            return g
    raise ForwardCollectionRefused(f"no validation_access_grant covers {instrument} {start}..{end}")
