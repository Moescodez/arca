"""Shared watchlist loading helpers for V3 intelligence commands."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]


def _outputs_dir() -> Path:
    return ROOT / "outputs"


def list_watchlist_paths(limit: int = 20) -> List[Path]:
    base = _outputs_dir()
    if not base.exists():
        return []
    return sorted(
        base.glob("opportunity_watchlist_*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]


def load_watchlist_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def records_from_watchlist_data(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    records = data.get("watchlist") or []
    if records:
        return list(records)
    flat: List[Dict[str, Any]] = []
    for rows in (data.get("watchlist_by_group") or {}).values():
        flat.extend(rows or [])
    return flat


def latest_watchlist_path() -> Optional[Path]:
    paths = list_watchlist_paths(limit=1)
    return paths[0] if paths else None


def latest_watchlist_for_universe(universe_key: str) -> Optional[Path]:
    key = universe_key.lower().strip()
    for path in list_watchlist_paths():
        try:
            data = load_watchlist_json(path)
        except Exception:
            continue
        if str(data.get("universe") or "").lower() == key:
            return path
    latest = latest_watchlist_path()
    if not latest:
        return None
    data = load_watchlist_json(latest)
    recs = records_from_watchlist_data(data)
    if any(str(r.get("universe") or "").lower() == key for r in recs):
        return latest
    return None


def load_universe_records(universe_key: str) -> tuple[List[Dict[str, Any]], Optional[str]]:
    path = latest_watchlist_for_universe(universe_key)
    if not path:
        return [], None
    data = load_watchlist_json(path)
    recs = records_from_watchlist_data(data)
    key = universe_key.lower()
    filtered = [r for r in recs if str(r.get("universe") or data.get("universe") or "").lower() == key]
    if filtered:
        return filtered, str(path)
    if str(data.get("universe") or "").lower() == key:
        return recs, str(path)
    return recs, str(path)
