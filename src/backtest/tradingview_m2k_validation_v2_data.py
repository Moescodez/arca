"""Acquire and admit only the preregistered M2K validation block.

This module has no strategy logic.  It preserves raw provider pages, original
contract prices, a causal roll ledger, and a session-quality table under a
versioned namespace that cannot overwrite development or final-holdout data.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from dotenv import load_dotenv

from src.backtest.futures_acquisition import MassiveClient, ROOT, contract_windows
from src.backtest.futures_data_audit import MASSIVE_BASE_URL, validate_futures_bars
from src.backtest.tradingview_m2k_validation_v2_spec import (
    NEW_CANDIDATE_ID,
    PLAN_PATH,
    build_plan,
)


START = date(2026, 1, 5)
END = date(2026, 6, 30)
DATA_ROOT = ROOT / "data/futures/massive/m2k_validation_v2"
RAW_ROOT = DATA_ROOT / "raw"
NORMALIZED_ROOT = DATA_ROOT / "normalized"
REPORT_ROOT = ROOT / "reports/futures/tradingview_m2k_validation/recovery_v1"
MANIFEST_PATH = DATA_ROOT / "manifest.json"
ADMISSION_PATH = REPORT_ROOT / "validation_data_admission.json"
QUALITY_PATH = REPORT_ROOT / "validation_session_quality.csv"
CASH_CLOSED = {"2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_gzip_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".partial")
    with gzip.open(temporary, "wt", encoding="utf-8") as handle:
        json.dump(value, handle, separators=(",", ":"))
    temporary.replace(path)


def _read_gzip_json(path: Path) -> Any:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return json.load(handle)


def _next_url(payload: dict[str, Any]) -> str | None:
    value = payload.get("next_url")
    if not value:
        return None
    if not str(value).startswith(("https://api.massive.com/", "https://api.polygon.io/")):
        raise ValueError("unsafe provider pagination URL")
    return str(value)


def _download_contract(client: MassiveClient, ticker: str, product: str,
                       expiry: date, start: date, end: date) -> dict[str, Any]:
    directory = RAW_ROOT / ticker
    complete = directory / "complete.json"
    if complete.exists():
        return json.loads(complete.read_text(encoding="utf-8"))
    directory.mkdir(parents=True, exist_ok=True)
    pages = sorted(directory.glob("page_*.json.gz"))
    if pages:
        next_url = _next_url(_read_gzip_json(pages[-1]))
        page_number = len(pages) + 1
    else:
        next_url = f"{MASSIVE_BASE_URL}/futures/v1/aggs/{ticker}"
        page_number = 1
    while next_url:
        params = None
        if page_number == 1:
            params = {
                "resolution": "1min",
                "window_start.gte": start.isoformat(),
                "window_start.lt": (end + timedelta(days=1)).isoformat(),
                "limit": 50000,
                "sort": "window_start.asc",
            }
        payload = client.get(next_url, params=params)
        _write_gzip_json(directory / f"page_{page_number:04d}.json.gz", payload)
        print(f"M2K validation metadata: {ticker} page {page_number} rows={len(payload.get('results') or [])}", flush=True)
        next_url = _next_url(payload)
        page_number += 1
    pages = sorted(directory.glob("page_*.json.gz"))
    receipt = {
        "ticker": ticker,
        "product": product,
        "expiry": expiry.isoformat(),
        "requested_start": start.isoformat(),
        "requested_end": end.isoformat(),
        "pages": len(pages),
        "raw_sha256": {path.name: _sha256(path) for path in pages},
        "completed_at": datetime.now(timezone.utc).isoformat(),
    }
    complete.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def _download_schedule(client: MassiveClient) -> dict[str, Any]:
    path = RAW_ROOT / "schedule.json.gz"
    if path.exists():
        rows = _read_gzip_json(path).get("results") or []
        return {"events": len(rows), "path": str(path.relative_to(ROOT)), "sha256": _sha256(path)}
    url: str | None = f"{MASSIVE_BASE_URL}/futures/v1/schedules"
    params: dict[str, Any] | None = {
        "product_code": "M2K",
        "session_end_date.gte": START.isoformat(),
        "session_end_date.lte": END.isoformat(),
        "limit": 1000,
        "sort": "session_end_date.asc",
    }
    rows: list[dict[str, Any]] = []
    pages = 0
    while url:
        payload = client.get(url, params=params)
        rows.extend(payload.get("results") or [])
        pages += 1
        url, params = _next_url(payload), None
    _write_gzip_json(path, {"status": "OK", "results": rows, "pages": pages})
    return {"events": len(rows), "path": str(path.relative_to(ROOT)), "sha256": _sha256(path)}


def _normalize_contract(receipt: dict[str, Any]) -> dict[str, Any]:
    ticker = receipt["ticker"]
    frames = []
    for path in sorted((RAW_ROOT / ticker).glob("page_*.json.gz")):
        rows = _read_gzip_json(path).get("results") or []
        if rows:
            frames.append(pd.DataFrame(rows))
    if not frames:
        raise ValueError(f"no provider bars for {ticker}")
    frame = pd.concat(frames, ignore_index=True).sort_values("window_start", kind="stable")
    validation = validate_futures_bars(frame, ticker)
    if not validation["admitted"]:
        raise ValueError(f"{ticker} failed contract validation: {validation['errors']}")
    frame.insert(0, "timestamp_utc", pd.to_datetime(frame.window_start, unit="ns", utc=True).astype(str))
    path = NORMALIZED_ROOT / f"{ticker}_1min.csv.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(path, index=False, compression="gzip", float_format="%.10g")
    return {
        **validation,
        "path": str(path.relative_to(ROOT)),
        "sha256": _sha256(path),
        "volume_nulls": int(frame.volume.isna().sum()),
    }


def _load_contract(ticker: str) -> pd.DataFrame:
    frame = pd.read_csv(NORMALIZED_ROOT / f"{ticker}_1min.csv.gz")
    frame["timestamp_utc"] = pd.to_datetime(frame.timestamp_utc, utc=True)
    return frame


def _scheduled_close_for_session(schedule: pd.DataFrame, session: str) -> pd.Timestamp | None:
    """Return the close event occurring on the named New York session date.

    Massive can attach prior holiday/weekend events to the next ``session_end_date``.
    Taking the unfiltered minimum therefore misclassifies a normal Monday as an
    early close.  Date matching is metadata-only and is frozen before replay.
    """
    closes = schedule[
        (schedule.session_end_date.astype(str) == session) & (schedule.event == "close")
    ].copy()
    if closes.empty:
        return None
    local = closes.timestamp.dt.tz_convert("America/New_York")
    same_session_date = closes.loc[local.dt.date.astype(str) == session, "timestamp"]
    if same_session_date.empty:
        return None
    return same_session_date.min().tz_convert("America/New_York")


def _build_continuous(receipts: list[dict[str, Any]]) -> dict[str, Any]:
    frames = {row["ticker"]: _load_contract(row["ticker"]) for row in receipts}
    expiries = {row["ticker"]: date.fromisoformat(row["expiry"]) for row in receipts}
    rth_volume: dict[str, pd.Series] = {}
    sessions: set[str] = set()
    for ticker, frame in frames.items():
        local = frame.timestamp_utc.dt.tz_convert("America/New_York")
        mask = (
            (local.dt.date.astype(str) == frame.session_end_date.astype(str))
            & (local.dt.time >= time(9, 30))
            & (local.dt.time < time(16, 0))
        )
        volume = frame.loc[mask].groupby(frame.loc[mask].session_end_date.astype(str)).volume.sum()
        rth_volume[ticker] = volume
        sessions.update(volume.index.astype(str))
    selected: str | None = None
    previous_session: str | None = None
    ledger: list[dict[str, Any]] = []
    for session in sorted(sessions):
        session_date = date.fromisoformat(session)
        candidates = sorted(
            (
                ticker for ticker in frames
                if expiries[ticker] >= session_date and session in rth_volume[ticker].index
            ),
            key=lambda ticker: expiries[ticker],
        )[:2]
        if not candidates:
            continue
        rolled = False
        decision = "initial_nearest_expiry"
        if selected not in candidates:
            rolled = selected is not None
            selected = candidates[0]
            decision = "expiry_or_data_transition"
        if previous_session and len(candidates) == 2:
            front, deferred = candidates
            front_volume = float(rth_volume[front].get(previous_session, math.nan))
            deferred_volume = float(rth_volume[deferred].get(previous_session, math.nan))
            if math.isfinite(front_volume) and math.isfinite(deferred_volume) and deferred_volume > front_volume:
                rolled = rolled or selected != deferred
                selected = deferred
                decision = "prior_completed_rth_volume_crossover"
        ledger.append({
            "session_end_date": session,
            "selected_contract": selected,
            "rolled": rolled,
            "decision": decision,
            "prior_session": previous_session,
            "candidate_contracts": "|".join(candidates),
            "prior_volumes": "|".join(
                f"{ticker}:{rth_volume[ticker].get(previous_session, '')}" for ticker in candidates
            ) if previous_session else "",
        })
        previous_session = session
    ledger_frame = pd.DataFrame(ledger)
    roll_path = NORMALIZED_ROOT / "M2K_roll_calendar.csv"
    ledger_frame.to_csv(roll_path, index=False)
    pieces = []
    for row in ledger:
        piece = frames[row["selected_contract"]].loc[
            frames[row["selected_contract"]].session_end_date.astype(str) == row["session_end_date"]
        ].copy()
        piece["selected_contract"] = row["selected_contract"]
        piece["roll_event"] = row["rolled"]
        pieces.append(piece)
    continuous = pd.concat(pieces, ignore_index=True).sort_values("timestamp_utc", kind="stable")
    path = NORMALIZED_ROOT / "M2K_continuous_unadjusted_1min.csv.gz"
    continuous.to_csv(path, index=False, compression="gzip", float_format="%.10g")
    return {
        "product": "M2K",
        "rows": len(continuous),
        "sessions": len(ledger_frame),
        "rolls": int(ledger_frame.rolled.astype(bool).sum()),
        "continuous_path": str(path.relative_to(ROOT)),
        "continuous_sha256": _sha256(path),
        "roll_calendar_path": str(roll_path.relative_to(ROOT)),
        "roll_calendar_sha256": _sha256(roll_path),
    }


def acquire() -> dict[str, Any]:
    plan = build_plan()
    if plan["partitions"]["independent_validation"] != [START.isoformat(), END.isoformat()]:
        raise RuntimeError("data request does not match preregistered validation dates")
    load_dotenv(ROOT / ".env")
    api_key = os.getenv("MASSIVE_API_KEY") or os.getenv("POLYGON_API_KEY") or ""
    client = MassiveClient(api_key)
    schedule = _download_schedule(client)
    windows = contract_windows("M2K", START, END)
    receipts = [
        _download_contract(client, row.ticker, row.product, row.expiry, row.start, row.end)
        for row in windows
    ]
    normalized = [_normalize_contract(row) for row in receipts]
    continuous = _build_continuous(receipts)
    manifest = {
        "schema_version": "m2k_independent_validation_dataset_v2",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "candidate_id": NEW_CANDIDATE_ID,
        "plan_path": str(PLAN_PATH.relative_to(ROOT)),
        "plan_sha256": plan["plan_sha256"],
        "provider": "Massive futures REST API",
        "estimated_incremental_cost_usd": 0,
        "start": START.isoformat(),
        "end": END.isoformat(),
        "final_holdout_downloaded": False,
        "resolution": "1min",
        "prices": "original_unadjusted_exact_contract",
        "schedule": schedule,
        "contracts": receipts,
        "normalized": normalized,
        "continuous": continuous,
        "broker_execution_enabled": False,
    }
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    manifest["manifest_sha256"] = _sha256(MANIFEST_PATH)
    return manifest


def admit() -> dict[str, Any]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    plan = build_plan()
    continuous_meta = manifest["continuous"]
    continuous_path = ROOT / continuous_meta["continuous_path"]
    roll_path = ROOT / continuous_meta["roll_calendar_path"]
    checksum_ok = _sha256(continuous_path) == continuous_meta["continuous_sha256"]
    roll_checksum_ok = _sha256(roll_path) == continuous_meta["roll_calendar_sha256"]
    frame = pd.read_csv(continuous_path)
    timestamps = pd.to_datetime(frame.timestamp_utc, utc=True, errors="coerce")
    frame["timestamp"] = timestamps
    local = timestamps.dt.tz_convert("America/New_York")
    same_date = local.dt.date.astype(str) == frame.session_end_date.astype(str)
    rth = frame.loc[
        same_date & (local.dt.time >= time(9, 30)) & (local.dt.time < time(16, 0))
    ].copy()
    roll = pd.read_csv(roll_path)
    roll_map = {str(row.session_end_date): bool(row.rolled) for row in roll.itertuples()}
    schedule = pd.DataFrame(_read_gzip_json(ROOT / manifest["schedule"]["path"])["results"])
    if not schedule.empty:
        schedule = schedule[~schedule.product_name.astype(str).str.contains("Spread", case=False, na=False)].copy()
        schedule["timestamp"] = pd.to_datetime(schedule.timestamp, utc=True)
    quality = []
    for stamp in pd.date_range(START, END, freq="D"):
        session = stamp.strftime("%Y-%m-%d")
        if stamp.weekday() >= 5:
            continue
        if session in CASH_CLOSED:
            quality.append({
                "session_end_date": session, "eligible_calendar_session": False,
                "schedule_type": "cash_closed", "expected_rth_minutes": 0,
                "actual_rth_minutes": 0, "missing_minutes": 0, "unexpected_minutes": 0,
                "roll_transition": False, "admitted": False, "reason": "cash_closed",
            })
            continue
        scheduled_end = _scheduled_close_for_session(schedule, session)
        if scheduled_end is None:
            quality.append({
                "session_end_date": session, "eligible_calendar_session": True,
                "schedule_type": "missing_schedule_close", "expected_rth_minutes": 390,
                "actual_rth_minutes": 0, "missing_minutes": 390, "unexpected_minutes": 0,
                "roll_transition": False, "admitted": False, "reason": "missing_schedule_close",
            })
            continue
        open_et = pd.Timestamp(f"{session} 09:30", tz="America/New_York")
        regular_end = pd.Timestamp(f"{session} 16:00", tz="America/New_York")
        end_et = min(regular_end, scheduled_end)
        expected = pd.date_range(
            open_et.tz_convert("UTC"), end_et.tz_convert("UTC") - pd.Timedelta(minutes=1), freq="min"
        ) if end_et > open_et else pd.DatetimeIndex([])
        actual = pd.DatetimeIndex(rth.loc[rth.session_end_date.astype(str) == session, "timestamp"])
        missing = expected.difference(actual)
        unexpected = actual.difference(expected)
        early = end_et < regular_end
        roll_transition = roll_map.get(session, False)
        admitted = (
            not early and not roll_transition and len(expected) == 390
            and len(actual) == 390 and not len(missing) and not len(unexpected)
        )
        reason = (
            "admitted" if admitted else "early_close" if early else "causal_roll_transition"
            if roll_transition else "missing_or_unexpected_rth_minutes"
        )
        quality.append({
            "session_end_date": session, "eligible_calendar_session": True,
            "schedule_type": "early_close" if early else "regular",
            "expected_rth_minutes": len(expected), "actual_rth_minutes": len(actual),
            "missing_minutes": len(missing), "unexpected_minutes": len(unexpected),
            "roll_transition": roll_transition, "admitted": admitted, "reason": reason,
        })
    quality_frame = pd.DataFrame(quality)
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    quality_frame.to_csv(QUALITY_PATH, index=False)
    admitted_sessions = int(quality_frame.admitted.sum())
    contract_checks = all(row.get("admitted") and not row.get("errors") for row in manifest["normalized"])
    identity_ok = bool((frame.ticker.astype(str) == frame.selected_contract.astype(str)).all())
    chronological = not timestamps.isna().any() and timestamps.is_monotonic_increasing
    duplicates = int(frame.duplicated(["timestamp_utc"]).sum())
    minimum_required = plan["causal_data_admission"]["minimum_admitted_validation_sessions"]
    checks = {
        "manifest_plan_hash_matches": manifest["plan_sha256"] == plan["plan_sha256"],
        "continuous_checksum": checksum_ok,
        "roll_checksum": roll_checksum_ok,
        "contract_files_valid": contract_checks,
        "contract_identity": identity_ok,
        "chronological_timestamps": chronological,
        "duplicate_timestamps": duplicates,
        "minimum_admitted_sessions": admitted_sessions >= minimum_required,
        "final_holdout_downloaded": manifest["final_holdout_downloaded"],
    }
    passed = (
        all(
            value is True
            for key, value in checks.items()
            if key not in {"duplicate_timestamps", "final_holdout_downloaded"}
        )
        and checks["duplicate_timestamps"] == 0
        and checks["final_holdout_downloaded"] is False
    )
    payload = {
        "schema_version": "m2k_independent_validation_admission_v2",
        "candidate_id": NEW_CANDIDATE_ID,
        "plan_sha256": plan["plan_sha256"],
        "manifest_path": str(MANIFEST_PATH.relative_to(ROOT)),
        "manifest_sha256": _sha256(MANIFEST_PATH),
        "status": "ADMITTED_WITH_EXCLUSIONS" if passed else "REJECTED",
        "validation_execution_permitted": passed,
        "sessions_calendar_rows": len(quality_frame),
        "sessions_admitted": admitted_sessions,
        "sessions_excluded": int(len(quality_frame) - admitted_sessions),
        "exclusion_counts": quality_frame.reason.value_counts().to_dict(),
        "checks": checks,
        "quality_path": str(QUALITY_PATH.relative_to(ROOT)),
        "quality_sha256": _sha256(QUALITY_PATH),
        "no_imputation": True,
        "strategy_outcomes_accessed": False,
        "final_holdout_accessed": False,
        "broker_execution_enabled": False,
    }
    ADMISSION_PATH.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return payload


def run() -> dict[str, Any]:
    manifest = acquire()
    admission = admit()
    return {
        "manifest_path": str(MANIFEST_PATH.relative_to(ROOT)),
        "manifest_sha256": _sha256(MANIFEST_PATH),
        "contracts": [row["ticker"] for row in manifest["contracts"]],
        "admission": admission,
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, sort_keys=True))
