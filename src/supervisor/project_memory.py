"""SUPERVISOR1 — persistent roadmap, decision log, action queue, upgrade watchlist."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from configs.supervisor import (
    ACTION_QUEUE_PATH,
    DECISION_LOG_PATH,
    LATER_PHASES,
    PAUSED_PHASES,
    ROADMAP_PATH,
    SUPERVISOR_DATA_DIR,
    UPGRADE_WATCHLIST_PATH,
)


def _ensure_dir() -> None:
    SUPERVISOR_DATA_DIR.mkdir(parents=True, exist_ok=True)


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json(path: Path, payload: Any) -> None:
    _ensure_dir()
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")


def load_roadmap() -> Dict[str, Any]:
    default = {
        "current_phase": "SUPERVISOR1",
        "completed_phases": list({"CHART-WATCHER1-MVP", "EARNINGS-INTELLIGENCE"}),
        "paused_phases": list(PAUSED_PHASES),
        "later_phases": list(LATER_PHASES),
        "blocked_phases": list({"BROKER-EXECUTION", "LIVE-TRADING-AUTOMATION"}),
        "notes": "Stabilize dashboard workflows before expanding pattern recognition.",
    }
    data = _read_json(ROADMAP_PATH, default)
    if isinstance(data, dict):
        return data
    return default


def save_roadmap(payload: Dict[str, Any]) -> Path:
    _write_json(ROADMAP_PATH, payload)
    return ROADMAP_PATH


def load_action_queue() -> Dict[str, Any]:
    return _read_json(
        ACTION_QUEUE_PATH,
        {"generated_at": None, "items": []},
    )


def save_action_queue(items: List[Dict[str, Any]]) -> Path:
    payload = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "items": items,
    }
    _write_json(ACTION_QUEUE_PATH, payload)
    return ACTION_QUEUE_PATH


def append_decision_log(entry: Dict[str, Any]) -> None:
    _ensure_dir()
    row = {
        **entry,
        "timestamp": entry.get("timestamp")
        or datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }
    with DECISION_LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, default=str) + "\n")


def load_decision_log(limit: int = 50, *, include_test_rows: bool = False) -> List[Dict[str, Any]]:
    """Newest-first decision log. Rows written by tests (configs/test_contamination_exclusions.json) are skipped
    unless include_test_rows=True; they stay in the file as evidence."""
    from src.supervisor.test_contamination import excluded_row_hashes, row_sha256

    if not DECISION_LOG_PATH.exists():
        return []
    skip = frozenset() if include_test_rows else excluded_row_hashes()
    rows: List[Dict[str, Any]] = []
    for raw in DECISION_LOG_PATH.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or (skip and row_sha256(raw) in skip):
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return list(reversed(rows[-limit:]))


def load_upgrade_watchlist() -> List[Dict[str, Any]]:
    data = _read_json(UPGRADE_WATCHLIST_PATH, {"items": []})
    if isinstance(data, dict):
        return data.get("items") or []
    if isinstance(data, list):
        return data
    return []


def save_upgrade_watchlist(items: List[Dict[str, Any]]) -> Path:
    _write_json(
        UPGRADE_WATCHLIST_PATH,
        {
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "items": items,
        },
    )
    return UPGRADE_WATCHLIST_PATH


def upsert_watchlist_item(item: Dict[str, Any]) -> None:
    items = load_upgrade_watchlist()
    key = str(item.get("title") or item.get("category") or "")
    filtered = [i for i in items if str(i.get("title") or i.get("category") or "") != key]
    filtered.insert(0, item)
    save_upgrade_watchlist(filtered[:40])
