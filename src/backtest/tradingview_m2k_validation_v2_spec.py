"""Route-B preregistration for the independently evaluated M2K candidate.

The original candidate remains immutable and blocked.  This module creates a
new versioned protocol only after a metadata-only provenance review found no
recoverable validation/holdout partition.  It never reads price bars or
strategy outcomes.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from src.backtest.futures_acquisition import ROOT
from src.research.experiment_registry import register_experiment


FROZEN_AT = "2026-10-26T06:36:25+00:00"
OLD_CANDIDATE_ID = "tv-m2k-1m-confirmed-breakout-3r-fixed-q2-validation-v1"
OLD_PLAN_SHA256 = "6e0ed54cf5bf283ac66ab18d8b35c8c6566180e1c9684dd73192eb6502d4c903"
NEW_CANDIDATE_ID = "tv-m2k-1m-confirmed-breakout-3r-fixed-q2-independent-validation-v2"
PINE_PATH = ROOT / "tradingview/pine/thesisforge_m2k_sizing_v1.pine"
EXPECTED_PINE_SHA256 = "923a9b1e1d241ceceba2f7bb351bacba597d79d2e6a5b47c474243976da29cf7"
OUTPUT_ROOT = ROOT / "reports/futures/tradingview_m2k_validation/recovery_v1"
COVERAGE_RECEIPT = OUTPUT_ROOT / "coverage_probe_receipt.json"
PROVENANCE_RECEIPT = OUTPUT_ROOT / "provenance_audit.json"
PLAN_PATH = OUTPUT_ROOT / "route_b_preregistration.json"


def _digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_provenance() -> dict[str, Any]:
    """Return the outcome-blind evidence used to select Route B."""
    return {
        "schema_version": "m2k_validation_partition_recovery_v1",
        "audited_at": FROZEN_AT,
        "outcome_blind": True,
        "original_candidate": {
            "candidate_id": OLD_CANDIDATE_ID,
            "plan_sha256": OLD_PLAN_SHA256,
            "plan_file_sha256": "4a847e554c19c77618a584ed8bd40298eaf4094a8a349320d2a6f973734e672d",
            "registration_recorded_at": "2026-10-26T02:13:27.577162+00:00",
            "registration_event_checksum": "60f34756c64c5652a233ce6d87fa54a14ac76c070c4d2149702629a335917b82",
            "registration_declared_frozen_at": "2026-10-26T02:20:00+00:00",
            "blocked_outcome_event_checksum": "f69bd36e9c6c6133f8ebcdc038c8a087bfa5c3a202227992d8fc3de36918a731",
            "validation_dates": None,
            "holdout_dates": None,
            "validation_performance_accessed": False,
            "final_holdout_accessed": False,
        },
        "git_evidence": {
            "head": "ef9b09b87a4b96ad7d26af49c5985d1dcd5d1886",
            "head_committed_at": "2026-07-08T23:14:07+03:00",
            "relevant_paths_have_git_history": False,
            "relevant_strategy_and_report_paths_are_untracked_or_ignored": True,
            "consequence": "Git cannot establish an original M2K partition or bind the development executable.",
        },
        "registry_evidence": {
            "events_verified_before_new_registration": 890,
            "m2k_experiment_registrations": 115,
            "development_only_2025_03_17_through_2026_01_02": 114,
            "date_less_validation_registrations": 1,
            "registrations_with_m2k_validation_dates": 0,
            "registrations_with_m2k_holdout_dates": 0,
        },
        "dataset_and_report_evidence": {
            "only_documented_m2k_research_dates": ["2025-03-17", "2026-01-02"],
            "local_m2k_manifest_created_at": "2026-10-26T03:23:21.531416+00:00",
            "local_m2k_manifest_sha256": "89a7fb541898622c86a61a451c2ce1476ddfa9942fc52ea2e5d8dd8c859769df",
            "local_m2k_last_timestamp_utc": "2026-01-02T21:59:00+00:00",
            "native_exports": 30,
            "native_export_first_created_at": "2026-10-25T20:32:00.886301-04:00",
            "native_export_last_modified_at": "2026-10-25T22:10:22.475670-04:00",
            "native_export_research_end": "2026-01-02",
            "native_validation_exports_found": 0,
        },
        "recovery_archive_evidence": {
            "archive": "recovery/advanced_price_action_stage234_20261026T0016ET.tar.gz",
            "archive_created_at": "2026-10-26T00:16:14-04:00",
            "archive_sha256": "6c50076fceb3c4240b77cd0d4138ab9c7ffff12b3c4f307fdc53e327af13517c",
            "candidate_registration_mentions": 1,
            "candidate_outcome_mentions": 0,
            "recovered_validation_dates": None,
            "recovered_holdout_dates": None,
        },
        "executable_evidence": {
            "path": str(PINE_PATH.relative_to(ROOT)),
            "created_at": "2026-10-25T20:25:07-04:00",
            "last_modified_at": "2026-10-25T20:26:01-04:00",
            "sha256": EXPECTED_PINE_SHA256,
            "chronology": "The file predates every native M2K sizing export and candidate selection.",
            "native_manifest_bound_script_sha256": False,
            "equivalence_status": "CHRONOLOGICALLY_SUPPORTED_NOT_CRYPTOGRAPHICALLY_PROVEN",
        },
        "partition_recovery_result": "NOT_RECOVERED",
        "selected_route": "B_NEW_PREREGISTRATION",
        "reason": (
            "No pre-selection artifact defines M2K validation or final-holdout dates, sessions, "
            "algorithm, or seed. Inferring dates now and labeling them original would be false."
        ),
        "strategy_performance_accessed_during_recovery": False,
        "broker_execution_enabled": False,
    }


def build_plan() -> dict[str, Any]:
    pine_sha256 = _file_sha256(PINE_PATH)
    if pine_sha256 != EXPECTED_PINE_SHA256:
        raise RuntimeError(f"Pine source changed: {pine_sha256}")
    coverage_sha256 = _file_sha256(COVERAGE_RECEIPT)
    provenance = build_provenance()
    provenance_sha256 = _digest(provenance)
    plan: dict[str, Any] = {
        "schema_version": "m2k_independent_validation_preregistration_v2",
        "candidate_id": NEW_CANDIDATE_ID,
        "frozen_at": FROZEN_AT,
        "route": "B_NEW_PREREGISTRATION_NOT_RECOVERED_ORIGINAL",
        "preserved_original_candidate_id": OLD_CANDIDATE_ID,
        "preserved_original_plan_sha256": OLD_PLAN_SHA256,
        "preserved_original_disposition": "BLOCKED_PROTOCOL_INCOMPLETE",
        "hypothesis": (
            "The unchanged fixed-two-contract M2K one-minute confirmed opening-range breakout "
            "retains positive cost-adjusted expectancy and survives the modeled account path on "
            "a previously unevaluated post-development calendar block."
        ),
        "strategy": {
            "symbol": "CME_MINI:M2K1!",
            "native_contract": "M2K",
            "timeframe_minutes": 1,
            "timezone": "America/New_York",
            "opening_range": "09:30:00 <= bar open < 09:45:00",
            "entry_signal": (
                "first confirmed one-minute close after the opening range and before 11:00 ET "
                "strictly above OR high for long or strictly below OR low for short"
            ),
            "entry_order": "market order generated at signal-bar close; next-bar-open emulator fill",
            "quantity": 2,
            "one_opportunity_per_session": True,
            "one_fill_maximum_per_session": True,
            "protective_stop": "opposite opening-range boundary, frozen when the order is generated",
            "stop_tick_rounding": "none; the boundary is already an observed native M2K tick price",
            "target": (
                "after entry fill, actual average fill price plus/minus 3 times the absolute "
                "distance from actual average fill to the frozen stop"
            ),
            "target_tick_rounding": (
                "none; native tick entry and stop make the 3R target an exact M2K tick"
            ),
            "maximum_initial_risk_usd": 500.0,
            "planned_risk": (
                "quantity * (abs(signal close - stop) * $5 point value + "
                "2 * slippage ticks per side * 0.10 points * $5 + $1.22 round turn)"
            ),
            "risk_rejection": "consume the session opportunity when planned risk exceeds $500",
            "session_loss_state": (
                "permit a signal only while realized strategy net profit since RTH session start "
                "is strictly greater than -$1,000"
            ),
            "forced_exit": (
                "submit strategy.close_all on the bar ending 15:55 ET; with process_orders_on_close "
                "false the market order fills at the next bar open"
            ),
            "forced_exit_reference_precedence": (
                "independent replay evaluates the 15:55 market fill at that bar open before its "
                "intraminute high/low; otherwise a protective stop precedes a favorable target on "
                "an ambiguous minute"
            ),
            "broker_execution_enabled": False,
        },
        "contract_specification": {
            "tick_size_points": 0.10,
            "point_value_usd": 5.0,
            "tick_value_usd": 0.50,
            "whole_contract_quantity": True,
        },
        "executable": {
            "path": str(PINE_PATH.relative_to(ROOT)),
            "pine_version": 6,
            "sha256": pine_sha256,
            "dependencies": [],
            "request_security_calls": 0,
            "future_bar_indexing": False,
            "properties": {
                "initial_capital_usd": 50000.0,
                "pyramiding": 0,
                "default_quantity_type": "strategy.fixed",
                "commission_type": "strategy.commission.cash_per_contract",
                "commission_usd_per_contract_per_order": 0.61,
                "process_orders_on_close": False,
                "calc_on_order_fills": True,
                "calc_on_every_tick": False,
                "use_bar_magnifier": True,
                "margin_long_percent": 5,
                "margin_short_percent": 5,
            },
            "required_inputs": {
                "entry_family": "Confirmed breakout",
                "sizing_policy": "Fixed quantity",
                "fixed_contracts": 2,
                "adaptive_risk_budget_usd_ignored": 250.0,
                "adaptive_max_contracts_ignored": 10,
                "maximum_initial_risk_usd": 500.0,
                "research_session_loss_limit_usd": 1000.0,
                "round_turn_cost_usd_per_contract": 1.22,
            },
        },
        "partitions": {
            "development_preserved": ["2025-03-17", "2026-01-02"],
            "independent_validation": ["2026-01-05", "2026-06-30"],
            "final_holdout_sealed": ["2026-07-01", "2026-10-23"],
            "boundary_basis": (
                "validation begins on the first weekday after the documented development endpoint; "
                "the natural calendar half-year boundary separates validation from final holdout; "
                "the holdout ends at the last completed session before candidate selection"
            ),
            "performance_based_boundary_selection": False,
            "validation_or_holdout_outcomes_seen_before_freeze": False,
        },
        "data_sources": {
            "primary_execution_evidence": "TradingView Premium native M2K1! Deep Backtesting",
            "independent_reference": "Massive contract-specific M2K one-minute bars",
            "coverage_receipt": str(COVERAGE_RECEIPT.relative_to(ROOT)),
            "coverage_receipt_sha256": coverage_sha256,
            "incremental_provider_cost_usd": 0,
        },
        "causal_data_admission": {
            "calendar": (
                "Massive M2K schedule close events cross-checked to the registered NYSE core-cash "
                "calendar policy; only regular 09:30-16:00 ET cash sessions are eligible"
            ),
            "timezone": "IANA America/New_York with UTC nanosecond storage and DST conversion",
            "required_rth_minutes": 390,
            "required_rth_interval": "09:30 through 15:59 America/New_York",
            "early_close_sessions": "exclude and record separately",
            "cash_closed_sessions": "not eligible and never counted as zero-return sessions",
            "missing_or_unexpected_minutes": "exclude the whole session and record exact gaps",
            "missing_price_imputation": "forbidden",
            "duplicate_timestamps": "reject affected contract/session",
            "contract_identity": "exact quarterly M2K[HMUZ]6 ticker required",
            "ohlc_geometry": "positive on-tick OHLC; high >= all fields; low <= all fields",
            "volume": "present and nonnegative; no fabricated volume",
            "roll_policy": (
                "original unadjusted contract prices; nearest unexpired contract initially; switch "
                "only when the deferred contract's prior completed RTH volume exceeds the front, "
                "or on expiry/data transition; exclude the transition session from evaluation"
            ),
            "roll_information_cutoff": "prior completed RTH session only",
            "strategy_warmup": "none beyond the same-session complete 15-minute opening range",
            "eligibility_outcome_independent": (
                "schedule, timestamp completeness, identity, and roll metadata only; never returns, "
                "signal direction, or trade outcome"
            ),
            "minimum_admitted_validation_sessions": 100,
            "admission_failure_disposition": "BLOCKED",
        },
        "execution_scenarios": [
            {
                "name": "base",
                "total_adverse_slippage_ticks_per_side": 1,
                "pine_input_and_strategy_property_must_match": True,
                "method": "full chronological native replay",
            },
            {
                "name": "stress_1",
                "total_adverse_slippage_ticks_per_side": 2,
                "pine_input_and_strategy_property_must_match": True,
                "method": "full chronological native replay",
            },
            {
                "name": "stress_2",
                "total_adverse_slippage_ticks_per_side": 3,
                "pine_input_and_strategy_property_must_match": True,
                "method": "full chronological native replay",
            },
        ],
        "independent_verification": {
            "required": True,
            "compare": [
                "eligible sessions", "signals", "entry timestamps", "directions", "quantities",
                "fills", "stops", "targets", "exit timestamps", "fees", "net P&L",
            ],
            "same_minute_ambiguity": "protective stop before favorable target",
            "mismatch_disposition": "BLOCKED",
        },
        "modeled_account": {
            "type": "Topstep 50K Trading Combine research model",
            "starting_balance_usd": 50000.0,
            "initial_mll_allowance_usd": 2000.0,
            "initial_floor_usd": 48000.0,
            "floor_update": (
                "after each session, max(previous floor, min(50000, end balance - 2000)); "
                "the floor never moves downward and locks at starting balance"
            ),
            "enforcement": "realized and intratrade unrealized equity against the active floor",
            "profit_objective_usd": 3000.0,
            "consistency_limit": 0.55,
            "maximum_micros": 50,
            "completion": "objective and consistency must be met before any disqualifying breach",
        },
        "decision_rule": {
            "economic_requirements_every_slippage_tier": [
                "net P&L > 0",
                "profit factor > 1.0",
                "no modeled MLL breach",
                "native and independent ledgers reconcile",
            ],
            "minimum_completed_trades_for_pass": 100,
            "minimum_distinct_trading_sessions_for_pass": 60,
            "classification": {
                "PASS": "all economic, parity, admission, and sample requirements pass",
                "FAIL": "any economic requirement fails on any tier",
                "INCONCLUSIVE": "economic gates pass but sample requirements are not met",
                "BLOCKED": "data admission, executable identity, or ledger reconciliation fails",
            },
            "uncertainty_reporting": (
                "report win-rate Wilson 95% interval and session-cluster bootstrap 95% intervals "
                "for mean net R and net P&L using 5,000 draws and seed 260105"
            ),
            "positive_result_is_not_profitability_proof": True,
            "no_retest_until_favorable": True,
            "no_parameter_changes_after_freeze": True,
        },
        "final_holdout": {
            "access_authorized_by_this_plan": False,
            "separate_authorization_required": True,
            "may_open_only_after_validation_pass": True,
        },
        "provenance_receipt_path": str(PROVENANCE_RECEIPT.relative_to(ROOT)),
        "provenance_receipt_sha256": provenance_sha256,
        "broker_execution_enabled": False,
    }
    plan["plan_sha256"] = _digest(plan)
    return plan


def freeze_protocol() -> dict[str, Any]:
    """Write immutable receipts and idempotently register the new protocol."""
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    provenance = build_provenance()
    PROVENANCE_RECEIPT.write_text(
        json.dumps(provenance, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    plan = build_plan()
    PLAN_PATH.write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    registered = register_experiment(
        hypothesis=plan["hypothesis"],
        strategy_id=plan["candidate_id"],
        spec_sha256=plan["plan_sha256"],
        parameters=plan,
        instrument="M2K",
        timeframe="1min",
        partition=(
            "independent_validation_2026-01-05_2026-06-30; "
            "final_holdout_2026-07-01_2026-10-23_sealed"
        ),
        status="PREREGISTERED_INDEPENDENT_VALIDATION_V2_PENDING",
        timestamp=FROZEN_AT,
        outcome=None,
        source=str(PLAN_PATH.relative_to(ROOT)),
    )
    return {
        "route": plan["route"],
        "candidate_id": plan["candidate_id"],
        "plan_sha256": plan["plan_sha256"],
        "pine_sha256": plan["executable"]["sha256"],
        "validation": plan["partitions"]["independent_validation"],
        "final_holdout": plan["partitions"]["final_holdout_sealed"],
        "registered": registered,
        "performance_accessed": False,
    }


if __name__ == "__main__":
    print(json.dumps(freeze_protocol(), indent=2, sort_keys=True))
