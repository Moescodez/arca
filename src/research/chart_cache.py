"""Phase 10 — per-timeframe chart artifact cache under company dir."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.ticker_data import company_dir
from src.research.timeframes import SUPPORTED_TIMEFRAMES, normalize_timeframe


def chart_artifact_path(ticker: str, timeframe: str) -> Path:
    sym = ticker.upper().strip()
    tf = normalize_timeframe(timeframe)
    return company_dir(sym) / "charts" / f"{tf}.json"


def technicals_by_timeframe_path(ticker: str) -> Path:
    return company_dir(ticker.upper()) / "technicals_by_timeframe.json"


def patterns_by_timeframe_path(ticker: str) -> Path:
    return company_dir(ticker.upper()) / "patterns_by_timeframe.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def save_chart_artifact(ticker: str, timeframe: str, payload: Dict[str, Any]) -> Path:
    path = chart_artifact_path(ticker, timeframe)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload.setdefault("saved_at", _now_iso())
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def load_chart_artifact(ticker: str, timeframe: str) -> Optional[Dict[str, Any]]:
    path = chart_artifact_path(ticker, timeframe)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def save_technicals_by_timeframe(ticker: str, payload: Dict[str, Any]) -> Path:
    path = technicals_by_timeframe_path(ticker)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload.setdefault("updated_at", _now_iso())
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def load_technicals_by_timeframe(ticker: str) -> Optional[Dict[str, Any]]:
    path = technicals_by_timeframe_path(ticker)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def save_patterns_by_timeframe(ticker: str, payload: Dict[str, Any]) -> Path:
    path = patterns_by_timeframe_path(ticker)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload.setdefault("updated_at", _now_iso())
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def load_patterns_by_timeframe(ticker: str) -> Optional[Dict[str, Any]]:
    path = patterns_by_timeframe_path(ticker)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def chart_status_summary(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    rows: List[Dict[str, Any]] = []
    for tf in SUPPORTED_TIMEFRAMES:
        art = load_chart_artifact(sym, tf)
        if art:
            rows.append(
                {
                    "timeframe": tf,
                    "status": art.get("status", "unknown"),
                    "bars": art.get("bars"),
                    "provider": art.get("provider"),
                    "artifact_path": str(chart_artifact_path(sym, tf)),
                    "freshness": art.get("freshness"),
                }
            )
        else:
            rows.append(
                {
                    "timeframe": tf,
                    "status": "missing",
                    "bars": 0,
                    "provider": None,
                    "artifact_path": str(chart_artifact_path(sym, tf)),
                    "freshness": None,
                }
            )
    loaded = [r for r in rows if r["status"] not in ("missing", "TIMEFRAME_UNSUPPORTED")]
    return {
        "ticker": sym,
        "timeframes_loaded": len(loaded),
        "timeframes_total": len(SUPPORTED_TIMEFRAMES),
        "timeframes": rows,
        "research_only": True,
    }
