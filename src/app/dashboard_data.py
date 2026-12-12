"""
Phase V3F — Dashboard-ready JSON data layer (no UI).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]


def _latest_file(directory: Path, pattern: str) -> Optional[Path]:
    if not directory.exists():
        return None
    files = sorted(directory.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def build_dashboard_payload() -> Dict[str, Any]:
    from src.app.watchlist_loader import latest_watchlist_path, load_watchlist_json, records_from_watchlist_data
    from src.integrations.notion_sync_status import build_notion_status

    reports = ROOT / "reports"
    outputs = ROOT / "outputs"

    wl_path = latest_watchlist_path()
    records: List[Dict] = []
    universe = None
    if wl_path:
        data = load_watchlist_json(wl_path)
        records = records_from_watchlist_data(data)
        universe = data.get("universe")

    rb_csv = _latest_file(reports, "research_board_export_*.csv")
    rb_json = _latest_file(reports, "research_board_full_*.json")
    health = _latest_file(reports, "system_health_*.json")
    research_session = _latest_file(reports, "research_session_*.json")
    v2_report = _latest_file(reports, "v2_upgrade_report_*.json")
    v3_report = _latest_file(reports, "v3_intelligence_report_*.json")

    pltr_summary = None
    if wl_path:
        try:
            data = load_watchlist_json(wl_path)
            pltr_summary = data.get("pltr_driver_summary")
        except Exception:
            pass

    health_status = None
    if health:
        try:
            health_status = json.loads(health.read_text(encoding="utf-8")).get("overall_status")
        except Exception:
            pass

    tier_counts: Dict[str, int] = {}
    for r in records:
        tier = r.get("opportunity_tier") or "unknown"
        tier_counts[tier] = tier_counts.get(tier, 0) + 1

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "schema_version": "1.0",
        "system_status": {
            "health": health_status,
            "health_report": str(health) if health else None,
        },
        "latest_watchlist": {
            "path": str(wl_path) if wl_path else None,
            "universe": universe,
            "record_count": len(records),
            "tier_counts": tier_counts,
        },
        "research_board": {
            "csv": str(rb_csv) if rb_csv else None,
            "json": str(rb_json) if rb_json else None,
        },
        "universe_summary": {
            "universe": universe,
            "top_tickers": [r.get("ticker") for r in records[:12]],
        },
        "pltr_driver_summary": pltr_summary,
        "notion_status": build_notion_status(),
        "generated_reports": {
            "research_session": str(research_session) if research_session else None,
            "v2_report": str(v2_report) if v2_report else None,
            "v3_report": str(v3_report) if v3_report else None,
        },
    }


def write_dashboard_data() -> str:
    payload = build_dashboard_payload()
    reports = ROOT / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    path = reports / "dashboard_latest.json"
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return str(path)
