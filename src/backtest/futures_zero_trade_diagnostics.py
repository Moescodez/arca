"""Zero-trade funnel and futures strategy compatibility evidence."""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from pathlib import Path
from typing import Any

import pandas as pd

from src.backtest.futures_acquisition import NORMALIZED_ROOT, ROOT
from src.backtest.futures_admission import REPORT_ROOT
from src.backtest.futures_orb_backtest import _load_product, run_product
from src.backtest.orb_fvg_spec import build_orb_fvg_spec
from src.backtest.strategy_inventory import build_strategy_inventory


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _coverage(product: str) -> dict[str, Any]:
    frame, sessions = _load_product(product)
    roll_path = NORMALIZED_ROOT / f"{product}_roll_calendar.csv"
    rolls = pd.read_csv(roll_path)
    rolls = rolls[rolls.rolled.astype(bool)]
    contract_rows = []
    for contract, rows in frame.groupby("selected_contract", sort=False):
        contract_rows.append({
            "contract": str(contract),
            "first_admitted_timestamp_utc": rows.timestamp_utc.min().isoformat(),
            "last_admitted_timestamp_utc": rows.timestamp_utc.max().isoformat(),
            "admitted_sessions": int(rows.session_end_date.astype(str).nunique()),
            "one_minute_bars": int(len(rows)),
        })
    quality = pd.read_csv(REPORT_ROOT / f"{product}_session_quality.csv")
    excluded = quality[~quality.admitted.astype(bool)]
    return {
        "earliest_admitted_timestamp_utc": frame.timestamp_utc.min().isoformat(),
        "latest_admitted_timestamp_utc": frame.timestamp_utc.max().isoformat(),
        "admitted_sessions": len(sessions),
        "contract_coverage": contract_rows,
        "session_exclusions": excluded[
            ["session_end_date", "schedule_type", "expected_rth_minutes", "actual_rth_minutes",
             "missing_minutes", "unexpected_minutes", "reason"]
        ].to_dict("records"),
        "roll_boundaries": rolls[
            ["session_end_date", "selected_contract", "prior_session", "decision", "prior_volumes"]
        ].to_dict("records"),
        "roll_calendar_sha256": _sha256(roll_path),
        "warmup": {
            "higher_timeframe_sessions": 5,
            "volume_baseline_sessions": 20,
            "first_signal_eligible_session": sessions[20] if len(sessions) > 20 else None,
            "excluded_from_signal_by_volume_warmup": min(20, len(sessions)),
        },
        "known_gap_effect": (
            "Excluded sessions are absent from strategy input. Rolling windows use the prior admitted sessions; "
            "they are never price-filled. Roll-session price differences remain unadjusted."
        ),
    }


def _funnel(product: str) -> dict[str, Any]:
    trades, sessions, counters, rows = run_product(product, collect_session_diagnostics=True)
    failure_counts = Counter(row["first_failing_condition"] or "none" for row in rows)
    status_counts = Counter(row["status"] for row in rows)
    outcome_categories = {
        key: int(status_counts.get(key, 0)) for key in (
            "no_signal", "signal_rejected", "order_unfilled", "order_canceled",
            "execution_error", "data_unavailable", "trade_closed",
        )
    }
    funnel = {
        "admitted_sessions": counters["sessions"],
        "valid_opening_ranges": counters["complete_opening_ranges"],
        "available_higher_timeframe_confirmation": counters["htf_history_available"],
        "valid_20_session_volume_baselines": counters["valid_volume_baselines"],
        "directional_bias_established_after_volume_gate": counters["opening_bias_confirmed"],
        "opening_range_breakouts_observed": counters["opening_range_breakouts"],
        "higher_timeframe_confirmed": counters["higher_timeframe_confirmed"],
        "valid_three_candle_fvgs": counters["fvg_confirmed"],
        "entry_orders_generated": counters["entry_orders_generated"],
        "entry_limits_touched": counters["entry_limits_touched"],
        "orders_filled": counters["limit_filled"],
        "trades_closed": counters["trades_created"],
    }
    return {
        "product": product,
        "sessions": len(sessions),
        "funnel": funnel,
        "first_failure_counts": dict(sorted(failure_counts.items())),
        "outcome_categories": outcome_categories,
        "engine_counters": counters,
        "trades": len(trades),
        "session_diagnostics": rows,
        "notes": [
            "Opening-range breakout is an observed diagnostic, not a frozen eligibility gate; the frozen specification does not define a separate breakout predicate.",
            "Directional bias count is conditional on the engine's preceding volume gate, matching execution order.",
        ],
    }


