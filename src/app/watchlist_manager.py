"""Phase 9 — watchlist manager CLI backend."""

from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from src.research.ticker_data import load_universes_config, resolve_universe_tickers

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_UNIVERSES_PATH = ROOT / "configs" / "universes.yaml"
UNIVERSE_DATA = ROOT / "data" / "universes"

# Phase 9 canonical groups (maps to universes.yaml keys)
WATCHLIST_GROUPS = {
    "core_etfs": "core_etfs",
    "semiconductors": "semiconductor",
    "ai_infrastructure": "ai_infrastructure",
    "high_volatility": "high_volatility",
    "mega_cap_tech": "mega_cap_tech",
    "user_watchlist": "custom_watchlist",
}


def _config_path() -> Path:
    return Path(os.environ.get("THESIQ_UNIVERSES_CONFIG") or DEFAULT_UNIVERSES_PATH)


def _load_raw_config(path: Optional[Path] = None) -> Dict[str, Any]:
    p = path or _config_path()
    if not p.exists():
        return {"universes": {}}
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {"universes": {}}


def _save_config(cfg: Dict[str, Any], path: Optional[Path] = None) -> None:
    p = path or _config_path()
    p.write_text(yaml.safe_dump(cfg, sort_keys=False, default_flow_style=False), encoding="utf-8")


def _resolve_group(group: str) -> str:
    g = group.lower().strip()
    return WATCHLIST_GROUPS.get(g, g)


def watchlist_list(*, groups: bool = False) -> Dict[str, Any]:
    cfg = _load_raw_config()
    universes = cfg.get("universes") or {}
    if groups:
        rows = []
        for alias, key in WATCHLIST_GROUPS.items():
            tickers = resolve_universe_tickers(key)
            rows.append({"group": alias, "universe_key": key, "tickers": tickers, "count": len(tickers)})
        return {"groups": rows, "research_only": True}
    all_tickers = sorted({t for key in universes for t in resolve_universe_tickers(key)})
    return {"tickers": all_tickers, "count": len(all_tickers), "research_only": True}


def watchlist_add(ticker: str, *, group: str = "user_watchlist", config_path: Optional[Path] = None) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    key = _resolve_group(group)
    cfg = _load_raw_config(config_path)
    universes = cfg.setdefault("universes", {})
    entry = universes.setdefault(key, {"label": key, "tickers": []})
    tickers = [str(t).upper() for t in (entry.get("tickers") or [])]
    if sym not in tickers:
        tickers.append(sym)
    entry["tickers"] = tickers
    _save_config(cfg, config_path)
    return {"action": "add", "ticker": sym, "group": group, "universe_key": key, "tickers": tickers}


def watchlist_remove(ticker: str, *, group: str = "user_watchlist", config_path: Optional[Path] = None) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    key = _resolve_group(group)
    cfg = _load_raw_config(config_path)
    entry = (cfg.get("universes") or {}).get(key) or {}
    tickers = [str(t).upper() for t in (entry.get("tickers") or []) if str(t).upper() != sym]
    if key in cfg.get("universes", {}):
        cfg["universes"][key]["tickers"] = tickers
        _save_config(cfg, config_path)
    return {"action": "remove", "ticker": sym, "group": group, "universe_key": key, "tickers": tickers}


def watchlist_scan(*, group: str, safe: bool = True) -> Dict[str, Any]:
    from src.research.universe_manager import universe_scan

    key = _resolve_group(group)
    return universe_scan(key, safe=safe)


def watchlist_health() -> Dict[str, Any]:
    cfg = _load_raw_config()
    universes = cfg.get("universes") or {}
    empty = [k for k, v in universes.items() if not (v.get("tickers") or [])]
    return {
        "universe_count": len(universes),
        "empty_universes": empty,
        "config_path": str(_config_path()),
        "research_only": True,
    }
