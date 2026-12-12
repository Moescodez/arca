"""Dataset-level admission checks for the acquired ES/NQ futures evidence."""

from __future__ import annotations

import gzip
import hashlib
import json
from datetime import time
from pathlib import Path
from typing import Any, Dict

import pandas as pd

from src.backtest.futures_acquisition import DATASET_ROOT, MANIFEST_ROOT, NORMALIZED_ROOT, RAW_ROOT, ROOT


REPORT_ROOT = ROOT / "reports" / "futures"
MIN_ADMITTED_SESSIONS = 300


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _load_schedule(product: str, start: str, end: str) -> pd.DataFrame:
    path = RAW_ROOT / "schedules" / f"{product}_{start}_{end}.json.gz"
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        rows = json.load(handle).get("results") or []
    frame = pd.DataFrame(rows)
    if frame.empty:
        return frame
    # Exclude separately listed calendar-spread schedules.
    frame = frame[~frame.product_name.astype(str).str.contains("Spread", case=False, na=False)].copy()
    frame["timestamp"] = pd.to_datetime(frame.timestamp, utc=True)
    return frame


def _rth_expected(session: str, schedule: pd.DataFrame) -> tuple[pd.DatetimeIndex, str]:
    local_open = pd.Timestamp(f"{session} 09:30", tz="America/New_York")
    regular_end = pd.Timestamp(f"{session} 16:00", tz="America/New_York")
    closes = schedule[(schedule.session_end_date.astype(str) == session) & (schedule.event == "close")]
    if closes.empty:
        return pd.DatetimeIndex([]), "missing_schedule_close"
    scheduled_close = closes.timestamp.min().tz_convert("America/New_York")
    end = min(regular_end, scheduled_close)
    if end <= local_open:
        return pd.DatetimeIndex([]), "no_rth_session"
    expected = pd.date_range(local_open.tz_convert("UTC"), end.tz_convert("UTC") - pd.Timedelta(minutes=1), freq="min")
    return expected, "early_close" if end < regular_end else "regular"