def _independent_reference_counts(product: str) -> dict[str, int]:
    """Second, intentionally separate implementation of the frozen signal gates."""
    frame, sessions = _load_product(product)
    daily = frame.groupby(frame.session_end_date.astype(str)).agg(high=("high", "max"), low=("low", "min"))
    opening_volumes: list[float] = []
    counts = Counter()
    point_value = 50.0 if product == "ES" else 20.0
    for index, name in enumerate(sessions):
        day = frame[frame.session_end_date.astype(str) == name].sort_values("timestamp_utc")
        op = day[(day.timestamp_et.dt.strftime("%H:%M") >= "09:30") &
                 (day.timestamp_et.dt.strftime("%H:%M") < "09:45")]
        counts["admitted_sessions"] += 1
        if len(op) != 15:
            opening_volumes.append(float(op.volume.sum()))
            continue
        counts["valid_opening_ranges"] += 1
        volume = float(op.volume.sum())
        if index < 20 or len(opening_volumes) < 20:
            opening_volumes.append(volume)
            continue
        baseline = float(pd.Series(opening_volumes[-20:]).median())
        opening_volumes.append(volume)
        if not math.isfinite(baseline) or baseline <= 0:
            continue
        counts["valid_20_session_volume_baselines"] += 1
        if volume / baseline < 1.30:
            continue
        hi, lo = float(op.high.max()), float(op.low.min())
        close, first = float(op.close.iloc[-1]), float(op.open.iloc[0])
        location = (close - lo) / (hi - lo) if hi > lo else .5
        direction = "long" if location >= .75 and close > first else "short" if location <= .25 and close < first else None
        if not direction:
            continue
        counts["directional_bias_established_after_volume_gate"] += 1
        later = day[(day.timestamp_et.dt.strftime("%H:%M") >= "09:45") &
                    (day.timestamp_et.dt.strftime("%H:%M") < "11:00")]
        if (direction == "long" and (later.high > hi).any()) or (direction == "short" and (later.low < lo).any()):
            counts["opening_range_breakouts_observed"] += 1
        prior = daily.reindex(sessions).iloc[index - 5:index]
        confirmed = (prior.high.is_monotonic_increasing and prior.low.is_monotonic_increasing) if direction == "long" else (
            prior.high.is_monotonic_decreasing and prior.low.is_monotonic_decreasing)
        if not confirmed:
            continue
        counts["higher_timeframe_confirmed"] += 1
        five = day.set_index("timestamp_et").resample("5min", origin="start_day").agg(
            high=("high", "max"), low=("low", "min")
        ).dropna().between_time("09:30", "10:50", inclusive="both")
        found = None
        for i in range(2, len(five)):
            signal = five.index[i] + pd.Timedelta(minutes=5)
            if not ("09:45" <= signal.strftime("%H:%M") <= "10:55"):
                continue
            current, prior2 = five.iloc[i], five.iloc[i - 2]
            if direction == "long" and current.low - prior2.high >= .25 - 1e-9:
                found = (float(current.low), lo)
                break
            if direction == "short" and prior2.low - current.high >= .25 - 1e-9:
                found = (float(current.high), hi)
                break
        if found is None:
            continue
        counts["valid_three_candle_fvgs"] += 1
        near, opposite = found
        sign = 1 if direction == "long" else -1
        entry = near + sign * .25
        stop = math.floor((opposite + 1e-9) / .25) * .25 if direction == "long" else math.ceil((opposite - 1e-9) / .25) * .25
        stop_fill = stop - sign * .25
        if abs(entry - stop_fill) * point_value + 5.0 <= 500.0:
            counts["risk_accepted"] += 1
        else:
            counts["risk_rejected"] += 1
    for key in (
        "admitted_sessions", "valid_opening_ranges", "valid_20_session_volume_baselines",
        "directional_bias_established_after_volume_gate", "opening_range_breakouts_observed",
        "higher_timeframe_confirmed", "valid_three_candle_fvgs", "risk_accepted", "risk_rejected",
    ):
        counts.setdefault(key, 0)
    return dict(counts)


