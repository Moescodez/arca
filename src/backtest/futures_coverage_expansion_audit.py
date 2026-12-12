"""Bounded, no-purchase Massive coverage probes for additional ES/NQ history."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from src.backtest.futures_acquisition import MassiveClient, ROOT
from src.backtest.futures_data_audit import MASSIVE_BASE_URL


REPORT_ROOT = ROOT / "reports" / "futures"


def _stamp(row: dict[str, Any]) -> str | None:
    value = row.get("window_start")
    if value is None:
        return None
    return datetime.fromtimestamp(int(value) / 1_000_000_000, tz=timezone.utc).isoformat()


def run_coverage_expansion_audit() -> dict[str, Any]:
    load_dotenv(ROOT / ".env")
    key = os.getenv("MASSIVE_API_KEY") or os.getenv("POLYGON_API_KEY")
    client = MassiveClient(str(key or ""), min_interval_seconds=13.0)
    probes = []
    for ticker in ("ESZ4", "NQZ4", "ESH5", "NQH5"):
        rows = {}
        for sort in ("window_start.asc", "window_start.desc"):
            payload = client.get(f"{MASSIVE_BASE_URL}/futures/v1/aggs/{ticker}", params={
                "resolution": "1min", "window_start.gte": "2024-10-01",
                "window_start.lt": "2025-03-17", "limit": 1, "sort": sort,
            })
            result = payload.get("results") or []
            rows[sort] = _stamp(result[0]) if result else None
        probes.append({"kind": "bars", "ticker": ticker, "requested_start": "2024-10-01",
                       "requested_end_exclusive": "2025-03-17", "first": rows["window_start.asc"],
                       "last": rows["window_start.desc"], "available": bool(rows["window_start.asc"])})
    schedules = []
    for product in ("ES", "NQ"):
        payload = client.get(f"{MASSIVE_BASE_URL}/futures/v1/schedules", params={
            "product_code": product, "session_end_date.gte": "2024-10-01",
            "session_end_date.lt": "2025-03-17", "limit": 1000,
        })
        rows = payload.get("results") or []
        dates = sorted({str(row.get("session_end_date")) for row in rows if row.get("session_end_date")})
        schedules.append({"kind": "schedule", "product": product,
                          "requested_start": "2024-10-01", "requested_end_exclusive": "2025-03-17",
                          "available": bool(dates), "event_count": len(rows),
                          "session_date_count": len(dates),
                          "first_session_end_date": dates[0] if dates else None,
                          "last_session_end_date": dates[-1] if dates else None})
    bars_available = all(row["available"] for row in probes)
    schedules_available = all(row["available"] for row in schedules)
    payload = {
        "schema_version": "futures_coverage_expansion_audit_v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "provider": "Massive futures REST API",
        "bounded_requests": 10,
        "estimated_incremental_cost_usd": 0,
        "cost_basis": "existing credential; no purchase, upgrade, or metered endpoint invoked",
        "bar_probes": probes, "schedule_probes": schedules,
        "additional_candidate_history_detected": bars_available and schedules_available,
        "additional_admissible_history_available": False,
        "admission_note": "Earlier bars cannot extend the admitted dataset unless exchange-session boundaries are also available and pass the existing admission checks.",
        "broker_execution_enabled": False,
    }
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    output = REPORT_ROOT / "futures_coverage_expansion_audit.json"
    output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    payload["report_path"] = str(output.relative_to(ROOT))
    return payload


if __name__ == "__main__":
    print(json.dumps(run_coverage_expansion_audit(), indent=2))