def _product_quality(product: str, manifest: dict[str, Any], *,
                     min_admitted_sessions: int = MIN_ADMITTED_SESSIONS) -> Dict[str, Any]:
    continuous_meta = next(row for row in manifest["continuous"] if row["product"] == product)
    path = ROOT / continuous_meta["continuous_path"]
    checksum_ok = _sha256(path) == continuous_meta["continuous_sha256"]
    frame = pd.read_csv(path)
    timestamps = pd.to_datetime(frame.timestamp_utc, utc=True, errors="coerce")
    local = timestamps.dt.tz_convert("America/New_York")
    same_trade_date = local.dt.date.astype(str) == frame.session_end_date.astype(str)
    rth_mask = same_trade_date & (local.dt.time >= time(9, 30)) & (local.dt.time < time(16, 0))
    rth = frame.loc[rth_mask].copy()
    rth["timestamp"] = timestamps[rth_mask]
    schedule = _load_schedule(product, manifest["start"], manifest["end"])
    sessions = sorted(set(frame.session_end_date.astype(str)))
    session_rows = []
    for session in sessions:
        expected, schedule_type = _rth_expected(session, schedule)
        actual = pd.DatetimeIndex(rth.loc[rth.session_end_date.astype(str) == session, "timestamp"])
        missing = expected.difference(actual)
        unexpected = actual.difference(expected)
        admitted = schedule_type == "regular" and not len(missing) and not len(unexpected) and len(actual) == 390
        reason = (
            "admitted" if admitted else schedule_type
            if schedule_type != "regular" else "missing_or_unexpected_rth_minutes"
        )
        session_rows.append({
            "product": product,
            "session_end_date": session,
            "schedule_type": schedule_type,
            "expected_rth_minutes": len(expected),
            "actual_rth_minutes": len(actual),
            "missing_minutes": len(missing),
            "unexpected_minutes": len(unexpected),
            "admitted": admitted,
            "reason": reason,
            "missing_sample": [stamp.isoformat() for stamp in missing[:5]],
        })
    session_frame = pd.DataFrame(session_rows)
    admitted_sessions = int(session_frame.admitted.sum())
    early = session_frame[session_frame.schedule_type == "early_close"]
    defects = session_frame[(session_frame.schedule_type == "regular") & ~session_frame.admitted]

    ledger_path = ROOT / continuous_meta["roll_calendar_path"]
    ledger = pd.read_csv(ledger_path)
    roll_checksum_ok = _sha256(ledger_path) == continuous_meta["roll_calendar_sha256"]
    roll_rows = ledger[ledger.rolled.astype(bool)]
    roll_causal = bool(len(roll_rows)) and all(
        str(row.decision) in {"prior_completed_rth_volume_crossover", "expiry_or_data_transition"}
        and pd.notna(row.prior_session)
        for row in roll_rows.itertuples()
    )
    identity_ok = bool((frame.ticker.astype(str) == frame.selected_contract.astype(str)).all())
    chronological = not timestamps.isna().any() and timestamps.is_monotonic_increasing
    duplicates = int(frame.duplicated(["timestamp_utc"]).sum())
    contract_reports = [row for row in manifest["normalized"] if row["ticker"].startswith(product)]
    contracts_valid = all(row.get("admitted") and not row.get("errors") for row in contract_reports)
    passed = all((checksum_ok, roll_checksum_ok, identity_ok, chronological, duplicates == 0,
                  contracts_valid, roll_causal, admitted_sessions >= min_admitted_sessions))
    return {
        "product": product,
        "status": "ADMITTED_WITH_EXCLUSIONS" if passed and len(session_frame) != admitted_sessions else "ADMITTED" if passed else "REJECTED",
        "rows": len(frame),
        "first_timestamp": timestamps.min().isoformat(),
        "last_timestamp": timestamps.max().isoformat(),
        "sessions_total": len(session_frame),
        "sessions_admitted": admitted_sessions,
        "sessions_excluded": len(session_frame) - admitted_sessions,
        "early_close_sessions": early.session_end_date.astype(str).tolist(),
        "data_defect_sessions": defects[["session_end_date", "missing_minutes", "unexpected_minutes", "missing_sample"]].to_dict("records"),
        "checks": {
            "continuous_checksum": checksum_ok,
            "roll_checksum": roll_checksum_ok,
            "contract_identity": identity_ok,
            "chronological_timestamps": chronological,
            "duplicate_timestamps": duplicates,
            "contract_files_valid": contracts_valid,
            "causal_roll_transitions": roll_causal,
            "minimum_admitted_sessions": admitted_sessions >= min_admitted_sessions,
        },
        "rolls": int(ledger.rolled.astype(bool).sum()),
        "session_quality": session_rows,
    }


def run_dataset_admission(manifest_path: Path, *, products: tuple[str, ...] = ("ES", "NQ"),
                          min_admitted_sessions: int = MIN_ADMITTED_SESSIONS,
                          output_name: str = "futures_dataset_admission.json") -> Dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    product_results = [
        _product_quality(product, manifest, min_admitted_sessions=min_admitted_sessions)
        for product in products
    ]
    admitted = all(row["status"].startswith("ADMITTED") for row in product_results)
    payload = {
        "schema_version": "futures_dataset_admission_v1",
        "manifest_path": str(manifest_path.relative_to(ROOT)),
        "manifest_sha256": _sha256(manifest_path),
        "status": "ADMITTED_WITH_EXCLUSIONS" if admitted and any(row["sessions_excluded"] for row in product_results) else "ADMITTED" if admitted else "REJECTED",
        "backtest_permitted": admitted,
        "products": product_results,
        "minimum_admitted_sessions_required": min_admitted_sessions,
        "exclusion_policy": "No imputation. Early-close and defective regular sessions remain in raw evidence but are excluded from strategy evaluation.",
        "broker_execution_enabled": False,
    }
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    output = REPORT_ROOT / output_name
    output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    for product in product_results:
        pd.DataFrame(product["session_quality"]).to_csv(
            REPORT_ROOT / f"{product['product']}_session_quality.csv", index=False
        )
    payload["report_path"] = str(output.relative_to(ROOT))
    return payload
