"""Preflight, registration, and evidence outputs for the ORB15 equity batch."""

from __future__ import annotations

import argparse
import csv
import gzip
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from src.backtest.equity_orb15_data import MANIFESTS, RAW_DAILY, all_sessions, build_u0_dataset
from src.backtest.equity_orb15_spec import OUT, canonical_hash, load_source_spec, write_frozen_inputs
from src.research.experiment_registry import read_registry, register_experiment


REGISTERED_AT = "2026-10-25T18:30:00-04:00"
SOURCE = "reports/equity_orb15/frozen_experiment_manifest.json"


def _sha256(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def register_stage_one(manifest: dict[str, Any]) -> dict[str, int]:
    added = 0
    for config in manifest["configuration_manifest"]:
        parameters = {**config, "plan_sha256": manifest["resolved_manifest_sha256"],
                      "declared_family_attempts": 120, "cost_scenarios_are_sensitivities": True}
        added += register_experiment(
            hypothesis="Bounded 15-minute opening-range equity research configuration; no profitability claim",
            strategy_id=config["id"], spec_sha256=manifest["source_sha256"], parameters=parameters,
            instrument="point-in-time NYSE/Nasdaq operating-company common-equity universe",
            timeframe="1min execution; " + ("resting trigger" if config["signal_minutes"] is None else f"{config['signal_minutes']}min signal"),
            partition="development_only_2025-03-17_2026-01-02; validation_and_holdout_sealed",
            status="PREREGISTERED_EXPLORATORY", timestamp=REGISTERED_AT,
            outcome=None, source=SOURCE,
        )
    registrations = [row for row in read_registry()
                     if row.get("event_type") == "experiment_registration"
                     and row.get("parameters", {}).get("plan_sha256") == manifest["resolved_manifest_sha256"]]
    return {"newly_added": added, "registered_stage_1": len(registrations)}


def partial_data_manifest() -> dict[str, Any]:
    expected = all_sessions()
    raw = sorted(RAW_DAILY.glob("*.json.gz"))
    present = {path.name.removesuffix(".json.gz") for path in raw}
    total_rows = invalid_geometry = duplicate_tickers = 0
    empty_sessions: list[str] = []
    provider_status_errors: list[str] = []
    for path in raw:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            payload = json.load(handle)
        session_date = path.name.removesuffix(".json.gz")
        if payload.get("status") not in {"OK", "DELAYED"}:
            provider_status_errors.append(session_date)
        rows = payload.get("results") or []
        if not rows:
            empty_sessions.append(session_date)
        total_rows += len(rows)
        tickers = [str(row.get("T") or "") for row in rows]
        duplicate_tickers += len(tickers) - len(set(tickers))
        for row in rows:
            try:
                op, high, low, close = (float(row[key]) for key in ("o", "h", "l", "c"))
                volume = float(row["v"])
                if min(op, high, low, close) <= 0 or volume < 0 or high < max(op, low, close) or low > min(op, high, close):
                    invalid_geometry += 1
            except (KeyError, TypeError, ValueError):
                invalid_geometry += 1
    return {
        "schema_version": "equity_orb15_partial_data_manifest_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "provider": "Massive REST API",
        "incremental_cost_usd": 0,
        "expected_daily_sessions": len(expected),
        "downloaded_daily_sessions": len(raw),
        "downloaded_dates": sorted(present),
        "missing_daily_dates": [value for value in expected if value not in present],
        "partial_quality": {
            "rows": total_rows, "empty_sessions": empty_sessions,
            "provider_status_errors": provider_status_errors,
            "duplicate_ticker_rows": duplicate_tickers,
            "invalid_ohlcv_geometry_rows": invalid_geometry,
        },
        "raw_sha256": {str(path): _sha256(path) for path in raw},
        "full_market_minute_flat_file_access": "BLOCKED_MISSING_S3_ACCESS_AND_SECRET_KEYS",
        "point_in_time_market_cap": "UNAVAILABLE",
        "historical_short_locate_and_borrow_cost": "UNAVAILABLE",
        "admission_status": "REJECTED_INCOMPLETE_DATASET",
        "reason": "Daily source coverage is partial and no complete full-market minute/universe dataset exists.",
    }


def _blocker(config: dict[str, Any], data: dict[str, Any]) -> tuple[str, str]:
    if config["universe"] == "U2_BALANCED_MOVERS":
        return "BLOCKED_DATA_DEPENDENCY", (
            "U2 needs full-market opening-minute RVOL history and point-in-time market cap; "
            "both are unavailable and current cap is not substituted."
        )
    if config["universe"] == "U1_MOVERS":
        return "BLOCKED_DATA_DEPENDENCY", (
            "U1 needs full-market first-15-minute bars for every base-eligible stock and its prior 20 sessions; "
            "Massive S3 flat-file credentials are absent."
        )
    return "BLOCKED_DATA_INCOMPLETE", (
        f"U0 daily grouped coverage is {data['downloaded_daily_sessions']}/{data['expected_daily_sessions']} sessions; "
        "candidate minute histories and point-in-time classification are not complete."
    )


def write_blocked_outputs(manifest: dict[str, Any], registration: dict[str, int]) -> dict[str, Any]:
    OUT.mkdir(parents=True, exist_ok=True)
    data = partial_data_manifest()
    MANIFESTS.mkdir(parents=True, exist_ok=True)
    (MANIFESTS / "partial_development.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    leaderboard = []
    cells = []
    for config in manifest["configuration_manifest"]:
        status, reason = _blocker(config, data)
        leaderboard.append({
            **config, "status": status, "reason": reason, "scope": "NO_HISTORICAL_REPLAY",
            "net_profit_usd": None, "net_dollars_per_eligible_session": None, "trades": None,
            "distinct_trading_days": None, "net_expectancy_r": None, "profit_factor": None,
            "win_rate": None, "maximum_mark_to_market_drawdown_usd": None, "worst_day_usd": None,
            "time_in_market_minutes": None, "costs_usd": None,
        })
        for scenario in ("BASE", "ADVERSE_1", "ADVERSE_2"):
            cells.append({"configuration_id": config["id"], "scenario": scenario,
                          "status": status, "reason": reason})
    pd.DataFrame(leaderboard).to_csv(OUT / "leaderboard.csv", index=False)
    pd.DataFrame(cells).to_csv(OUT / "replay_cells.csv", index=False)
    empty_outputs = {
        "daily_candidate_lists.csv": ["session", "universe", "rank", "ticker", "security_id",
                                      "lagged_median_turnover", "opening_price", "rvol15_20",
                                      "market_cap", "daily_atr_percent"],
        "decision_rejections.csv": ["session", "universe", "ticker", "stage", "reason"],
        "orders_and_fills.csv": ["configuration_id", "scenario", "session", "setup_id", "order_status", "reason"],
        "trades.csv": ["configuration_id", "scenario", "session", "setup_id", "ticker", "entry_time",
                       "exit_time", "quantity", "net_pnl_usd", "net_r"],
        "portfolio_sessions.csv": ["configuration_id", "scenario", "session", "eligible", "net_pnl_usd"],
    }
    for filename, columns in empty_outputs.items():
        path = OUT / filename
        if not path.exists():
            with path.open("w", newline="", encoding="utf-8") as handle:
                csv.writer(handle).writerow(columns)
    summary = {
        "schema_version": "equity_orb15_batch_status_v1",
        "family_id": manifest["family_id"],
        "resolved_manifest_sha256": manifest["resolved_manifest_sha256"],
        "registration": registration,
        "stage_1": {"declared": 120, "executed": 0, "blocked": 120, "duplicates": 0},
        "stage_2": {"leaders_selected": 0, "configurations_registered": 0,
                    "reason": "No core family has an admitted development replay."},
        "replay_cells": {"declared_stage_1": 360, "executed": 0, "blocked": 360,
                         "maximum_with_stage_2": 405},
        "performance_status": "NO_VALID_PERFORMANCE_RESULT",
        "profitability_conclusion": "INSUFFICIENT_EVIDENCE_NOT_A_ZERO_RETURN_RESULT",
        "highest_development_net_profit": None,
        "qqq_status": "EXCLUDED_ETF_PER_GOVERNING_EQUITY_SPEC; NOT_FORCED_INTO_COMMON_STOCK_UNIVERSE",
        "data_manifest": str(MANIFESTS / "partial_development.json"),
        "broker_execution_enabled": False,
    }
    (OUT / "batch_status.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    report = f"""# ORB15 equity research batch — blocked data receipt

## Disposition

No strategy performance was calculated. All 120 preregistered stage-one configurations are **blocked by incomplete data**, not assigned zero returns. The sealed validation and holdout partitions were not read. Broker execution remains disabled.

## What is frozen and implemented

- Source specification SHA-256: `{manifest['source_sha256']}`.
- Resolved manifest SHA-256: `{manifest['resolved_manifest_sha256']}`.
- Seven new strategy definitions have versioned IDs; the local ORB prototype and frozen futures ORB+FVG remain separate and unchanged.
- The historical partition is development-only, 199 full sessions from 2025-03-17 through 2026-01-02.
- The fallback paper policy was resolved before outcomes: $100,000 capital, $100 risk/trade, five open/reserved slots, <=100% gross exposure, <=$20,000/name, whole shares, no compounding.
- Market/stop friction is 5/10/15 bps per side across BASE/ADVERSE_1/ADVERSE_2, plus $0.005/share/side with a $1/order minimum.
- Short fills are unavailable without point-in-time locate/borrow evidence; they are not fabricated.

## Exact blocker

- U0: only {data['downloaded_daily_sessions']} of {data['expected_daily_sessions']} required grouped-daily sessions are locally preserved; minute histories and security classification are incomplete.
- U1: exact RVOL ranking needs full-market first-15-minute bars for every base-eligible stock and the prior 20 sessions. The REST key is valid but limited to five requests/minute, while Massive's efficient full-market minute files require separate S3 access and secret keys that are not present locally.
- U2: U1 data plus point-in-time market cap with effective/publication timestamps are missing. Current market cap is not substituted.
- QQQ: the governing spec excludes ETFs, so QQQ is not silently inserted into this common-stock batch. It remains a separate ETF experiment.

## Search accounting

- Stage one registered: {registration['registered_stage_1']}/120.
- Stage-one full replay cells executed: 0/360; blocked: 360.
- Stage two: not opened because no admitted core-family result exists.
- No development winner, profitability claim, or independent qualification exists.

## Reproduction

```bash
cd <repo root>
.venv/bin/python -m src.backtest.equity_orb15_run --preflight
# Resume the no-cost, five-requests/minute REST U0 acquisition only:
.venv/bin/python -m src.backtest.equity_orb15_run --acquire --workers 1
```

U1/U2 do not yet have a reproduction command because the required authenticated full-market minute source and point-in-time cap source are not connected. Emitting a command that silently falls back to a survivor-conditioned universe would be misleading.
"""
    (OUT / "plain_english_report.md").write_text(report, encoding="utf-8")
    checksums = {}
    for path in sorted(OUT.glob("*")):
        if path.is_file() and path.name != "artifact_checksums.json":
            checksums[path.name] = _sha256(path)
    (OUT / "artifact_checksums.json").write_text(json.dumps(checksums, indent=2) + "\n", encoding="utf-8")
    return summary


def preflight() -> dict[str, Any]:
    manifest = write_frozen_inputs()
    registration = register_stage_one(manifest)
    return write_blocked_outputs(manifest, registration)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", action="store_true", help="freeze/register and write fail-closed evidence")
    parser.add_argument("--acquire", action="store_true", help="resume the Massive U0 data build")
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    if args.acquire:
        print(json.dumps(build_u0_dataset(workers=args.workers), indent=2))
    else:
        print(json.dumps(preflight(), indent=2))


if __name__ == "__main__":
    main()

