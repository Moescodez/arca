"""Independent, targeted verification receipt for autonomous Stages 2–4."""

from __future__ import annotations

import gzip
import hashlib
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.backtest.futures_acquisition import ROOT
from src.research.advanced_price_action.stage1_analysis import REPORT_ROOT
from src.research.advanced_price_action.stage234_common import build_feature_frame
from src.research.advanced_price_action.stage234_spec import build_stage234_spec
from src.research.experiment_registry import read_registry


OUTPUT_ROOT = REPORT_ROOT / "j_independent_verification/v2_stage234"


def _read(path: Path) -> list[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def _manual_ema(values: np.ndarray, span: int) -> np.ndarray:
    alpha = 2.0 / (span + 1.0)
    result = np.full(len(values), np.nan)
    state = float(values[0])
    for index, value in enumerate(values):
        if index:
            state = alpha * float(value) + (1 - alpha) * state
        if index + 1 >= span:
            result[index] = state
    return result


def _event_label_checks(event_path: Path, label_path: Path) -> dict[str, Any]:
    events, labels = _read(event_path), _read(label_path)
    event_ids, label_ids = [row["event_id"] for row in events], [row["event_id"] for row in labels]
    event_session = {row["event_id"]: row["evidence"]["session_end_date"] for row in events}
    same_session = True
    for label in labels:
        horizon = pd.Timestamp(label["horizon_end"])
        if horizon.tzinfo is not None:
            horizon = horizon.tz_convert("America/New_York")
        same_session &= horizon.strftime("%Y-%m-%d") == event_session[label["event_id"]]
    causal = all(pd.Timestamp(row["event_start"]) <= pd.Timestamp(row["formation_at"])
                 <= pd.Timestamp(row["available_at"]) for row in events)
    forbidden = {"future_return", "outcome", "mfe", "mae", "profitable"}
    return {
        "events": len(events), "labels": len(labels),
        "event_ids_unique": len(event_ids) == len(set(event_ids)),
        "labels_exactly_cover_events": set(event_ids) == set(label_ids) and len(labels) == len(label_ids),
        "causal_timestamp_order": causal,
        "horizon_stays_in_event_session": bool(same_session),
        "event_evidence_has_no_forward_fields": all(not forbidden.intersection(row["evidence"]) for row in events),
    }


def _indicator_reference() -> dict[str, Any]:
    frame = build_feature_frame("M2K", 5)
    segment = next(group.reset_index(drop=True) for _, group in frame.groupby("selected_contract", sort=False)
                   if len(group) >= 300)
    ema_checks = {}
    values = segment.close.to_numpy(dtype=float)
    for span in (20, 50, 200):
        expected = _manual_ema(values, span)
        actual = segment[f"ema{span}"].to_numpy(dtype=float)
        valid = np.isfinite(expected) & np.isfinite(actual)
        error = float(np.max(np.abs(expected[valid] - actual[valid]))) if valid.any() else math.inf
        ema_checks[str(span)] = {"points": int(valid.sum()), "maximum_absolute_error": error,
                                 "matches": error <= 1e-10}

    session_name, session = next((name, group.copy()) for name, group in frame.groupby("session_end_date", sort=True)
                                 if len(group) == 78)
    pv = (((session.high + session.low + session.close) / 3.0) * session.volume).cumsum()
    volume = session.volume.cumsum().replace(0, np.nan)
    vwap_error = float(np.nanmax(np.abs((pv / volume).to_numpy() - session.session_vwap.to_numpy())))

    sessions = [(name, group) for name, group in frame.groupby("session_end_date", sort=True)]
    level_error = math.inf
    for (_, prior), (_, current) in zip(sessions, sessions[1:]):
        if current.previous_session_high.notna().all() and current.previous_session_low.notna().all():
            level_error = max(abs(float(current.iloc[0].previous_session_high) - float(prior.high.max())),
                              abs(float(current.iloc[0].previous_session_low) - float(prior.low.min())))
            break
    return {
        "ema_reference": ema_checks,
        "session_vwap": {"session": str(session_name), "maximum_absolute_error": vwap_error,
                         "matches": vwap_error <= 1e-10},
        "previous_session_levels": {"maximum_absolute_error": level_error, "matches": level_error <= 1e-10},
        "passed": all(row["matches"] for row in ema_checks.values()) and vwap_error <= 1e-10 and level_error <= 1e-10,
    }


def _stage4_reference() -> dict[str, Any]:
    ledger = pd.read_csv(REPORT_ROOT / "i_research_integration/v2_stage4/m2k_fixed_q2_3r_attributed_ledger.csv")
    source = pd.read_csv(REPORT_ROOT / "h_trade_management/v1/trade_ledgers.csv")
    source = source.loc[source.variant == "FIXED_3R"]
    entry = pd.to_datetime(ledger.entry_time)
    decision = pd.to_datetime(ledger.decision_bar_end)
    parity = ledger.merge(source[["trade_number", "pnl_usd"]], on="trade_number", suffixes=("", "_source"))
    return {
        "trades": len(ledger), "trade_numbers_unique": ledger.trade_number.is_unique,
        "trade_set_exact": set(ledger.trade_number) == set(source.trade_number),
        "pnl_exact": bool(np.allclose(parity.pnl_usd, parity.pnl_usd_source, rtol=0, atol=0)),
        "decision_not_after_entry": bool((decision <= entry).all()),
        "maximum_decision_lead_minutes": float(((entry - decision).dt.total_seconds() / 60).max()),
    }


def _multiple_testing_reference() -> dict[str, Any]:
    paths = [
        REPORT_ROOT / "e_levels_and_emas/v1/matched_comparisons.csv",
        REPORT_ROOT / "f_candlesticks/v1/matched_comparisons.csv",
        REPORT_ROOT / "g_chart_patterns/v1/matched_comparisons.csv",
        REPORT_ROOT / "i_research_integration/v2_stage4/feature_comparisons.csv",
    ]
    checks = []
    for path in paths:
        frame = pd.read_csv(path)
        valid = frame.dropna(subset=["bootstrap_sign_p"]).sort_values("bootstrap_sign_p")
        if valid.empty:
            passes = True
        else:
            raw, adjusted = valid.bootstrap_sign_p.to_numpy(), valid.holm_adjusted_p.to_numpy()
            reference = np.maximum.accumulate(np.minimum(1.0, raw * np.arange(len(raw), 0, -1)))
            passes = bool(np.allclose(adjusted, reference, atol=1e-8, rtol=0))
        checks.append({"path": str(path.relative_to(ROOT)), "family": len(valid), "matches": passes})
    return {"families": checks, "passed": all(row["matches"] for row in checks)}


def verify_stage234() -> dict[str, Any]:
    spec = build_stage234_spec()
    artifacts = {
        "stage2": _event_label_checks(
            REPORT_ROOT / "e_levels_and_emas/v1/events.jsonl.gz",
            REPORT_ROOT / "e_levels_and_emas/v1/outcome_labels.jsonl.gz"),
        "candlesticks": _event_label_checks(
            REPORT_ROOT / "f_candlesticks/v1/events.jsonl.gz",
            REPORT_ROOT / "f_candlesticks/v1/outcome_labels.jsonl.gz"),
        "chart_patterns": _event_label_checks(
            REPORT_ROOT / "g_chart_patterns/v1/events.jsonl.gz",
            REPORT_ROOT / "g_chart_patterns/v1/outcome_labels.jsonl.gz"),
    }
    indicators = _indicator_reference()
    stage4 = _stage4_reference()
    multiple = _multiple_testing_reference()
    reconciliation = json.loads((REPORT_ROOT / "e_levels_and_emas/v1/native_181_vs_186_reconciliation.json")
                                .read_text(encoding="utf-8"))
    registry = read_registry()
    registrations = [row for row in registry if row.get("event_type") == "experiment_registration"
                     and row.get("spec_sha256") == spec["spec_sha256"]]
    artifact_pass = all(all(row[key] for key in (
        "event_ids_unique", "labels_exactly_cover_events", "causal_timestamp_order",
        "horizon_stays_in_event_session", "event_evidence_has_no_forward_fields")) for row in artifacts.values())
    result = {
        "schema_version": "advanced_price_action_stage234_verification_v1",
        "spec_sha256": spec["spec_sha256"], "event_and_label_checks": artifacts,
        "indicator_reference": indicators, "stage4_trade_reference": stage4,
        "multiple_testing_reference": multiple,
        "reconciliation_reference": {
            "difference_is_five": reconciliation["difference"] == 5,
            "excluded_sessions": [row["session"] for row in reconciliation["excluded_trades"]],
        },
        "registry_preregistrations": len(registrations),
        "preserved_validation_candidate_plan_sha256": spec["preserved_validation_candidate_plan_sha256"],
        "validation_and_holdout_accessed": False, "broker_execution_enabled": False,
    }
    result["passed"] = bool(
        artifact_pass and indicators["passed"] and multiple["passed"]
        and stage4["trades"] == 181 and stage4["trade_numbers_unique"]
        and stage4["trade_set_exact"] and stage4["pnl_exact"]
        and stage4["decision_not_after_entry"] and reconciliation["difference"] == 5
        and len(registrations) == 108
    )
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    (OUTPUT_ROOT / "verification_receipt.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    print(json.dumps(verify_stage234(), indent=2, sort_keys=True))
