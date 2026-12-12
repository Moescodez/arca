"""Journal integration for trading intelligence scans."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from .models import TradingIntelligenceScanRow

ROOT = Path(__file__).resolve().parents[3]
JOURNAL_PATH = ROOT / "data" / "journal" / "trading_intelligence_scan.jsonl"


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _to_serializable(row: TradingIntelligenceScanRow) -> Dict[str, Any]:
    return {
        "ticker": row.ticker,
        "timestamp": row.timestamp,
        "trend_score": row.trend.trend_score,
        "is_stage_2": row.trend.is_stage_2,
        "relative_strength_score": row.relative_strength.relative_strength_score,
        "relative_strength_rank": row.relative_strength.rank,
        "relative_strength_percentile": row.relative_strength.percentile,
        "volume_score": row.volume.volume_score,
        "breakout_volume_confirmed": row.volume.breakout_volume_confirmed,
        "accumulation_days": row.volume.accumulation_days,
        "distribution_days": row.volume.distribution_days,
        "risk_score": row.risk.risk_score,
        "rr_ratio": row.risk.rr_ratio,
        "approved": row.approved,
        "rejection_reasons": row.rejection_reasons,
        "final_score": row.grade.final_score,
        "final_grade": row.grade.final_grade,
        "failed_conditions": row.grade.failed_conditions,
        "next_action": row.grade.next_action,
        "notes": row.notes,
        "research_only": True,
    }


def load_latest_scan_by_ticker() -> Dict[str, Dict[str, Any]]:
    """Most recent journal row per ticker (empty when journal missing)."""
    if not JOURNAL_PATH.exists():
        return {}
    latest: Dict[str, Dict[str, Any]] = {}
    for line in JOURNAL_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        sym = str(row.get("ticker") or "").upper()
        if sym:
            latest[sym] = row
    return latest


def append_scan_rows(rows: List[TradingIntelligenceScanRow], *, notes: str = "") -> str:
    JOURNAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    with JOURNAL_PATH.open("a", encoding="utf-8") as fh:
        for row in rows:
            payload = _to_serializable(row)
            if notes:
                payload["notes"] = notes
            payload["logged_at"] = _utc_now()
            fh.write(json.dumps(payload, default=str) + "\n")
    return str(JOURNAL_PATH)