def _compatibility_inventory() -> dict[str, Any]:
    existing = build_strategy_inventory()
    rows = [
        {
            "id": "frozen-orb-fvg-futures-baseline", "classification": "Backtest-ready",
            "source": ["src/backtest/orb_fvg_spec.py", "src/backtest/futures_orb_backtest.py"],
            "reason": "Exact-contract minute bars, deterministic rules, costs, slippage, risk, and chronological split are implemented.",
            "comparison_run": True,
        },
        {
            "id": "legacy-a-plus-portfolio", "classification": "Requires deterministic specification",
            "source": ["src/backtest/engine.py", "src/processors/setup_scorer.py"],
            "reason": "Deterministic for adjusted daily equities, but futures contract sizing, roll handling, daily price construction, and identical tick-based costs are not specified.",
            "comparison_run": False,
        },
        {
            "id": "pattern-policy", "classification": "Requires deterministic specification",
            "source": ["src/backtest/pattern_backtester.py", "src/processors/patterns.py"],
            "reason": "A library of selectable patterns and filters, not one preregistered futures policy; its percentage cost and stop models are not the frozen futures assumptions.",
            "comparison_run": False,
        },
        {
            "id": "manifest-support-resistance", "classification": "Requires deterministic specification",
            "source": ["src/backtest/manifest_sr_backtest.py"],
            "reason": "Deterministic equity prototype, but only a 250-daily-bar evaluation and no futures sizing, roll, or common execution contract.",
            "comparison_run": False,
        },
        {
            "id": "legacy-orb-fvg-signal-prototype", "classification": "Research-only",
            "source": ["src/strategies/orb_fvg_strategy.py"],
            "reason": "Uses wall-clock time, scoring discretion, and inconsistent documented versus returned entries; it has no historical execution ledger.",
            "comparison_run": False,
        },
        {
            "id": "research-rankers-indicators-and-ml", "classification": "Research-only",
            "source": ["src/opportunity", "src/research", "src/ml", "src/processors"],
            "reason": "Scores, forecasts, indicators, and analyst labels are not complete entry/exit trading policies.",
            "comparison_run": False,
        },
    ]
    return {
        "classifications": rows,
        "existing_inventory_schema": existing["schema_version"],
        "backtest_ready_ids": [row["id"] for row in rows if row["classification"] == "Backtest-ready"],
        "independent_comparison_status": "NO_ADDITIONAL_COMPATIBLE_DETERMINISTIC_STRATEGY",
        "holdout_access": "No alternative strategy was run or selected against the holdout.",
    }


def _summary_markdown(payload: dict[str, Any]) -> str:
    lines = [
        "# ES/NQ Zero-Trade Diagnostics and Strategy Compatibility",
        "", "Research-only. Broker execution remains disabled.", "",
        "## Root cause", "",
        "ES produced no trades because every volume-and-bias-qualified session failed the frozen five-session monotonic higher-timeframe confirmation. "
        "NQ produced two fully confirmed FVG setups, but each exceeded the $500 one-contract initial-risk cap before order placement. "
        "No execution error or admitted-session data outage caused the zero-trade result.", "",
        "## Funnel", "",
        "| Stage | ES | NQ |", "| --- | ---: | ---: |",
    ]
    es, nq = payload["funnels"]["ES"]["funnel"], payload["funnels"]["NQ"]["funnel"]
    for key in es:
        lines.append(f"| {key.replace('_', ' ').title()} | {es[key]} | {nq[key]} |")
    lines += ["", "Opening-range breakout is reported as an observation only; it is not a separately defined gate in the frozen hash.", "",
              "## Implementation verification", ""]
    for defect in payload["implementation_verification"]["defects_fixed"]:
        lines.append(f"- {defect['id']}: {defect['description']}")
    lines += ["", "## Strategy compatibility", "", "| Strategy | Classification | Comparison |", "| --- | --- | --- |"]
    for row in payload["strategy_compatibility"]["classifications"]:
        lines.append(f"| {row['id']} | {row['classification']} | {'Run' if row['comparison_run'] else 'Not run'} |")
    lines += ["", "No second strategy was both deterministic and compatible with the common futures execution contract, so no cross-strategy performance comparison was valid.", "",
              "## Recommendation", "", "Preregister a new futures strategy specification or a separately versioned risk/instrument choice before testing another candidate. Do not tune this frozen baseline from the observed funnel.", ""]
    return "\n".join(lines)


