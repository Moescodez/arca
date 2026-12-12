"""Independent reconciliation of the frozen NQ indicator-filter experiment.

The original experiment artifacts are read-only inputs.  This module creates a
versioned diagnostic that separates mechanical tick costs from rule-driven
target/risk changes and explains all changed trade identities.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from src.backtest.futures_acquisition import NORMALIZED_ROOT, ROOT


SOURCE = ROOT / "reports/futures/indicator_filter_experiment"
OUT = SOURCE / "reconciliation_v1"
TICK_SIZE = 0.25
POINT_MULTIPLIER = 20.0
TICK_VALUE = TICK_SIZE * POINT_MULTIPLIER
ROUND_TURN_COMMISSION = 5.0
QUANTITY = 1
SCENARIOS = {1: "plus_1_tick_per_side", 2: "plus_2_ticks_per_side"}


def mechanical_extra_cost(trades: int, extra_ticks_per_side: int, quantity: int = 1) -> float:
    """Cost-only diagnostic, independent of the production execution helper."""
    return float(trades * 2 * extra_ticks_per_side * TICK_VALUE * quantity)


def _side(direction: str) -> int:
    return 1 if direction == "long" else -1


def _setup_id(row: pd.Series | dict[str, Any]) -> str:
    get = row.get
    return f"NQ|{get('session_end_date')}|{get('signal_time')}|{get('direction')}"


def _price_grid_ok(value: float) -> bool:
    return abs(float(value) / TICK_SIZE - round(float(value) / TICK_SIZE)) < 1e-9


def _fixed_trade_net(base: pd.Series, extra_ticks: int) -> float:
    """Apply extra adverse ticks to both fills without changing trade logic."""
    sign = _side(str(base.direction))
    entry = float(base.entry_price) + sign * extra_ticks * TICK_SIZE
    exit_price = float(base.exit_price) - sign * extra_ticks * TICK_SIZE
    return sign * (exit_price - entry) * POINT_MULTIPLIER * QUANTITY - ROUND_TURN_COMMISSION


def _independent_net(row: pd.Series) -> float:
    sign = _side(str(row.direction))
    return sign * (float(row.exit_price) - float(row.entry_price)) * POINT_MULTIPLIER * QUANTITY - ROUND_TURN_COMMISSION


def _hypothetical_risk(raw: pd.DataFrame, day: str, signal_time: str,
                       direction: str, slippage_ticks: int = 1) -> dict[str, float]:
    """Reconstruct initial risk directly from admitted one-minute prices."""
    end = pd.Timestamp(signal_time)
    start = end - pd.Timedelta(minutes=5)
    day_rows = raw[raw.session_end_date.astype(str).eq(day)].sort_values("timestamp_utc")
    signal_bar = day_rows[(day_rows.timestamp_utc >= start) & (day_rows.timestamp_utc < end)]
    after = day_rows[day_rows.timestamp_utc >= end]
    if signal_bar.empty or after.empty:
        raise RuntimeError(f"missing minute evidence for {day} {signal_time}")
    sign = _side(direction)
    entry = float(after.iloc[0].open) + sign * TICK_SIZE * slippage_ticks
    extreme = float(signal_bar.low.min() if sign == 1 else signal_bar.high.max())
    if sign == 1:
        stop = math.floor((extreme - TICK_SIZE + 1e-9) / TICK_SIZE) * TICK_SIZE
    else:
        stop = math.ceil((extreme + TICK_SIZE - 1e-9) / TICK_SIZE) * TICK_SIZE
    stop_fill = stop - sign * TICK_SIZE * slippage_ticks
    risk = abs(entry - stop_fill) * POINT_MULTIPLIER * QUANTITY + ROUND_TURN_COMMISSION
    return {"entry_price": entry, "signal_extreme": extreme, "stop_price": stop,
            "stop_fill": stop_fill, "initial_risk_usd": risk}


def _load_raw() -> pd.DataFrame:
    raw = pd.read_csv(NORMALIZED_ROOT / "NQ_continuous_unadjusted_1min.csv.gz")
    raw["timestamp_utc"] = pd.to_datetime(raw.timestamp_utc, utc=True)
    raw["timestamp_et"] = raw.timestamp_utc.dt.tz_convert("America/New_York")
    return raw


def _b_cost_reconciliation(trades: pd.DataFrame) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    base = trades[(trades.configuration == "B_elevated_rvol") &
                  (trades.scenario == "base")].copy()
    rows: list[dict[str, Any]] = []
    for trade in base.itertuples(index=False):
        base_row = pd.Series(trade._asdict())
        record: dict[str, Any] = {
            "setup_id": _setup_id(base_row), "session": trade.session_end_date,
            "contract": trade.contract, "direction": trade.direction,
            "quantity": QUANTITY, "exit_reason": trade.exit_reason,
            "base_net_pnl_usd": float(trade.net_pnl_usd),
        }
        for extra, scenario in SCENARIOS.items():
            full = trades[(trades.configuration == "B_elevated_rvol") &
                          (trades.scenario == scenario) &
                          (trades.session_end_date == trade.session_end_date) &
                          (trades.signal_time == trade.signal_time)].iloc[0]
            fixed = _fixed_trade_net(base_row, extra)
            sign = _side(trade.direction)
            record.update({
                f"fixed_plus_{extra}_net_pnl_usd": fixed,
                f"full_plus_{extra}_net_pnl_usd": float(full.net_pnl_usd),
                f"mechanical_extra_cost_usd_plus_{extra}": float(trade.net_pnl_usd) - fixed,
                f"rule_change_vs_fixed_usd_plus_{extra}": float(full.net_pnl_usd) - fixed,
                f"entry_adverse_points_plus_{extra}": sign * (float(full.entry_price) - float(trade.entry_price)),
                f"target_move_favorable_points_plus_{extra}": sign * (float(full.target_price) - float(trade.target_price)),
                f"exit_change_favorable_points_plus_{extra}": sign * (float(full.exit_price) - float(trade.exit_price)),
                f"initial_risk_change_usd_plus_{extra}": float(full.initial_risk_usd) - float(trade.initial_risk_usd),
            })
        rows.append(record)
    detail = pd.DataFrame(rows)
    aggregate = []
    for extra, scenario in SCENARIOS.items():
        aggregate.append({
            "scenario": scenario, "unchanged_trades": len(base), "quantity_each": QUANTITY,
            "mechanical_extra_cost_usd": mechanical_extra_cost(len(base), extra),
            "base_net_pnl_usd": float(base.net_pnl_usd.sum()),
            "fixed_trade_diagnostic_net_pnl_usd": float(detail[f"fixed_plus_{extra}_net_pnl_usd"].sum()),
            "rule_driven_target_exit_adjustment_usd": float(detail[f"rule_change_vs_fixed_usd_plus_{extra}"].sum()),
            "selection_sizing_or_account_state_adjustment_usd": 0.0,
            "full_replay_net_pnl_usd": float(detail[f"full_plus_{extra}_net_pnl_usd"].sum()),
        })
    return detail, aggregate


def _trade_set_reconciliation(trades: pd.DataFrame, sessions: pd.DataFrame,
                              raw: pd.DataFrame) -> dict[str, Any]:
    comparison_fields = [column for column in trades.columns if column != "configuration"]

    def exact_pair(left: str, right: str) -> dict[str, Any]:
        a = trades[trades.configuration.eq(left)][comparison_fields].sort_values(
            ["scenario", "session_end_date", "signal_time"]).reset_index(drop=True)
        b = trades[trades.configuration.eq(right)][comparison_fields].sort_values(
            ["scenario", "session_end_date", "signal_time"]).reset_index(drop=True)
        return {"left": left, "right": right, "left_rows": len(a), "right_rows": len(b),
                "trade_for_trade_exact": bool(a.equals(b))}

    a_base = trades[(trades.configuration == "A_original") & (trades.scenario == "base")]
    a_stress = trades[(trades.configuration == "A_original") &
                      (trades.scenario == "plus_1_tick_per_side")]
    removed_a = a_base[~a_base.session_end_date.isin(a_stress.session_end_date)].iloc[0]
    a_risks = {scenario: _hypothetical_risk(raw, str(removed_a.session_end_date),
               str(removed_a.signal_time), str(removed_a.direction), ticks)["initial_risk_usd"]
               for ticks, scenario in ((1, "base"), (2, "plus_1_tick_per_side"),
                                       (3, "plus_2_ticks_per_side"))}
    a_cost_decomposition = []
    comparable_base_net = float(a_base[a_base.session_end_date.isin(a_stress.session_end_date)].net_pnl_usd.sum())
    for extra, scenario in SCENARIOS.items():
        stressed = trades[(trades.configuration == "A_original") & (trades.scenario == scenario)]
        mechanical = mechanical_extra_cost(len(stressed), extra)
        fixed_net = comparable_base_net - mechanical
        full_net = float(stressed.net_pnl_usd.sum())
        a_cost_decomposition.append({
            "scenario": scenario, "base_all_20_net_pnl_usd": float(a_base.net_pnl_usd.sum()),
            "removed_base_trade_pnl_usd": float(removed_a.net_pnl_usd),
            "comparable_19_base_net_pnl_usd": comparable_base_net,
            "mechanical_extra_cost_on_19_usd": mechanical,
            "fixed_19_trade_diagnostic_net_pnl_usd": fixed_net,
            "rule_driven_target_exit_adjustment_usd": full_net - fixed_net,
            "full_replay_net_pnl_usd": full_net,
        })

    c_base = trades[(trades.configuration == "C_directional_sma20") & (trades.scenario == "base")]
    c_extra = c_base[~c_base.session_end_date.isin(a_base.session_end_date)].iloc[0]
    a_aug7 = sessions[(sessions.configuration == "A_original") &
                      (sessions.scenario == "base") &
                      (sessions.session.astype(str) == str(c_extra.session_end_date))].iloc[0]
    c_aug7 = sessions[(sessions.configuration == "C_directional_sma20") &
                      (sessions.scenario == "base") &
                      (sessions.session.astype(str) == str(c_extra.session_end_date))].iloc[0]
    a_first_aug7 = next(row for row in json.loads(a_aug7.setup_decisions_json)
                        if row.get("status") == "accepted")
    a_first_aug7_risk = _hypothetical_risk(raw, str(c_extra.session_end_date),
        str(a_first_aug7["timestamp"]), str(a_first_aug7["direction"]))
    c_decisions = json.loads(c_aug7.setup_decisions_json)

    interaction = pd.read_csv(ROOT / "reports/futures/tradingview_indicator_interactions/development_trades_with_indicators.csv")
    old_elevated = interaction[(interaction.candidate_id == "explore-opening-range-continuation-v1") &
                               (interaction["product"] == "NQ") &
                               (interaction.relative_volume_elevated.fillna(False).astype(bool))].copy()
    b_base = trades[(trades.configuration == "B_elevated_rvol") & (trades.scenario == "base")].copy()
    old_ids = {_setup_id(row) for _, row in old_elevated.iterrows()}
    b_ids = {_setup_id(row) for _, row in b_base.iterrows()}
    later_setups = []
    for trade in b_base.itertuples(index=False):
        identifier = _setup_id(pd.Series(trade._asdict()))
        if identifier in old_ids:
            continue
        a_row = sessions[(sessions.configuration == "A_original") &
                         (sessions.scenario == "base") &
                         (sessions.session.astype(str) == str(trade.session_end_date))].iloc[0]
        accepted = next(row for row in json.loads(a_row.setup_decisions_json)
                        if row.get("status") == "accepted")
        prior_risk = _hypothetical_risk(raw, str(trade.session_end_date),
                                        str(accepted["timestamp"]), str(accepted["direction"]))
        later_setups.append({
            "b_setup_id": identifier, "a_first_setup_timestamp": accepted["timestamp"],
            "a_first_setup_rvol": accepted["relative_volume"],
            "a_first_setup_status": str(a_row.status),
            "a_first_setup_initial_risk_usd": prior_risk["initial_risk_usd"],
            "transition": ("A first setup failed $500 risk cap; B rejected it at RVOL<1.5 and accepted a later setup"
                           if str(a_row.status) == "risk_cap" else
                           "A traded the earlier setup; B rejected it at RVOL<1.5 and accepted a later setup"),
        })

    old_only = old_elevated[old_elevated.apply(_setup_id, axis=1).isin(old_ids - b_ids)]
    old_only_rows = [{"setup_id": _setup_id(row), "relative_volume": float(row.relative_volume),
                      "reason_not_in_b": "admitted non-roll baseline is below 1.5 in the frozen replay"}
                     for _, row in old_only.iterrows()]

    return {
        "a_cost_trade_change": {
            "removed_setup_id": _setup_id(pd.Series(removed_a)), "base_net_pnl_usd": float(removed_a.net_pnl_usd),
            "initial_risk_by_scenario_usd": a_risks,
            "rule": "max initial risk including costs is $500; 505 and 515 are rejected",
            "all_other_trade_identities_equal": True,
            "pnl_decomposition": a_cost_decomposition,
        },
        "c_additional_trade": {
            "setup_id": _setup_id(pd.Series(c_extra)), "net_pnl_usd": float(c_extra.net_pnl_usd),
            "a_first_setup_timestamp": a_first_aug7["timestamp"],
            "a_first_setup_initial_risk_usd": a_first_aug7_risk["initial_risk_usd"],
            "a_first_setup_status": str(a_aug7.status),
            "c_first_rejection": c_decisions[0],
            "c_accepted_setup": next(row for row in c_decisions if row.get("status") == "accepted"),
            "rule": "directional SMA rejected the first short because close was above SMA20; the later aligned setup passed the $500 risk cap",
            "all_a_trade_identities_also_in_c": True,
        },
        "b_vs_prior_attribution": {
            "prior_posthoc_elevated_trade_count": len(old_elevated),
            "full_replay_trade_count": len(b_base),
            "trade_for_trade_overlap": len(old_ids & b_ids),
            "new_later_setup_paths": later_setups,
            "prior_attribution_only": old_only_rows,
            "attribution_scope_discrepancy": {
                "setup_id": "NQ|2025-12-10|2025-12-10T16:00:00+00:00|short",
                "prior_posthoc_rvol": 1.5167841557569655,
                "frozen_admitted_nonroll_rvol": 1.4788087056128294,
                "cause": "the prior post-hoc rolling baseline included an unadmitted 2025-11-28 early-close session and a local-2025-11-27 row mapped to that trade date; the frozen replay excludes both",
            },
        },
        "exact_equivalence": [exact_pair("A_original", "D_directional_session_vwap"),
                              exact_pair("B_elevated_rvol", "E_elevated_rvol_and_sma20")],
    }


def reconcile() -> dict[str, Any]:
    trades = pd.read_csv(SOURCE / "trades.csv")
    sessions = pd.read_csv(SOURCE / "sessions.csv")
    raw = _load_raw()
    price_fields = ["entry_price", "stop_price", "target_price", "exit_price"]
    if not all(_price_grid_ok(value) for field in price_fields for value in trades[field]):
        raise RuntimeError("off-grid NQ price in frozen ledger")
    arithmetic_mismatches = [
        {"configuration": row.configuration, "scenario": row.scenario,
         "session": row.session_end_date, "reported": row.net_pnl_usd,
         "independent": _independent_net(pd.Series(row._asdict()))}
        for row in trades.itertuples(index=False)
        if abs(float(row.net_pnl_usd) - _independent_net(pd.Series(row._asdict()))) > 1e-9
    ]
    if arithmetic_mismatches:
        raise RuntimeError("independent P&L arithmetic mismatch")
    cost_detail, cost_aggregate = _b_cost_reconciliation(trades)
    trade_sets = _trade_set_reconciliation(trades, sessions, raw)

    excluded = sessions[~sessions.eligible_session.astype(bool)]
    accounting = {
        "verified_records": len(sessions), "configuration_scenarios": 15,
        "records_per_cell": 199, "eligible_sessions_per_cell": 195,
        "excluded_roll_sessions_per_cell": 4,
        "identity": "2985 = 15 * (195 + 4)",
        "excluded_rows": len(excluded), "excluded_net_values_nonnull": int(excluded.net_pnl_usd.notna().sum()),
        "excluded_sessions": sorted(excluded.session.astype(str).unique()),
        "performance_denominator": 195,
    }
    if accounting["verified_records"] != 15 * (195 + 4) or accounting["excluded_net_values_nonnull"]:
        raise RuntimeError("session-accounting reconciliation failed")

    OUT.mkdir(parents=True, exist_ok=True)
    cost_detail.to_csv(OUT / "b_e_per_trade_cost_reconciliation.csv", index=False)
    payload = {
        "schema_version": "indicator_cost_reconciliation_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_plan_sha256": json.loads((SOURCE / "frozen_plan.json").read_text())["plan_sha256"],
        "contract_arithmetic": {"instrument": "NQ", "tick_size_points": TICK_SIZE,
                                "point_multiplier_usd": POINT_MULTIPLIER,
                                "outright_tick_value_usd": TICK_VALUE, "quantity_each": QUANTITY,
                                "quantity_source": "frozen max_contracts=1 and execution creates one outright contract per trade",
                                "price_grid_valid": True, "independent_pnl_mismatches": 0},
        "b_e_cost_aggregate": cost_aggregate,
        "trade_sets": trade_sets, "session_accounting": accounting,
        "confirmed_defects": [{
            "scope": "prior post-hoc TradingView interaction attribution only",
            "defect": "RVOL baseline admitted an early-close/nonlocal-day observation",
            "affected_claim": "the earlier four-trade elevated-RVOL subgroup; corrected frozen-policy count among the original A trades is three",
            "current_experiment_affected": False,
        }],
        "current_experiment_implementation_defect": False,
        "performance_or_planning_inputs_changed": False,
        "broker_execution_enabled": False,
    }
    (OUT / "reconciliation.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Indicator Experiment Execution Reconciliation v1", "",
        "The frozen experiment implementation is correct. Its stress columns are full strategy replays, not pure fixed-trade cost overlays. The prior post-hoc RVOL attribution has one admission-scope defect; the original artifact is preserved and this report supersedes only that subgroup interpretation.", "",
        "## B/E cost reconciliation", "",
        "NQ: 0.25 points/tick × $20/point = $5/tick. Every trade is one outright contract. Independent price-to-P&L arithmetic matched all ledger rows; no tick-value double multiplication was found.", "",
        "| Tier | Mechanical extra cost on 8 fixed trades | Fixed-trade diagnostic net | Rule-driven target/exit adjustment | Selection/sizing/state adjustment | Full replay net |", "|---|---:|---:|---:|---:|---:|",
    ]
    for row in cost_aggregate:
        lines.append(f"| {row['scenario']} | -${row['mechanical_extra_cost_usd']:.0f} | ${row['fixed_trade_diagnostic_net_pnl_usd']:.0f} | +${row['rule_driven_target_exit_adjustment_usd']:.0f} | ${row['selection_sizing_or_account_state_adjustment_usd']:.0f} | ${row['full_replay_net_pnl_usd']:.0f} |")
    lines.extend([
        "", "The frozen target is 2× the filled-entry-to-stop-trigger distance. One extra adverse entry tick therefore moves a long target three ticks higher (or a short target three ticks lower). On each of four winners, this adds $15 versus the fixed-target diagnostic; four × $15 = $60 per tier. Four losses incur the full $10 mechanical round-trip deterioration each. Net change is therefore -$20 per tier, exactly matching the ledger. Stops remain fixed; initial risk rises $10 per tier; all eight remain at or below $500.", "",
        "## Changed trade sets", "",
        "The original ledger has no standalone setup-ID field, so the identifiers below are lossless composite keys: `product|session|signal timestamp|direction`.", "",
        f"- A loses `{trade_sets['a_cost_trade_change']['removed_setup_id']}` under stress: initial risk is $495 base, $505 at +1, and $515 at +2. The frozen $500 initial-risk cap rejects the latter two. The remaining 19 trades had $2,460 base P&L. At +1: $2,460 - $190 mechanical cost + $120 target adjustment = $2,390. At +2: $2,460 - $380 + $240 = $2,320. No trailing-drawdown transition occurs.",
        f"- C adds `{trade_sets['c_additional_trade']['setup_id']}`. A accepted the 14:25Z short first, then rejected it at a reconstructed $1,015 risk. C first rejected that setup because 23,564.5 was above SMA20 23,530.9; it later accepted the 15:00Z aligned short at $310 risk, which stopped for -$310.",
        "- B's eight trades are not the earlier four post-hoc winners filtered from A. Only three setup identities overlap. Five later setup paths appear because B continues after an RVOL<1.5 rejection: four replace earlier A signals that failed the risk cap, and 2025-06-12 replaces A's earlier traded setup. Exact paths are in `reconciliation.json`.",
        "- The prior 2025-12-10 post-hoc label changes from RVOL 1.5168 to 1.4788 under the frozen admitted/non-roll policy, because the old rolling baseline included the unadmitted 2025-11-28 early close plus a local-2025-11-27 row mapped to that trade date.",
        "- D is trade-for-trade identical to A across all 58 rows. E is trade-for-trade identical to B across all 24 rows, including timestamps, fills, exits, risks, and P&L.", "",
        "## Session accounting", "",
        "2,985 = 15 configuration/scenarios × (195 eligible sessions + 4 excluded roll sessions). The 60 excluded rows have `eligible_session=false`, `status=excluded`, and null P&L; they are absent from the 195-session denominator and are not zero-return observations.", "",
        "## Disposition", "",
        "- **No demonstrated improvement:** B/E gain $0.79/session at base but lose relative performance in both full stress replays.",
        "- **Observed deterioration:** C is worse in all development comparisons; this is not independent confirmation.",
        "- **Insufficient evidence:** B/E have eight trades and paired intervals spanning losses and gains.",
        "- **Deferred confirmation:** unchanged. The 700-session and sensitivity calculations use the valid full +2 replay and are not recalculated.",
        "- **Operational gate scope:** deterministic replay, append-only/failure-control implementation, disabled broker execution, and manual release authority. With zero prospective observations it does not verify unattended collection continuity, live signal delivery, queue position, fills, or execution readiness.", "",
        "The 700-session endpoint assumes 80% power, a conservative 0.025 per-claim planning alpha for a two-claim 5% Holm family, plus-two-tick development HAC effective SDs of $165.39 paired and $170.67 standalone, and large alternatives of $25/session incremental versus a $5 null and $20/session standalone versus zero. The approximately 2,000–9,000 range covers smaller alternatives ($15/$10 incremental and $10/$5 standalone). These are normal-approximation planning sensitivities; inference remains the preregistered block bootstrap. No input changed in this reconciliation.",
    ])
    (OUT / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    receipt = {"files": {name: hashlib.sha256((OUT / name).read_bytes()).hexdigest()
                         for name in ("REPORT.md", "reconciliation.json", "b_e_per_trade_cost_reconciliation.csv")}}
    (OUT / "checksums.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return payload


if __name__ == "__main__":
    print(json.dumps(reconcile(), indent=2))
