"""Measure how far back Massive serves MGC minute bars, without reading prices.

For each probe date, ask for at most one bar of the front outright and keep only
whether a bar came back and its timestamp. Prices are discarded in memory and never
written. The probe design is registered before the first request.

    .venv/bin/python scripts/gold/probe_mgc_coverage.py
"""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from dotenv import dotenv_values  # noqa: E402

from src.backtest.futures_acquisition import MassiveClient  # noqa: E402
from src.backtest.gold import registry_events as events  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/gold_mgc_v1/coverage_probe.json"
B = "https://api.massive.com/futures/v1"
# (probe date, front outright on that date). Wednesdays, away from holidays.
PROBES = [("2022-11-02", "MGCZ2"), ("2023-06-07", "MGCQ3"), ("2023-11-01", "MGCZ3"), ("2024-03-06", "MGCJ4"),
          ("2024-06-05", "MGCQ4"), ("2024-09-04", "MGCZ4"), ("2024-10-02", "MGCZ4"), ("2024-10-16", "MGCZ4"),
          ("2024-10-30", "MGCZ4"), ("2024-11-06", "MGCZ4"), ("2025-01-08", "MGCG5")]
DESIGN = {"instrument": "MGC", "purpose": "Measure earliest MGC 1m bar date served by the owner's Massive plan before fixing partition dates",
          "method": "One request per probe date, limit 1, front outright. Keep only bar existence and timestamp; prices discarded unread",
          "probes": PROBES, "prices_retained": False, "writes_bars": False}


def main() -> int:
    events.record("research_decision", "GOLD-MGC-COVERAGE-PROBE-v1", DESIGN, source="scripts/gold/probe_mgc_coverage.py")
    client = MassiveClient(dotenv_values(ROOT / ".env").get("MASSIVE_API_KEY"))
    results = []
    for day, ticker in PROBES:
        start = date.fromisoformat(day)
        try:
            payload = client.get(f"{B}/aggs/{ticker}", {"resolution": "1min", "window_start.gte": day,
                                                         "window_start.lt": (start + timedelta(days=1)).isoformat(),
                                                         "limit": 1, "sort": "window_start.asc"})
            rows = payload.get("results") or []
            first = rows[0].get("window_start") if rows else None
            results.append({"date": day, "ticker": ticker, "bar_served": bool(rows), "first_window_start_ns": first})
        except Exception as exc:  # the error text can hold the request URL, so keep only its class and status
            message = str(exc)
            status = message.split(" ")[0] if message[:3].isdigit() else type(exc).__name__
            results.append({"date": day, "ticker": ticker, "bar_served": False, "error": status})
        print(results[-1], flush=True)
    served = [r["date"] for r in results if r["bar_served"]]
    report = {"design": DESIGN, "results": results, "earliest_probe_served": min(served) if served else None,
              "latest_probe_not_served": max([r["date"] for r in results if not r["bar_served"]], default=None)}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: report[k] for k in ("earliest_probe_served", "latest_probe_not_served")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