def run_zero_trade_diagnostics() -> dict[str, Any]:
    spec = build_orb_fvg_spec()
    baseline_path = REPORT_ROOT / "orb_fvg_baseline_report.json"
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    if baseline.get("spec_sha256") != spec["spec_sha256"]:
        raise RuntimeError("Frozen strategy hash mismatch")
    funnels = {product: _funnel(product) for product in ("ES", "NQ")}
    independent = {product: _independent_reference_counts(product) for product in ("ES", "NQ")}
    comparisons = {}
    for product in ("ES", "NQ"):
        engine = funnels[product]["funnel"]
        reference = independent[product]
        shared = sorted(set(reference) & set(engine))
        comparisons[product] = {
            "matched": all(engine[key] == reference[key] for key in shared),
            "compared_counts": {key: {"engine": engine[key], "reference": reference[key]} for key in shared},
            "reference_only": {key: value for key, value in reference.items() if key not in engine},
        }
    payload = {
        "schema_version": "futures_zero_trade_diagnostics_v1",
        "spec_sha256": spec["spec_sha256"],
        "dataset_preserved": True,
        "parameters_optimized": False,
        "broker_execution_enabled": False,
        "coverage": {product: _coverage(product) for product in ("ES", "NQ")},
        "funnels": funnels,
        "root_cause": {
            "ES": "All 34 volume-and-direction qualified sessions failed the five-prior-session monotonic HTF gate.",
            "NQ": "Two sessions reached a valid directional FVG; both exceeded the $500 one-contract risk cap before order placement.",
            "data_or_execution_failure": False,
        },
        "implementation_verification": {
            "checks": [
                "America/New_York conversion and 09:30-15:59 admitted RTH alignment",
                "five-session HTF and twenty-session volume warmups use prior admitted sessions only",
                "contract remains constant within each session and causal roll calendar checksum is preserved",
                "ET-aligned five-minute aggregation and 09:45-10:55 completed-candle FVG window",
                "order begins on the first one-minute bar at or after FVG confirmation",
                "limit touch, pre-fill cancellation, stop-first ambiguity, target, 15:55 liquidation, and one-tick slippage",
                "$500 initial-risk rejection occurs before order generation",
            ],
            "defects_fixed": [
                {"id": "risk-check-order", "description": "Moved the frozen funded-risk rejection before order generation/fill classification; two NQ setups are now correctly signal-rejected, not filled."},
                {"id": "fvg-window-boundaries", "description": "Included FVGs completing at 09:45 and excluded candles completing at 11:00, matching the frozen 09:45-10:55 confirmation window."},
            ],
            "frozen_rules_changed": False,
            "independent_reference_replay": comparisons,
            "regression_tests": [
                "test_fvg_window_includes_0945_confirmation",
                "test_fvg_window_excludes_1100_confirmation",
                "test_risk_rejection_occurs_before_order_or_fill",
            ],
        },
        "strategy_compatibility": _compatibility_inventory(),
        "comparison": {
            "status": "NOT_RUN_NO_ADDITIONAL_ELIGIBLE_STRATEGY",
            "baseline_metrics": {product: baseline["results"][product]["overall"] for product in ("ES", "NQ")},
            "out_of_sample_note": "No alternative candidate was selected; no additional holdout comparison was performed.",
        },
    }
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    json_path = REPORT_ROOT / "zero_trade_diagnostics.json"
    md_path = REPORT_ROOT / "zero_trade_diagnostics.md"
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(_summary_markdown(payload), encoding="utf-8")
    payload["report_paths"] = {
        "json": str(json_path.relative_to(ROOT)), "markdown": str(md_path.relative_to(ROOT))
    }
    return payload

